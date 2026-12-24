import unittest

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


if __name__ == "__main__":
    unittest.main()
