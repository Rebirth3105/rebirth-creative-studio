import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth_routes import get_auth_db, router
from models import Base


class AuthenticationRouteTests(unittest.IsolatedAsyncioTestCase):
    TEST_PASSWORD = "p" * 16
    async def asyncSetUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router)

        def override_db():
            with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_auth_db] = override_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )
        self.env = patch.dict(os.environ, {
            "AUTH_SECRET_KEY": "a" * 48,
            "REGISTRATION_INVITE_CODE": "invite-" + "b" * 32,
            "APP_BASE_URL": "http://testserver",
        })
        self.env.start()

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    async def _csrf(self):
        response = await self.client.get("/api/auth/csrf")
        self.assertEqual(response.status_code, 200)
        return response.json()["csrf_token"]

    async def test_email_parser_normalizes_and_rejects_adversarial_input(self):
        from fastapi import HTTPException
        from auth_routes import _email

        self.assertEqual(_email("STUDIO@EXAMPLE.COM"), "studio@example.com")
        with self.assertRaises(HTTPException):
            _email("!" * 300)
        with self.assertRaises(HTTPException):
            _email("a" * 321 + "@example.com")

    async def test_invite_registration_login_me_and_revocation(self):
        csrf = await self._csrf()
        registered = await self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "studio@example.com",
                "password": self.TEST_PASSWORD,
                "invite_code": "invite-" + "b" * 32,
            },
        )
        self.assertEqual(registered.status_code, 200, registered.text)
        self.assertNotIn("password", registered.json())
        self.assertIn("rebirth_session", self.client.cookies)
        csrf = self.client.cookies.get("rebirth_csrf")

        me = await self.client.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "studio@example.com")

        logout = await self.client.post(
            "/api/auth/logout", headers={"X-CSRF-Token": csrf}
        )
        self.assertEqual(logout.status_code, 200)
        denied = await self.client.get("/api/auth/me")
        self.assertEqual(denied.status_code, 401)

        csrf = await self._csrf()
        login = await self.client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf},
            json={"email": "STUDIO@example.com", "password": self.TEST_PASSWORD},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual((await self.client.get("/api/auth/me")).status_code, 200)

    async def test_login_requires_csrf_and_registration_invite(self):
        csrf = await self._csrf()
        bad_csrf = await self.client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": self.TEST_PASSWORD},
        )
        self.assertEqual(bad_csrf.status_code, 403)
        denied = await self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "studio@example.com",
                "password": self.TEST_PASSWORD,
                "invite_code": "wrong",
            },
        )
        self.assertEqual(denied.status_code, 403)


if __name__ == "__main__":
    unittest.main()
