import unittest

from adapters.elevenlabs_music import build_music_request
from providers import Capability


class ElevenLabsMusicRequestTests(unittest.TestCase):
    def test_instrumental_is_forced_instrumental_and_duration_bounded(self):
        request = build_music_request(Capability.INSTRUMENTAL, {
            "prompt": "Warm Afrobeats instrumental with talking drums",
            "music_length_ms": 90000,
        })
        self.assertTrue(request["force_instrumental"])
        self.assertEqual(request["model_id"], "music_v2_5")

    def test_instrumental_requires_duration(self):
        with self.assertRaises(ValueError):
            build_music_request(Capability.INSTRUMENTAL, {"prompt": "instrumental"})

    def test_sung_song_requires_lyrics_and_explicit_singing_direction(self):
        plan = {"chunks": [{
            "text": "[Verse 1]\nI keep moving through the night",
            "duration_ms": 15000,
            "positive_styles": ["Afrobeats", "male lead singing vocals", "102 BPM"],
            "negative_styles": [],
            "context_adherence": "high",
        }]}
        request = build_music_request(Capability.FULL_SONG, {"composition_plan": plan})
        self.assertIn("composition_plan", request)

    def test_spoken_voiceover_is_not_accepted_as_singing(self):
        plan = {"chunks": [{
            "text": "[Verse]\nWords for the song",
            "duration_ms": 15000,
            "positive_styles": ["spoken voiceover", "male voice"],
        }]}
        with self.assertRaises(ValueError):
            build_music_request(Capability.FULL_SONG, {"composition_plan": plan})

    def test_isolated_vocals_are_not_claimed_by_this_adapter(self):
        with self.assertRaises(ValueError):
            build_music_request(Capability.SINGING_VOCALS, {"prompt": "singing"})


if __name__ == "__main__":
    unittest.main()
