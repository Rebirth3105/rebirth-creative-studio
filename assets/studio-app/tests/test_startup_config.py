import unittest

from startup_config import validate_startup_configuration


class StartupConfigurationTests(unittest.TestCase):
    def test_unconfigured_optional_services_warn_without_preventing_local_app(self):
        warnings = validate_startup_configuration({})
        self.assertTrue(any("DATABASE_URL" in item for item in warnings))
        self.assertTrue(any("REDIS_URL" in item for item in warnings))
        self.assertTrue(any("AI_USER_DAILY_BUDGET_USD" in item for item in warnings))
        self.assertTrue(all("key=" not in item.lower() for item in warnings))

    def test_short_auth_secret_fails_fast(self):
        with self.assertRaisesRegex(ValueError, "AUTH_SECRET_KEY"):
            validate_startup_configuration({"AUTH_SECRET_KEY": "short"})

    def test_production_requires_https_base_url(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            validate_startup_configuration({
                "ENVIRONMENT": "production",
                "APP_BASE_URL": "http://studio.example",
            })

    def test_redis_and_budget_values_are_validated(self):
        with self.assertRaisesRegex(ValueError, "REDIS_URL"):
            validate_startup_configuration({"REDIS_URL": "https://redis.example"})
        with self.assertRaisesRegex(ValueError, "AI_USER_DAILY_BUDGET_USD"):
            validate_startup_configuration({"AI_USER_DAILY_BUDGET_USD": "0"})


    def test_cors_rejects_wildcard_origins_with_credentials(self):
        with self.assertRaisesRegex(ValueError, "wildcard"):
            validate_startup_configuration({"ALLOWED_ORIGINS": "*"})

    def test_s3_credentials_must_be_a_pair(self):
        with self.assertRaisesRegex(ValueError, "configured together"):
            validate_startup_configuration({"S3_ACCESS_KEY_ID": "x" * 24})


if __name__ == "__main__":
    unittest.main()
