import os
import unittest
from decimal import Decimal
from unittest.mock import patch

import server

from transcription import _valid_audio_signature, _validate_words, _estimate_metered_cost
from transcription import router


class TranscriptionContractTests(unittest.TestCase):
    def test_valid_word_timestamps_are_normalized(self):
        words = _validate_words([
            {"text": "Hello", "start": 0, "end": 0.4, "type": "word"},
            {"text": "world", "start": 0.5, "end": 0.9, "type": "word"},
        ])
        self.assertEqual(len(words), 2)
        self.assertEqual(words[0]["start"], 0.0)
        self.assertEqual(words[1]["end"], 0.9)

    def test_rejects_negative_timestamps(self):
        with self.assertRaises(ValueError):
            _validate_words([{"text": "bad", "start": -0.1, "end": 0.2}])

    def test_rejects_non_monotonic_timestamps(self):
        with self.assertRaises(ValueError):
            _validate_words([
                {"text": "later", "start": 1.0, "end": 1.2},
                {"text": "earlier", "start": 0.5, "end": 0.8},
            ])

    def test_rejects_end_before_start(self):
        with self.assertRaises(ValueError):
            _validate_words([{"text": "bad", "start": 0.5, "end": 0.4}])

    def test_rejects_non_finite_word_timestamps(self):
        for start, end in ((float("nan"), 0.4), (0.1, float("inf")), (float("-inf"), 0.2)):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    _validate_words([{"text": "bad", "start": start, "end": end}])

    def test_rejects_timestamps_beyond_verified_audio_duration(self):
        with self.assertRaises(ValueError):
            _validate_words([{"text": "late", "start": 12.1, "end": 12.4}], duration_limit=10)


    def test_validates_wav_signature(self):
        wav = b"RIFF" + (bytes(4)) + b"WAVE" + (bytes(64))
        self.assertTrue(_valid_audio_signature("audio/wav", wav))
        self.assertFalse(_valid_audio_signature("audio/wav", b"not-a-wav" + (bytes(80))))

    def test_validates_mp3_signature(self):
        self.assertTrue(_valid_audio_signature("audio/mpeg", b"ID3" + (bytes(32))))
        self.assertFalse(_valid_audio_signature("audio/mpeg", b"RIFF" + (bytes(32))))

    def test_rejects_unknown_audio_mime_type(self):
        self.assertFalse(_valid_audio_signature("audio/ogg", b"OggS" + (bytes(32))))

    def test_rejects_malformed_word_entries(self):
        with self.assertRaises(ValueError):
            _validate_words([None])

    def test_transcription_cost_uses_server_duration_rate_and_margin(self):
        with patch.dict(os.environ, {
            "ELEVENLABS_STT_COST_PER_MINUTE_USD": "0.20",
            "AI_COST_ESTIMATE_MARGIN": "1.20",
        }, clear=True):
            amount = _estimate_metered_cost(90, "transcribe")
        self.assertEqual(amount, Decimal("0.3600"))

    def test_alignment_cost_requires_its_own_configured_rate(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(Exception):
                _estimate_metered_cost(60, "align")

    def test_non_finite_cost_configuration_is_rejected(self):
        with patch.dict(os.environ, {
            "ELEVENLABS_STT_COST_PER_MINUTE_USD": "NaN",
            "AI_COST_ESTIMATE_MARGIN": "1.20",
        }, clear=True):
            with self.assertRaises(Exception):
                _estimate_metered_cost(60, "transcribe")

    def test_capability_status_reports_dedicated_speech_workflows(self):
        with patch.dict(os.environ, {
            "AI_TRANSCRIPTION_PROVIDER": "elevenlabs",
            "AI_TRANSCRIPTION_API_KEY": "test-transcription-key",
            "AI_ALIGNMENT_PROVIDER": "elevenlabs",
            "AI_ALIGNMENT_API_KEY": "test-alignment-key",
        }, clear=True):
            rows = server.provider_capabilities()["capabilities"]
        for capability in ("transcription", "alignment"):
            row = next(item for item in rows if item["capability"] == capability)
            self.assertEqual(row["state"], "configured_unverified")
            self.assertFalse(row["available"])
            self.assertNotIn("test-", repr(row))

    def test_transcription_routes_are_registered(self):
        paths = {route.path for route in router.routes}
        self.assertIn("/api/transcriptions", paths)
        self.assertIn("/api/transcriptions/{transcript_id}/align", paths)
        self.assertIn("/api/transcriptions/jobs/{job_id}", paths)
        self.assertIn("/api/transcriptions/jobs/{job_id}/cancel", paths)
        self.assertIn("/api/transcriptions/consents", paths)
        self.assertIn("/api/transcriptions/consents/{consent_id}/revoke", paths)


if __name__ == "__main__":
    unittest.main()
