"""Offline, non-generation provider preflight contract tests."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from adapters.elevenlabs_music import ElevenLabsMusicAdapter
from adapters.runway_video import RunwayTextToVideoAdapter
from providers import Capability


class ProviderPreflightHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def _mock_client(self, response):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.__aexit__.return_value = False
        client.get.return_value = response
        client.post.return_value = response
        return client

    async def test_elevenlabs_health_check_uses_models_without_generation(self):
        response = SimpleNamespace(status_code=200)
        client = await self._mock_client(response)
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "offline-secret"}, clear=True):
            with patch("adapters.elevenlabs_music.httpx.AsyncClient", return_value=client):
                health = await ElevenLabsMusicAdapter().health_check()
        self.assertTrue(health.healthy)
        args, kwargs = client.get.call_args
        self.assertEqual(args[0], "https://api.elevenlabs.io/v1/models")
        self.assertEqual(kwargs["headers"]["xi-api-key"], "offline-secret")
        client.post.assert_not_awaited()

    async def test_elevenlabs_health_check_fails_closed_on_rejection(self):
        response = SimpleNamespace(status_code=401)
        client = await self._mock_client(response)
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "offline-secret"}, clear=True):
            with patch("adapters.elevenlabs_music.httpx.AsyncClient", return_value=client):
                health = await ElevenLabsMusicAdapter().health_check()
        self.assertFalse(health.healthy)
        self.assertNotIn("offline-secret", health.message)
        client.post.assert_not_awaited()

    async def test_runway_health_check_uses_organization_endpoint_and_version(self):
        response = SimpleNamespace(status_code=200)
        client = await self._mock_client(response)
        with patch.dict(os.environ, {"RUNWAYML_API_SECRET": "offline-secret"}, clear=True):
            with patch("adapters.runway_video.httpx.AsyncClient", return_value=client):
                health = await RunwayTextToVideoAdapter().health_check()
        self.assertTrue(health.healthy)
        args, kwargs = client.get.call_args
        self.assertEqual(args[0], "https://api.dev.runwayml.com/v1/organization")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer offline-secret")
        self.assertEqual(kwargs["headers"]["X-Runway-Version"], "2024-11-06")
        client.post.assert_not_awaited()

    async def test_runway_health_check_fails_closed_on_rejection(self):
        response = SimpleNamespace(status_code=403)
        client = await self._mock_client(response)
        with patch.dict(os.environ, {"RUNWAYML_API_SECRET": "offline-secret"}, clear=True):
            with patch("adapters.runway_video.httpx.AsyncClient", return_value=client):
                health = await RunwayTextToVideoAdapter().health_check()
        self.assertFalse(health.healthy)
        self.assertNotIn("offline-secret", health.message)
        client.post.assert_not_awaited()

    async def test_runway_submit_rejects_underapproved_cost_before_storage_or_network(self):
        adapter = RunwayTextToVideoAdapter()
        with patch.dict(os.environ, {"RUNWAYML_API_SECRET": "offline-secret"}, clear=True):
            with patch("adapters.runway_video.S3MediaStorage") as storage:
                with patch("adapters.runway_video.httpx.AsyncClient") as client:
                    with self.assertRaisesRegex(ValueError, "below current Runway estimate"):
                        await adapter.submit(Capability.TEXT_TO_VIDEO, {
                            "_owner_id": "owner-test",
                            "_estimated_cost": "0.01",
                            "promptText": "A calm sunrise over Lagos",
                            "duration": 5,
                            "resolution": "720p",
                        })
        storage.assert_not_called()
        client.assert_not_called()

    async def test_runway_submit_rejects_missing_owner_before_storage_or_network(self):
        adapter = RunwayTextToVideoAdapter()
        with patch.dict(os.environ, {"RUNWAYML_API_SECRET": "offline-secret"}, clear=True):
            with patch("adapters.runway_video.S3MediaStorage") as storage:
                with patch("adapters.runway_video.httpx.AsyncClient") as client:
                    with self.assertRaisesRegex(ValueError, "Authenticated owner context"):
                        await adapter.submit(Capability.TEXT_TO_VIDEO, {
                            "_estimated_cost": "10",
                            "promptText": "A calm sunrise over Lagos",
                            "duration": 5,
                            "resolution": "720p",
                        })
        storage.assert_not_called()
        client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
