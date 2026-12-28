import os
import re
import shutil
import sys
import tempfile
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
        self.tmpdir = tempfile.mkdtemp(prefix="chatfam_test_")
        self.db_path = os.path.join(self.tmpdir, "test_chatfam.db")
        with patch.dict(os.environ, {"VERCEL": ""}, clear=False):
            self.store = voice_app.FamilyStore(db_url="", sqlite_path=self.db_path)
        voice_app.app.config["STORE_OVERRIDE"] = self.store
        self.client = voice_app.app.test_client()

    def tearDown(self):
        voice_app.app.config.pop("STORE_OVERRIDE", None)
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_index_dom_integrity_and_security_headers(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Chú Nhị", html)
        self.assertIn("Cô Mỹ", html)
        self.assertIn("apple-mobile-web-app-capable", html)
        self.assertIn("playsinline", html)
        self.assertIn("cfgChuNhiHealth", html)
        self.assertIn("cfgCoMyHealth", html)
        self.assertIn("familyMemoryList", html)
        self.assertIn("familyTranscriptsList", html)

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
            payload = ok.get_json()
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["serverStorage"])
            self.assertIn("cf_family_auth=", ok.headers.get("Set-Cookie", ""))

    def test_family_profile_requires_pin_and_persists_parent_info(self):
        unauth = self.client.get("/api/family/profile", headers={"Origin": "http://localhost"})
        self.assertEqual(unauth.status_code, 401)

        with patch.dict(os.environ, {"FAMILY_PIN": "2468"}):
            pin_resp = self.client.post(
                "/api/family/verify-pin",
                json={"pin": "2468"},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(pin_resp.status_code, 200)

        save_resp = self.client.post(
            "/api/family/profile",
            json={
                "voice": "Aoede",
                "speedMode": "slow",
                "childName": "Hiếu",
                "childPhone": "0901234567",
                "chuNhiAge": "62 tuổi (1964)",
                "chuNhiHealth": "Huyết áp nhẹ, uống thuốc 7h sáng",
                "chuNhiNotes": "Chú thích uống trà sáng và xem thời sự",
                "coMyAge": "60 tuổi (1966)",
                "coMyHealth": "Đau khớp gối nhẹ khi trời lạnh",
                "coMyNotes": "Cô thích trồng lan và nấu canh chua",
                "dailyReminders": "Nhắc chú uống thuốc huyết áp lúc 7h sáng",
            },
            headers={"Origin": "http://localhost"},
        )
        self.assertEqual(save_resp.status_code, 200)
        saved = save_resp.get_json()
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["serverStorage"])
        self.assertEqual(saved["profile"]["chuNhiHealth"], "Huyết áp nhẹ, uống thuốc 7h sáng")
        self.assertEqual(saved["profile"]["coMyHealth"], "Đau khớp gối nhẹ khi trời lạnh")

        fetch_resp = self.client.get("/api/family/profile", headers={"Origin": "http://localhost"})
        self.assertEqual(fetch_resp.status_code, 200)
        fetched = fetch_resp.get_json()["profile"]
        self.assertEqual(fetched["chuNhiAge"], "62 tuổi (1964)")
        self.assertEqual(fetched["coMyNotes"], "Cô thích trồng lan và nấu canh chua")

    def test_transcript_autosave_list_delete_and_memory_injection(self):
        # Auto-saving transcript works from an active session without requiring PIN
        post_tr = self.client.post(
            "/api/family/transcripts",
            json={
                "sessionUid": "sess_chu_nhi_01",
                "speaker": "chu_nhi",
                "title": "Chú Nhị kể chuyện buổi sáng",
                "summary": "Chú đã uống thuốc huyết áp và đi bộ công viên.",
                "turns": [
                    {"role": "user", "text": "Sáng nay chú uống thuốc huyết áp rồi con ạ.", "ts": 1700000001},
                    {"role": "assistant", "text": "Dạ tốt quá chú Nhị ơi, chú nhớ uống thêm nước ấm nhé.", "ts": 1700000005},
                ],
                "startedAt": 1700000000,
            },
            headers={"Origin": "http://localhost"},
        )
        self.assertEqual(post_tr.status_code, 200)
        self.assertTrue(post_tr.get_json()["ok"])

        # Reading or deleting saved transcripts requires Family PIN
        unauth_list = self.client.get("/api/family/transcripts", headers={"Origin": "http://localhost"})
        self.assertEqual(unauth_list.status_code, 401)
        unauth_del = self.client.delete("/api/family/transcripts/sess_chu_nhi_01", headers={"Origin": "http://localhost"})
        self.assertEqual(unauth_del.status_code, 401)

        with patch.dict(os.environ, {"FAMILY_PIN": "2468"}):
            self.client.post(
                "/api/family/verify-pin",
                json={"pin": "2468"},
                headers={"Origin": "http://localhost"},
            )

        listed = self.client.get("/api/family/transcripts", headers={"Origin": "http://localhost"})
        self.assertEqual(listed.status_code, 200)
        items = listed.get_json()["transcripts"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["sessionUid"], "sess_chu_nhi_01")
        self.assertEqual(len(items[0]["turns"]), 2)

        # Verify live session injects server-stored transcript memory + parent health profile
        calls = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append((url, headers, json))
            if url.endswith("/v1beta/interactions"):
                return _FakeResp(200, {"id": "inter_mem_01"})
            if url.endswith("/v1beta/interactions/inter_mem_01/auth_tokens"):
                return _FakeResp(200, {"auth_token": "auth_tokens/ephemeral_mem"})
            return _FakeResp(404, {})

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_secret_api_key_value_123"}), patch.object(
            voice_app.requests, "post", side_effect=fake_post
        ):
            r = self.client.post(
                "/api/live/session",
                json={
                    "speaker": "chu_nhi",
                    "chuNhiHealth": "Huyết áp nhẹ, uống thuốc 7h sáng",
                    "coMyHealth": "Đau khớp gối nhẹ",
                },
                headers={"Origin": "http://localhost"},
            )
        self.assertEqual(r.status_code, 200)
        prompt = calls[0][2]["system_instruction"]
        self.assertIn("Huyết áp nhẹ, uống thuốc 7h sáng", prompt)
        self.assertIn("Đau khớp gối nhẹ", prompt)
        self.assertIn("Chú đã uống thuốc huyết áp và đi bộ công viên.", prompt)

        # Delete saved transcript
        del_resp = self.client.delete("/api/family/transcripts/sess_chu_nhi_01", headers={"Origin": "http://localhost"})
        self.assertEqual(del_resp.status_code, 200)
        after_del = self.client.get("/api/family/transcripts", headers={"Origin": "http://localhost"}).get_json()["transcripts"]
        self.assertEqual(len(after_del), 0)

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
                    "chuNhiAge": "61 tuổi",
                    "chuNhiHealth": "Tiểu đường nhẹ, hạn chế đồ ngọt",
                    "chuNhiNotes": "Chú thích uống trà sáng",
                    "coMyAge": "59 tuổi",
                    "coMyHealth": "Hay mất ngủ nhẹ",
                    "coMyNotes": "Cô thích chăm vườn rau",
                    "childName": "Hiếu",
                    "recentMemory": "- Hôm qua chú Nhị kể đã tỉa cây mai ngoài sân.",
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
        prompt = create_body["system_instruction"]
        self.assertIn("Nguyễn Kim Nhĩ", prompt)
        self.assertIn("chú Nhị", prompt)
        self.assertIn("Tiểu đường nhẹ, hạn chế đồ ngọt", prompt)
        self.assertIn("Chú thích uống trà sáng", prompt)
        self.assertIn("Hay mất ngủ nhẹ", prompt)
        self.assertIn("tỉa cây mai ngoài sân", prompt)
        self.assertIn("OTP", prompt)

    def test_continuous_memory_consolidation_and_anti_reask_prompt(self):
        # Unauthenticated direct memory read/write requires PIN
        unauth = self.client.get("/api/family/memory", headers={"Origin": "http://localhost"})
        self.assertEqual(unauth.status_code, 401)

        # Simulate Gemini Helium extraction response for /v1/interactions
        consolidate_calls = []

        def fake_post(url, headers=None, json=None, timeout=None):
            consolidate_calls.append((url, headers, json))
            if url == "https://generativelanguage.googleapis.com/v1/interactions":
                return _FakeResp(
                    200,
                    {
                        "id": "inter_mem_extract_1",
                        "steps": [
                            {
                                "type": "model_output",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": (
                                            '{"facts":['
                                            '{"person":"chu_nhi","category":"routine","fact":"Chú Nhị sống ở Biên Hòa và uống trà mạn lúc 6h sáng mỗi ngày."},'
                                            '{"person":"co_my","category":"preference","fact":"Cô Mỹ rất thích nấu canh chua cá lóc cho con cháu cuối tuần."}'
                                            '],"ongoingTopics":["Chủ nhật này con trai tên Hiếu sẽ về nhà ăn cơm."],'
                                            '"sessionSummary":"Chú Nhị và cô Mỹ kể chuyện sinh hoạt sáng và hẹn cuối tuần Hiếu về."}'
                                        ),
                                    }
                                ],
                            }
                        ],
                    },
                )
            if url.endswith("/v1beta/interactions"):
                return _FakeResp(200, {"id": "inter_live_after_mem"})
            if url.endswith("/v1beta/interactions/inter_live_after_mem/auth_tokens"):
                return _FakeResp(200, {"auth_token": "auth_tokens/ephemeral_after_mem"})
            return _FakeResp(404, {})

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_secret_api_key_value_123"}), patch.object(
            voice_app.requests, "post", side_effect=fake_post
        ):
            r_cons = self.client.post(
                "/api/family/memory/consolidate",
                json={
                    "sessionUid": "sess_mem_01",
                    "speaker": "both",
                    "title": "Trò chuyện sáng",
                    "turns": [
                        {"role": "user", "speakerLabel": "Chú Nhị", "text": "Chú ở Biên Hòa, sáng nào 6 giờ chú cũng pha trà mạn."},
                        {"role": "user", "speakerLabel": "Cô Mỹ", "text": "Cô hay nấu canh chua cá lóc, chủ nhật này Hiếu về ăn cơm."},
                    ],
                },
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(r_cons.status_code, 200)
            cdata = r_cons.get_json()
            self.assertTrue(cdata["ok"])
            self.assertTrue(cdata["aiUsed"])
            self.assertEqual(cdata["newFactsCount"], 2)
            self.assertEqual(len(cdata["memory"]["facts"]), 2)
            self.assertIn("Biên Hòa", cdata["memory"]["facts"][0]["fact"])
            self.assertEqual(consolidate_calls[0][2]["model"], "gemini-helium")

            # Next live session automatically injects consolidated long-term memory + anti-reask rules
            r_live = self.client.post(
                "/api/live/session",
                json={"speaker": "both"},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(r_live.status_code, 200)
            ldata = r_live.get_json()
            self.assertIn("không giới thiệu lại như mới quen", ldata["greetingPrompt"])
            live_prompt = consolidate_calls[1][2]["system_instruction"]
            self.assertIn("TUYỆT ĐỐI KHÔNG HỎI LẠI", live_prompt)
            self.assertIn("Chú Nhị sống ở Biên Hòa", live_prompt)
            self.assertIn("canh chua cá lóc", live_prompt)
            self.assertIn("Chủ nhật này con trai tên Hiếu sẽ về nhà ăn cơm.", live_prompt)

        # Verify PIN-authenticated family member can read & edit memory
        with patch.dict(os.environ, {"FAMILY_PIN": "2468"}):
            pin_r = self.client.post(
                "/api/family/verify-pin",
                json={"pin": "2468"},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(pin_r.status_code, 200)
            self.assertEqual(len(pin_r.get_json()["memory"]["facts"]), 2)

        mem_get = self.client.get("/api/family/memory", headers={"Origin": "http://localhost"})
        self.assertEqual(mem_get.status_code, 200)
        self.assertEqual(len(mem_get.get_json()["memory"]["facts"]), 2)

    def test_memory_consolidation_fallback_when_ai_api_fails(self):
        def failing_post(url, headers=None, json=None, timeout=None):
            return _FakeResp(503, {"error": {"message": "temporarily unavailable"}})

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_secret_api_key_value_123"}), patch.object(
            voice_app.requests, "post", side_effect=failing_post
        ):
            r = self.client.post(
                "/api/family/memory/consolidate",
                json={
                    "sessionUid": "sess_fb_01",
                    "speaker": "chu_nhi",
                    "turns": [
                        {"role": "user", "speakerLabel": "Chú Nhị", "text": "Sáng nay chú ăn phở bò tái nạm rất ngon."}
                    ],
                },
                headers={"Origin": "http://localhost"},
            )
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["aiUsed"])
        self.assertEqual(data["newFactsCount"], 1)
        self.assertIn("phở bò tái nạm", data["memory"]["facts"][0]["fact"])

    def test_cross_origin_rejected(self):
        r = self.client.post(
            "/api/live/session",
            json={"speaker": "both"},
            headers={"Origin": "https://evil.example.com"},
        )
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
