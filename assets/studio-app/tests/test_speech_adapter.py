import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from adapters.elevenlabs_music import build_speech_request
from pricing import estimate_job_cost
from providers import Capability
from provider_adapters import build_provider_registry
from storage import validate_upload


class ElevenLabsSpeechContractTests(unittest.TestCase):
    def test_builds_real_tts_request_with_supported_defaults(self):
        voice_id, body, output_format = build_speech_request({
            "text": "Welcome to Rebirth Creative Studio.",
            "voice_id": "JBFqnCBsd6RMkjVDRZzb",
        })
        self.assertEqual(voice_id, "JBFqnCBsd6RMkjVDRZzb")
        self.assertEqual(body["model_id"], "eleven_multilingual_v2")
        self.assertEqual(body["text"], "Welcome to Rebirth Creative Studio.")
        self.assertEqual(output_format, "mp3_44100_128")

    def test_supports_language_code_and_explicit_model(self):
        voice_id, body, output_format = build_speech_request({
            "text": "Bonjour.",
            "voice_id": "voice123",
            "model_id": "eleven_flash_v2_5",
            "language_code": "fr",
        })
        self.assertEqual(body["language_code"], "fr")
        self.assertEqual(body["model_id"], "eleven_flash_v2_5")

    def test_rejects_missing_text_voice_and_unsupported_format(self):
        for payload in (
            {"voice_id": "voice123"},
            {"text": "hello"},
            {"text": "hello", "voice_id": "voice123", "output_format": "wav_44100"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    build_speech_request(payload)

    def test_rejects_invalid_language_and_oversized_text(self):
        with self.assertRaises(ValueError):
            build_speech_request({"text": "hi", "voice_id": "v", "language_code": "english"})
        with self.assertRaises(ValueError):
            build_speech_request({"text": "x" * 5001, "voice_id": "v"})

    def test_speech_cost_requires_operator_rate_and_applies_margin(self):
        with patch.dict(os.environ, {
            "ELEVENLABS_TTS_COST_PER_1000_CHARS_USD": "0.30",
            "AI_COST_ESTIMATE_MARGIN": "1.20",
        }, clear=True):
            amount, details = estimate_job_cost("elevenlabs", Capability.SPEECH, {
                "text": "x" * 1000, "voice_id": "voice123",
            })
        self.assertEqual(amount, Decimal("0.3600"))
        self.assertEqual(details["characters"], 1000)

    def test_speech_cost_fails_closed_without_rate(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                estimate_job_cost("elevenlabs", Capability.SPEECH, {
                    "text": "hello", "voice_id": "voice123",
                })

    def test_speech_asset_type_is_accepted_by_private_storage(self):
        self.assertEqual(validate_upload("speech_audio", "audio/mpeg", 1024), "mp3")

    def test_elevenlabs_adapter_registers_for_speech_credential(self):
        with patch.dict(os.environ, {
            "AI_SPEECH_PROVIDER": "elevenlabs",
            "AI_SPEECH_API_KEY": "test-not-a-real-key",
        }, clear=True):
            registry = build_provider_registry()
            adapter = registry.get_adapter("elevenlabs")
            self.assertIsNotNone(adapter)
            self.assertIn(Capability.SPEECH, adapter.capabilities)
            speech_status = next(item for item in registry.status()
                                 if item["capability"] == Capability.SPEECH.value)
            self.assertEqual(speech_status["state"], "configured_unverified")


if __name__ == "__main__":
    unittest.main()
