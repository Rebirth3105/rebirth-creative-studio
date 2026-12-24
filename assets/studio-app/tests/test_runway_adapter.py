import unittest
from decimal import Decimal

from adapters.runway_video import build_runway_request, estimate_runway_cost, _allowed_output_host


class RunwayVideoRequestTests(unittest.TestCase):
    def test_cost_estimate_uses_documented_credit_rates(self):
        credits, cost = estimate_runway_cost(5, "720p")
        self.assertEqual(credits, 36)
        self.assertEqual(cost, Decimal("0.36"))

    def test_text_video_request_is_real_video_generation(self):
        request = build_runway_request({
            "promptText": "A cinematic Lagos night market in the rain",
            "duration": 5,
            "resolution": "720p",
            "ratio": "16:9",
        })
        self.assertEqual(request["model"], "pixverse_v7")
        self.assertEqual(request["audio"], False)
        self.assertEqual(request["duration"], 5)

    def test_prompt_and_duration_are_bounded(self):
        with self.assertRaises(ValueError):
            build_runway_request({"promptText": "x" * 2049})
        with self.assertRaises(ValueError):
            build_runway_request({"promptText": "short", "duration": 61})

    def test_output_url_allowlist_rejects_non_provider_hosts(self):
        self.assertTrue(_allowed_output_host("https://cdn.runwayml.com/output.mp4"))
        self.assertTrue(_allowed_output_host("https://dnznrvs05pmza.cloudfront.net/output.mp4"))
        self.assertFalse(_allowed_output_host("http://cdn.runwayml.com/output.mp4"))
        self.assertFalse(_allowed_output_host("https://127.0.0.1/private"))


if __name__ == "__main__":
    unittest.main()
