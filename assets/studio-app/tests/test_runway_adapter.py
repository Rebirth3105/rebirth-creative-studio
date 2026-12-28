import unittest
from decimal import Decimal

from adapters.runway_video import (build_runway_request, estimate_runway_cost, _allowed_output_host,
    build_runway_image_request, estimate_runway_image_cost)

from pricing import estimate_job_cost
from providers import Capability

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

    def test_image_to_video_uses_gen4_turbo_and_private_source_url(self):
        request = build_runway_image_request({
            "_source_image_url": "https://private-bucket.example/signed-object?signature=short-lived",
            "promptText": "A slow cinematic camera push toward the subject",
            "duration": 5,
            "ratio": "1280:720",
        })
        self.assertEqual(request["model"], "gen4_turbo")
        self.assertEqual(request["promptImage"], "https://private-bucket.example/signed-object?signature=short-lived")
        self.assertEqual(request["duration"], 5)
        self.assertEqual(request["ratio"], "1280:720")

    def test_image_to_video_cost_uses_published_gen4_turbo_rate(self):
        credits, cost = estimate_runway_image_cost(5)
        self.assertEqual(credits, 25)
        self.assertEqual(cost, Decimal("0.25"))

    def test_image_to_video_server_estimate_does_not_require_client_signed_url(self):
        estimate, details = estimate_job_cost("runway", Capability.IMAGE_TO_VIDEO, {
            "source_asset_id": "00000000-0000-0000-0000-000000000001",
            "promptText": "A person turns toward the camera",
            "duration": 5,
            "ratio": "1280:720",
        })
        self.assertEqual(estimate, Decimal("0.2500"))
        self.assertEqual(details["credits"], 25)
        self.assertEqual(details["model"], "gen4_turbo")

    def test_image_to_video_rejects_missing_source_prompt_and_invalid_duration(self):
        with self.assertRaises(ValueError):
            build_runway_image_request({"promptText": "move"})
        with self.assertRaises(ValueError):
            build_runway_image_request({
                "_source_image_url": "https://bucket.example/image.jpg",
                "promptText": "move", "duration": 11,
            })
        with self.assertRaises(ValueError):
            build_runway_image_request({
                "_source_image_url": "https://bucket.example/image.jpg",
                "promptText": "move", "ratio": "16:9",
            })

    def test_output_url_allowlist_rejects_non_provider_hosts(self):
        self.assertTrue(_allowed_output_host("https://cdn.runwayml.com/output.mp4"))
        self.assertTrue(_allowed_output_host("https://dnznrvs05pmza.cloudfront.net/output.mp4"))
        self.assertFalse(_allowed_output_host("http://cdn.runwayml.com/output.mp4"))
        self.assertFalse(_allowed_output_host("https://127.0.0.1/private"))


if __name__ == "__main__":
    unittest.main()
