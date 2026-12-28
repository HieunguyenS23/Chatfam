import os
import re
import sys
import unittest
from unittest.mock import patch

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

import app as voice_app  # noqa: E402


class _FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class VoiceCompanionTests(unittest.TestCase):
    def setUp(self):
        voice_app._RATE_BUCKETS.clear()
        self.client = voice_app.app.test_client()

    def test_index_dom_integrity_and_security_headers(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Chú Nhị", html)
        self.assertIn("Cô Mỹ", html)
        self.assertIn('apple-mobile-web-app-capable', html)
        self.assertIn('playsinline', html)

        # Verify every getElementById in static/app.js exists in index.html
        with open(os.path.join(PROJECT_DIR, "static", "app.js"), encoding="utf-8") as fh:
            js_src = fh.read()
        html_ids = set(re.findall(r'id="([^"]+)"', html))
        for js_id in re.findall(r'document\.getElementById\("([^"]+)"\)', js_src):
            self.assertIn(js_id, html_ids, f"Missing DOM id in index.html: {js_id}")

        # Verify security headers & CSP
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        csp = resp.headers.get("Content-Security-Policy", "")
        self.assertIn("https://generativelanguage.googleapis.com", csp)
        self.assertIn("https://esm.sh", csp)

    def test_family_pin_verification(self):
        with patch.dict(os.environ, {"FAMILY_PIN": "2468"}):
            bad = self.client.post(
                "/api/family/verify-pin",
                json={"pin": "0000"},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(bad.status_code, 401)
            ok = self.client.post(
                "/api/family/verify-pin",
                json={"pin": "2468"},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.get_json()["ok"])

    def test_live_session_mints_ephemeral_token_and_personalizes_prompt(self):
        calls = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append((url, headers, json))
            if url.endswith("/v1beta/interactions"):
                return _FakeResp(200, {"id": "inter_test_123"})
            if url.endswith("/v1beta/interactions/inter_test_123/auth_tokens"):
                return _FakeResp(200, {"auth_token": "auth_tokens/ephemeral_xyz"})
            return _FakeResp(404, {})

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_secret_api_key_value_123"}), patch.object(
            voice_app.requests, "post", side_effect=fake_post
        ):
            r = self.client.post(
                "/api/live/session",
                json={
                    "speaker": "chu_nhi",
                    "voice": "Fola",
                    "speedMode": "slow",
                    "chuNhiNotes": "Chú thích uống trà sáng",
                    "childName": "Hiếu",
                },
                headers={"Origin": "http://localhost"},
            )
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["interactionId"], "inter_test_123")
        self.assertEqual(data["authToken"], "auth_tokens/ephemeral_xyz")
        # Ensure API key is NEVER leaked to the client response
        self.assertNotIn("test_secret_api_key_value_123", r.get_data(as_text=True))

        # Verify v1beta payload conforms strictly to gemini-live-1 Live Interactions spec
        create_url, create_hdrs, create_body = calls[0]
        self.assertEqual(create_url, "https://generativelanguage.googleapis.com/v1beta/interactions")
        self.assertEqual(create_hdrs["x-goog-api-key"], "test_secret_api_key_value_123")
        self.assertEqual(create_body["model"], "gemini-live-1")
        self.assertIs(create_body["store"], False)
        self.assertEqual(create_body["generation_config"]["thinking_level"], "minimal")
        self.assertIsInstance(create_body["generation_config"]["speech_config"], list)
        self.assertEqual(create_body["generation_config"]["speech_config"][0]["language"], "vi-VN")
        self.assertIn("Nguyễn Kim Nhĩ", create_body["system_instruction"])
        self.assertIn("chú Nhị", create_body["system_instruction"])
        self.assertIn("Chú thích uống trà sáng", create_body["system_instruction"])
        self.assertIn("OTP", create_body["system_instruction"])

    def test_cross_origin_rejected(self):
        r = self.client.post(
            "/api/live/session",
            json={"speaker": "both"},
            headers={"Origin": "https://evil.example.com"},
        )
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
