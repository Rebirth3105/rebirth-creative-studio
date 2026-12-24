import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from auth import decode_session_token, hash_password, issue_session_token, verify_password


class AuthenticationPrimitiveTests(unittest.TestCase):
    def test_argon2_password_hash_verifies_without_plaintext_storage(self):
        password = "Correct-Horse-Battery-42"
        hashed = hash_password(password)
        self.assertNotEqual(hashed, password)
        self.assertTrue(verify_password(hashed, password))
        self.assertFalse(verify_password(hashed, "wrong-password"))

    def test_password_policy_rejects_short_passwords(self):
        with self.assertRaises(ValueError):
            hash_password("short")

    def test_signed_session_token_is_bound_to_user_and_revocable_session_id(self):
        with patch.dict(os.environ, {"AUTH_SECRET_KEY": "a" * 48}):
            token, session_id, digest, expires = issue_session_token(
                "9a4f7e21-ec66-4f68-a4b1-3ad4a54a2c2d",
                now=datetime(2026, 12, 24, tzinfo=timezone.utc),
            )
            claims = decode_session_token(token)
            self.assertEqual(claims["sid"], str(session_id))
            self.assertEqual(claims["sub"], "9a4f7e21-ec66-4f68-a4b1-3ad4a54a2c2d")
            self.assertEqual(len(digest), 64)
            self.assertGreater(expires.timestamp(), claims["iat"])

    def test_weak_auth_secret_is_rejected(self):
        with patch.dict(os.environ, {"AUTH_SECRET_KEY": "weak"}):
            with self.assertRaises(RuntimeError):
                issue_session_token("9a4f7e21-ec66-4f68-a4b1-3ad4a54a2c2d")


if __name__ == "__main__":
    unittest.main()
