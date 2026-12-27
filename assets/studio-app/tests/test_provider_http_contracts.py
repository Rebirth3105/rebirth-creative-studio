"""Offline HTTP contract tests for real provider adapter request paths.

These tests use mocked HTTP clients only. They never contact a provider or
create billable jobs.
"""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from adapters.openai_lyrics import OpenAIResponsesLyricsAdapter
from providers import Capability, JobState


def valid_lyrics():
    sections = [
        "intro", "verse_1", "pre_chorus", "chorus",
        "verse_2", "bridge", "outro",
    ]
    return {
        "title": "New Dawn",
        "language": "English",
        "tempo_bpm": 104,
        "key": "A minor",
        "structure": [
            {"section": section, "lyrics": "Original words", "performance_notes": ""}
            for section in sections
        ],
        "lyrics": "A complete original song.",
        "production_notes": "Warm Afrobeats percussion.",
    }


class OpenAIHTTPContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "OPENAI_API_KEY": "offline-test-secret",
            "OPENAI_LYRICS_MODEL": "test-model",
            "OPENAI_LYRICS_MAX_OUTPUT_TOKENS": "5000",
        }, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    async def _client(self, response):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.__aexit__.return_value = False
        client.get.return_value = response
        client.post.return_value = response
        return client

    async def test_health_check_uses_models_endpoint_and_never_exposes_key(self):
        response = SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"id": "test-model"}]},
        )
        client = await self._client(response)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            health = await OpenAIResponsesLyricsAdapter().health_check()
        self.assertTrue(health.healthy)
        args, kwargs = client.get.call_args
        self.assertEqual(args[0], "https://api.openai.com/v1/models")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer offline-test-secret")
        self.assertNotIn("offline-test-secret", health.message)

    async def test_health_check_rejects_unavailable_model(self):
        response = SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "other-model"}]})
        client = await self._client(response)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            health = await OpenAIResponsesLyricsAdapter().health_check()
        self.assertFalse(health.healthy)
        self.assertIn("model is not available", health.message)

    async def test_submit_posts_non_stored_structured_response_and_validates_result(self):
        response_body = {
            "id": "resp_offline_test",
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{
                    "type": "output_text",
                    "text": json.dumps(valid_lyrics()),
                }],
            }],
            "usage": {"input_tokens": 100, "output_tokens": 200},
        }
        response = SimpleNamespace(status_code=200, json=lambda: response_body)
        client = await self._client(response)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            job = await OpenAIResponsesLyricsAdapter().submit(
                Capability.LYRICS, {"idea": "A hopeful song about starting again", "genre": "Afrobeats"}
            )
        self.assertEqual(job.state, JobState.COMPLETED)
        self.assertEqual(job.result["title"], "New Dawn")
        args, kwargs = client.post.call_args
        self.assertEqual(args[0], "https://api.openai.com/v1/responses")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer offline-test-secret")
        self.assertFalse(kwargs["json"]["store"])
        self.assertEqual(kwargs["json"]["model"], "test-model")
        self.assertEqual(kwargs["json"]["text"]["format"]["type"], "json_schema")

    async def test_submit_rejects_provider_http_error_without_leaking_response_body(self):
        response = SimpleNamespace(status_code=401, text="secret diagnostic payload")
        client = await self._client(response)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "HTTP 401") as raised:
                await OpenAIResponsesLyricsAdapter().submit(
                    Capability.LYRICS, {"idea": "A hopeful song"}
                )
        self.assertNotIn("secret diagnostic payload", str(raised.exception))

    async def test_submit_rejects_refusal_and_incomplete_response(self):
        refusal = SimpleNamespace(
            status_code=200,
            json=lambda: {"status": "completed", "output": [{
                "type": "message", "content": [{"type": "refusal", "refusal": "not allowed"}]
            }]},
        )
        client = await self._client(refusal)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "refused"):
                await OpenAIResponsesLyricsAdapter().submit(Capability.LYRICS, {"idea": "A song"})

        incomplete = SimpleNamespace(status_code=200, json=lambda: {"status": "in_progress", "output": []})
        client = await self._client(incomplete)
        with patch("adapters.openai_lyrics.httpx.AsyncClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "incomplete or refused"):
                await OpenAIResponsesLyricsAdapter().submit(Capability.LYRICS, {"idea": "A song"})

    async def test_submit_rejects_wrong_capability_and_missing_credentials(self):
        adapter = OpenAIResponsesLyricsAdapter()
        with self.assertRaisesRegex(ValueError, "supports lyrics only"):
            await adapter.submit(Capability.INSTRUMENTAL, {"idea": "A song"})
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "not configured"):
                await adapter.submit(Capability.LYRICS, {"idea": "A song"})


if __name__ == "__main__":
    unittest.main()
