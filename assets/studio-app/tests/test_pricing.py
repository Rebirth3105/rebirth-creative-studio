import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from pricing import estimate_job_cost
from providers import Capability


class ProviderCostEstimateTests(unittest.TestCase):
    def test_runway_uses_documented_credit_cost(self):
        amount, details = estimate_job_cost("runway", Capability.TEXT_TO_VIDEO, {
            "promptText": "A cinematic sunrise over Lagos",
            "duration": 5,
            "resolution": "720p",
            "ratio": "16:9",
        })
        self.assertEqual(amount, Decimal("0.3600"))
        self.assertEqual(details["credits"], 36)

    def test_openai_requires_operator_configured_model_rates(self):
        payload = {"idea": "A song about hope and rebuilding", "genre": "Afrobeats"}
        with patch.dict(os.environ, {
            "OPENAI_LYRICS_MODEL": "test-model",
            "OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS": "1.0",
            "OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS": "2.0",
            "OPENAI_LYRICS_MAX_OUTPUT_TOKENS": "5000",
            "AI_COST_ESTIMATE_MARGIN": "1.2",
        }):
            amount, details = estimate_job_cost("openai", Capability.LYRICS, payload)
        self.assertGreater(amount, Decimal("0"))
        self.assertEqual(details["model"], "test-model")

    def test_elevenlabs_uses_operator_configured_effective_plan_rate(self):
        payload = {"prompt": "Instrumental Afrobeats with warm bass", "music_length_ms": 60000}
        with patch.dict(os.environ, {
            "ELEVENLABS_MUSIC_COST_PER_MINUTE_USD": "0.50",
            "AI_COST_ESTIMATE_MARGIN": "1.2",
        }):
            amount, details = estimate_job_cost("elevenlabs", Capability.INSTRUMENTAL, payload)
        self.assertEqual(amount, Decimal("0.6000"))
        self.assertEqual(details["duration_seconds"], 60)


    def test_full_song_estimate_requires_lyrics_and_singing_plan(self):
        plan = {
            "positive_global_styles": ["Afrobeats", "melodic vocal performance"],
            "negative_global_styles": [],
            "chunks": [{
                "text": "I rise again with hope in my heart",
                "duration_ms": 120000,
                "positive_styles": ["Afrobeats", "melodic singing", "expressive lead vocals"],
                "negative_styles": ["spoken voiceover"],
            }],
        }
        with patch.dict(os.environ, {
            "ELEVENLABS_MUSIC_COST_PER_MINUTE_USD": "0.50",
            "AI_COST_ESTIMATE_MARGIN": "1.2",
        }):
            amount, details = estimate_job_cost("elevenlabs", Capability.FULL_SONG, {
                "composition_plan": plan,
                "model_id": "music_v2_5",
            })
        self.assertEqual(amount, Decimal("1.2000"))
        self.assertEqual(details["duration_seconds"], 120)

    def test_missing_vendor_pricing_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                estimate_job_cost("elevenlabs", Capability.INSTRUMENTAL, {
                    "prompt": "Instrumental", "music_length_ms": 30000,
                })


if __name__ == "__main__":
    unittest.main()
