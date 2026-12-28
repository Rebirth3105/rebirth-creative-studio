import unittest

import httpx
from server import app


class ApplicationRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_safe_capability_endpoint_does_not_require_database(self):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.get("/api/capabilities")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("capabilities", payload)
        self.assertTrue(all("api_key" not in item for item in payload["capabilities"]))


if __name__ == "__main__":
    unittest.main()
