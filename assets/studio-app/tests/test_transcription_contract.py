import unittest

from transcription import _valid_audio_signature, _validate_words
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


    def test_validates_wav_signature(self):
        wav = b"RIFF" + (b"\\x00" * 4) + b"WAVE" + (b"\\x00" * 64)
        self.assertTrue(_valid_audio_signature("audio/wav", wav))
        self.assertFalse(_valid_audio_signature("audio/wav", b"not-a-wav" + (b"\\x00" * 80)))

    def test_validates_mp3_signature(self):
        self.assertTrue(_valid_audio_signature("audio/mpeg", b"ID3" + (b"\\x00" * 32)))
        self.assertFalse(_valid_audio_signature("audio/mpeg", b"RIFF" + (b"\\x00" * 32)))

    def test_rejects_unknown_audio_mime_type(self):
        self.assertFalse(_valid_audio_signature("audio/ogg", b"OggS" + (b"\\x00" * 32)))

    def test_rejects_malformed_word_entries(self):
        with self.assertRaises(ValueError):
            _validate_words([None])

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
