import unittest
from unittest.mock import patch

from providers import Capability, ProviderRegistry


class ProviderRegistryTests(unittest.TestCase):
    def test_all_capabilities_are_explicitly_unconfigured_by_default(self):
        statuses = ProviderRegistry(environ={}).status()
        self.assertEqual(len(statuses), len(Capability))
        self.assertTrue(all(item["state"] == "unconfigured" for item in statuses))
        self.assertTrue(all(item["available"] is False for item in statuses))

    def test_selected_provider_without_key_is_not_available(self):
        registry = ProviderRegistry(environ={"AI_SINGING_PROVIDER": "vendor-x"})
        status = next(item for item in registry.status() if item["capability"] == "singing_vocals")
        self.assertEqual(status["state"], "missing_credentials")
        self.assertFalse(status["available"])

    def test_provider_specific_key_is_recognized_without_exposing_it(self):
        class Adapter:
            provider_id = "elevenlabs"
            capabilities = frozenset({Capability.FULL_SONG})

            async def health_check(self):
                return None

            async def submit(self, capability, payload):
                return None

            async def get_job(self, provider_job_id):
                return None

            async def cancel(self, provider_job_id):
                return False

        registry = ProviderRegistry(environ={
            "AI_FULL_SONG_PROVIDER": "elevenlabs",
            "ELEVENLABS_API_KEY": "do-not-expose-this",
        })
        registry.register(Adapter())
        status = next(item for item in registry.status() if item["capability"] == "full_song_singing")
        self.assertEqual(status["state"], "configured_unverified")
        self.assertNotIn("do-not-expose-this", repr(status))
        self.assertFalse(status["available"])

    def test_runway_secret_is_recognized_without_exposure(self):
        class Adapter:
            provider_id = "runway"
            capabilities = frozenset({Capability.TEXT_TO_VIDEO})

            async def health_check(self):
                return None

            async def submit(self, capability, payload):
                return None

            async def get_job(self, provider_job_id, context=None):
                return None

            async def cancel(self, provider_job_id):
                return False

        registry = ProviderRegistry(environ={
            "AI_VIDEO_PROVIDER": "runway",
            "RUNWAYML_API_SECRET": "never-expose-runway-secret",
        })
        registry.register(Adapter())
        status = next(item for item in registry.status() if item["capability"] == "text_to_video")
        self.assertEqual(status["state"], "configured_unverified")
        self.assertNotIn("never-expose-runway-secret", repr(status))

    def test_credentials_do_not_claim_provider_is_installed(self):
        registry = ProviderRegistry(environ={
            "AI_SINGING_PROVIDER": "vendor-x",
            "AI_SINGING_API_KEY": "never-return-this-secret",
        })
        status = next(item for item in registry.status() if item["capability"] == "singing_vocals")
        self.assertEqual(status["state"], "adapter_unavailable")
        self.assertNotIn("never-return-this-secret", repr(status))
        self.assertFalse(status["available"])

    def test_status_separates_unsupported_from_credentials(self):
        from providers import enrich_capability_status
        rows = [{
            "capability": "audio_to_video", "provider": "some-vendor",
            "state": "configured_unverified", "credential_present": True,
            "available": False,
        }]
        result = enrich_capability_status(rows, environ={
            "AI_USER_DAILY_BUDGET_USD": "1",
        })[0]
        self.assertEqual(result["implementation_state"], "unsupported")
        self.assertEqual(result["state"], "unsupported")
        self.assertFalse(result["available"])

    def test_supported_provider_is_blocked_when_paid_budget_missing(self):
        from providers import enrich_capability_status
        rows = [{
            "capability": "lyrics", "provider": "openai",
            "state": "configured_unverified", "credential_present": True,
            "available": False,
        }]
        result = enrich_capability_status(rows, environ={
            "OPENAI_LYRICS_MODEL": "test-model",
            "OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS": "1",
            "OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS": "1",
        })[0]
        self.assertEqual(result["implementation_state"], "implemented")
        self.assertEqual(result["state"], "paid_generation_disabled")
        self.assertFalse(result["billing_ready"])

    def test_supported_provider_reports_infrastructure_blockers(self):
        from providers import enrich_capability_status
        rows = [{
            "capability": "lyrics", "provider": "openai",
            "state": "configured_unverified", "credential_present": True,
            "available": False,
        }]
        result = enrich_capability_status(rows, environ={
            "OPENAI_LYRICS_MODEL": "test-model",
            "OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS": "1",
            "OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS": "1",
            "AI_USER_DAILY_BUDGET_USD": "1",
        })[0]
        self.assertEqual(result["state"], "infrastructure_blocked")
        self.assertIn("REDIS_URL", result["missing_infrastructure"])
        self.assertFalse(result["available"])

    def test_free_local_capabilities_are_independent_of_ai_credentials(self):
        from providers import enrich_capability_status
        self.assertEqual(enrich_capability_status([], environ={}), [])

    def test_implemented_capability_without_provider_selection_is_not_unsupported(self):
        from providers import enrich_capability_status
        result = enrich_capability_status([{
            "capability": "lyrics", "provider": "none",
            "state": "unconfigured", "credential_present": False,
            "available": False,
        }], environ={})[0]
        self.assertEqual(result["implementation_state"], "implemented")
        self.assertEqual(result["state"], "unconfigured")

    def test_supported_capability_requires_all_pricing_and_infrastructure_gates(self):
        from providers import enrich_capability_status
        env = {
            "OPENAI_LYRICS_MODEL": "test-model",
            "OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS": "1",
            "OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS": "1",
            "AI_USER_DAILY_BUDGET_USD": "1",
            "DATABASE_URL": "postgresql://test",
            "REDIS_URL": "redis://test",
            "STORAGE_PROVIDER": "s3",
            "S3_ENDPOINT_URL": "https://s3.example.test",
            "S3_REGION": "test",
            "S3_BUCKET": "private-test",
            "S3_ACCESS_KEY_ID": "test",
            "S3_SECRET_ACCESS_KEY": "test",
            "MAX_USER_STORAGE_BYTES": "1024",
        }
        result = enrich_capability_status([{
            "capability": "lyrics", "provider": "openai",
            "state": "configured_unverified", "credential_present": True,
            "available": False,
        }], environ=env)[0]
        self.assertEqual(result["state"], "configured_unverified")
        self.assertTrue(result["billing_ready"])
        self.assertFalse(result["available"])

    def test_builtin_adapters_are_registered_without_credentials(self):
        from provider_adapters import build_provider_registry
        with patch.dict("os.environ", {}, clear=True):
            registry = build_provider_registry()
            self.assertIsNotNone(registry.get_adapter("elevenlabs"))
            self.assertIsNotNone(registry.get_adapter("runway"))
            self.assertIsNotNone(registry.get_adapter("openai"))
            statuses = registry.status()
            self.assertTrue(all(item["state"] == "unconfigured" for item in statuses))
            self.assertTrue(all(item["available"] is False for item in statuses))


if __name__ == "__main__":
    unittest.main()
