import unittest

from adapters.elevenlabs_transcription import validate_scribe_response
from storage import validate_upload


class ScribeResponseTests(unittest.TestCase):
    def test_accepts_word_spacing_and_audio_event_tokens(self):
        result = validate_scribe_response({
            "text": "Hello world",
            "language_code": "en",
            "audio_duration_secs": 1.2,
            "words": [
                {"text": "Hello", "start": 0.0, "end": 0.4, "type": "word", "speaker_id": "speaker_0"},
                {"text": " ", "start": 0.4, "end": 0.45, "type": "spacing"},
                {"text": "world", "start": 0.46, "end": 0.9, "type": "word"},
            ],
        })
        self.assertEqual(len(result["words"]), 3)
        self.assertEqual(result["words"][0]["speaker_id"], "speaker_0")
        self.assertEqual(result["words"][2]["start"], 0.46)

    def test_rejects_missing_word_timing_for_nonempty_text(self):
        with self.assertRaises(ValueError):
            validate_scribe_response({"text": "Hello", "words": []})

    def test_rejects_out_of_order_timestamps(self):
        with self.assertRaises(ValueError):
            validate_scribe_response({
                "text": "Hello world",
                "words": [
                    {"text": "Hello", "start": 0.5, "end": 0.8, "type": "word"},
                    {"text": "world", "start": 0.2, "end": 0.4, "type": "word"},
                ],
            })

    def test_rejects_negative_or_out_of_bounds_timestamps(self):
        for word in (
            {"text": "x", "start": -0.1, "end": 0.2, "type": "word"},
            {"text": "x", "start": 0.1, "end": 1.5, "type": "word"},
        ):
            with self.subTest(word=word):
                with self.assertRaises(ValueError):
                    validate_scribe_response({"text": "x", "audio_duration_secs": 1.0, "words": [word]})

    def test_rejects_malformed_response(self):
        with self.assertRaises(ValueError):
            validate_scribe_response({"text": 42, "words": []})

    def test_transcript_artifacts_are_allowed_in_private_storage(self):
        self.assertEqual(validate_upload("transcript", "application/json", 128), "json")


if __name__ == "__main__":
    unittest.main()
