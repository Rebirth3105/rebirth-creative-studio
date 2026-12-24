import unittest

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth_routes import get_auth_db
from models import Base
from server import app


class RenderAuthenticationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)

        def override_db():
            with self.factory() as session:
                yield session

        app.dependency_overrides[get_auth_db] = override_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        app.dependency_overrides.pop(get_auth_db, None)
        await self.client.aclose()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    async def test_ffmpeg_upload_route_rejects_anonymous_user(self):
        response = await self.client.post(
            "/api/render-video",
            files=[("files", ("clip.mp4", b"not-a-real-video", "video/mp4"))],
        )
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
