import unittest

from adapters.openai_lyrics import build_lyrics_prompt, validate_lyrics_result


class OpenAILyricsRequestTests(unittest.TestCase):
    def test_prompt_includes_song_direction(self):
        prompt = build_lyrics_prompt({
            "idea": "A hopeful song about rebuilding after setbacks",
            "genre": "Afrobeats",
            "mood": "uplifting",
            "language": "English",
            "vocal_direction": "female lead with warm harmonies",
            "tempo_bpm": 104,
        })
        self.assertIn("melodic singing", prompt)
        self.assertIn("104 BPM", prompt)
        self.assertIn("Afrobeats", prompt)

    def test_empty_idea_and_invalid_tempo_are_rejected(self):
        with self.assertRaises(ValueError):
            build_lyrics_prompt({"idea": ""})
        with self.assertRaises(ValueError):
            build_lyrics_prompt({"idea": "Song", "tempo_bpm": 300})

    def test_result_requires_complete_song_sections(self):
        result = {
            "title": "New Dawn", "language": "English", "tempo_bpm": 104,
            "key": "A minor", "lyrics": "Complete song text",
            "structure": [{"section": section, "lyrics": "words", "performance_notes": ""}
                          for section in ["intro", "verse_1", "pre_chorus", "chorus", "verse_2", "bridge", "outro"]],
            "production_notes": "Warm bass and percussion",
        }
        self.assertEqual(validate_lyrics_result(result)["title"], "New Dawn")
        result["structure"] = result["structure"][:-1]
        with self.assertRaises(ValueError):
            validate_lyrics_result(result)


if __name__ == "__main__":
    unittest.main()
