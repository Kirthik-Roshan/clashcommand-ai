from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.main import create_app


class BrowserSecurityTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(Path(directory) / "test.sqlite3"),
                                                   base_url="http://127.0.0.1:8345"))

    def test_local_api_has_security_headers(self):
        response = self.client.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Cross-Origin-Resource-Policy"], "same-origin")

    def test_api_rejects_other_origins_and_nonlocal_hosts(self):
        for headers in (
            {"Host": "example.invalid"},
            {"Origin": "https://example.invalid"},
            {"Origin": "http://127.0.0.1:9876"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(headers=headers):
                response = self.client.post("/api/v1/simulations", headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"]["code"], "UNTRUSTED_REQUEST")
        self.assertEqual(self.client.get("/api/v1/health", headers={"Host": "[::1]:8345"}).status_code, 200)
        response = self.client.post("/api/v1/simulations", headers={"Origin": "http://127.0.0.1:8345"})
        self.assertEqual(response.status_code, 201)

    def test_websocket_rejects_other_origins_before_handshake(self):
        headers = {"Origin": "https://example.invalid"}
        with self.assertRaises(WebSocketDisconnect) as rejected:
            with self.client.websocket_connect("/api/v1/mobile/sessions/test/coach", headers=headers):
                self.fail("Untrusted origin was accepted")
        self.assertEqual(rejected.exception.code, 1008)

    def test_validation_response_does_not_echo_raw_inputs(self):
        marker = "private-input-placeholder"
        response = self.client.post("/api/v1/simulations", params={"scenario": marker})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(marker, response.text)
        self.assertEqual(response.json()["detail"][0]["loc"], ["query", "scenario"])
