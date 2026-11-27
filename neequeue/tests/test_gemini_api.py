"""ชุดทดสอบ Gemini, cache, quota fallback, grounding และ endpoint แชต"""

import json
import os
import threading
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import server
from server import (
    GEMINI_FALLBACK_MODELS,
    MODEL,
    NeeQueueHandler,
    ResponseCache,
    answer_chat_locally,
    chat_system_instruction,
    request_assistant,
    request_gemini,
)


class GeminiApiTests(unittest.TestCase):
    """ทดสอบการเรียก Gemini การจัดการโควตา แคช และ fallback ของแชต"""
    @classmethod
    def setUpClass(cls):
        cls.http_server = ThreadingHTTPServer(("127.0.0.1", 0), NeeQueueHandler)
        cls.server_thread = threading.Thread(target=cls.http_server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.server_url = f"http://127.0.0.1:{cls.http_server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.http_server.shutdown()
        cls.http_server.server_close()
        cls.server_thread.join()

    def setUp(self):
        self.cache_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.cache_directory.cleanup)
        cache_path = os.path.join(self.cache_directory.name, "chat_cache.json")
        self.cache_patcher = patch("server.CHAT_RESPONSE_CACHE", ResponseCache(cache_path))
        self.cache_patcher.start()
        self.addCleanup(self.cache_patcher.stop)
        with server._GEMINI_KEY_LOCK:
            server._GEMINI_KEY_CURSOR = 0
            server._GEMINI_KEY_QUOTA_COOLDOWNS.clear()

    @staticmethod
    def quota_error(message="Quota exceeded. Please retry in 1s."):
        body = json.dumps({"error": {"message": message}}).encode("utf-8")
        return HTTPError("https://example.test", 429, "quota exceeded", {}, BytesIO(body))

    # ตรวจการสร้างคำขอ Gemini, validation, retry และการอ่านคำตอบ
    def test_requires_gemini_api_key(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GEMINI_API_KEYS": ""}):
            with self.assertRaisesRegex(RuntimeError, "GEMINI_API_KEY is not configured"):
                request_gemini([{"role": "user", "content": "hello"}])

    def test_translates_messages_and_extracts_response(self):
        response = BytesIO(json.dumps({
            "candidates": [{
                "content": {"parts": [{"text": "สวัสดี"}, {"text": "ครับ"}]}
            }]
        }).encode("utf-8"))

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret", "GEMINI_API_KEYS": ""}):
            with patch("server.urlopen", return_value=response) as urlopen:
                result = request_gemini([
                    {"role": "user", "content": "สวัสดี"},
                    {"role": "assistant", "content": "ยินดีต้อนรับ"},
                    {"role": "user", "content": [{"type": "text", "text": "คำถาม"}]},
                ])

        request = urlopen.call_args.args[0]
        self.assertIsInstance(request, Request)
        self.assertIn(f"/{MODEL}:generateContent", request.full_url)
        self.assertNotIn("test-secret", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "test-secret")

        payload = json.loads(request.data)
        self.assertEqual(
            [message["role"] for message in payload["contents"]],
            ["user", "model", "user"],
        )
        self.assertEqual(result, "สวัสดี\nครับ")

    def test_retries_high_demand_503_after_2_5_seconds(self):
        error = HTTPError("https://example.test", 503, "high demand", {}, BytesIO(b"{}"))
        response = BytesIO(json.dumps({
            "candidates": [{"content": {"parts": [{"text": "สำเร็จ"}]}}]
        }).encode("utf-8"))

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret", "GEMINI_API_KEYS": ""}):
            with patch("server.urlopen", side_effect=[error, response]) as urlopen:
                with patch("server.time.sleep") as sleep:
                    result = request_gemini([{"role": "user", "content": "hello"}])

        self.assertEqual(result, "สำเร็จ")
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(2.5)

    def test_stops_after_two_retries_when_high_demand_continues(self):
        errors = [
            HTTPError("https://example.test", 503, "high demand", {}, BytesIO(b"{}"))
            for _ in range(3)
        ]

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret", "GEMINI_API_KEYS": ""}):
            with patch("server.urlopen", side_effect=errors) as urlopen:
                with patch("server.time.sleep") as sleep:
                    with self.assertRaises(HTTPError):
                        request_gemini([{"role": "user", "content": "hello"}])

        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(2.5)

    def test_rejects_invalid_messages_and_model(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret", "GEMINI_API_KEYS": ""}):
            with self.assertRaisesRegex(ValueError, "non-empty list"):
                request_gemini([])
            with self.assertRaisesRegex(ValueError, "Invalid Gemini model"):
                request_gemini([{"role": "user", "content": "hello"}], "../other-model")

    def test_request_assistant_uses_gemini_directly(self):
        messages = [{"role": "user", "content": "hello"}]

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", return_value="Gemini answer") as gemini:
                result = request_assistant(messages, MODEL, "system instructions")

        gemini.assert_called_once_with(messages, MODEL, "system instructions", api_key="test-key")
        self.assertEqual(result, ("Gemini answer", "gemini"))

    # ตรวจการเก็บแคช การกันคำขอซ้ำพร้อมกัน และการหมุน key/model
    def test_chat_cache_persists_and_normalizes_repeated_questions(self):
        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", return_value="Cached answer") as gemini:
                first = request_assistant([{"role": "user", "content": "  HELLO   Park "}])
                second = request_assistant([{"role": "user", "content": "hello park"}])

        self.assertEqual(first, ("Cached answer", "gemini"))
        self.assertEqual(second, ("Cached answer", "cache"))
        gemini.assert_called_once()
        cache = server.CHAT_RESPONSE_CACHE
        with open(cache.path, "r", encoding="utf-8") as cache_file:
            payload = json.load(cache_file)
        self.assertEqual(payload["entries"][0]["question"], "HELLO Park")
        self.assertEqual(payload["entries"][0]["response"], "Cached answer")

    def test_chat_cache_keeps_follow_up_answers_context_specific(self):
        messages_about_khao_yai = [
            {"role": "user", "content": "Tell me about Khao Yai"},
            {"role": "assistant", "content": "Khao Yai is a national park."},
            {"role": "user", "content": "Tell me more"},
        ]
        messages_about_doi_inthanon = [
            {"role": "user", "content": "Tell me about Doi Inthanon"},
            {"role": "assistant", "content": "Doi Inthanon is a national park."},
            {"role": "user", "content": "Tell me more"},
        ]

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", side_effect=["Khao Yai answer", "Doi Inthanon answer"]) as gemini:
                first = request_assistant(messages_about_khao_yai)
                second = request_assistant(messages_about_doi_inthanon)

        self.assertEqual(first[0], "Khao Yai answer")
        self.assertEqual(second[0], "Doi Inthanon answer")
        self.assertEqual(gemini.call_count, 2)

    def test_concurrent_duplicate_questions_share_one_gemini_call(self):
        messages = [{"role": "user", "content": "แนะนำอุทยานใกล้ทะเล"}]
        barrier = threading.Barrier(8)

        def fake_gemini(*args, **kwargs):
            time.sleep(0.1)
            return "One shared answer"

        def ask():
            barrier.wait()
            return request_assistant(messages)

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", side_effect=fake_gemini) as gemini:
                with ThreadPoolExecutor(max_workers=8) as executor:
                    results = list(executor.map(lambda _: ask(), range(8)))

        self.assertEqual(gemini.call_count, 1)
        self.assertEqual({result[0] for result in results}, {"One shared answer"})
        self.assertEqual({result[1] for result in results}, {"gemini"})

    def test_quota_rotates_to_another_configured_key(self):
        messages = [{"role": "user", "content": "Unique key-rotation question"}]
        with patch("server._configured_api_keys", return_value=["key-one", "key-two"]):
            with patch(
                "server.request_gemini",
                side_effect=[self.quota_error(), "Answer from second key"],
            ) as gemini:
                result = request_assistant(messages)

        calls = gemini.call_args_list
        self.assertEqual(result, ("Answer from second key", "gemini"))
        self.assertEqual([call.kwargs["api_key"] for call in calls], ["key-one", "key-two"])
        self.assertEqual([call.args[1] for call in calls], [MODEL, MODEL])

    def test_reads_comma_separated_api_keys(self):
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "fallback-key", "GEMINI_API_KEYS": " first-key, second-key,first-key "},
        ):
            self.assertEqual(server._configured_api_keys(), ["first-key", "second-key", "fallback-key"])

    def test_quota_falls_back_to_next_model(self):
        messages = [{"role": "user", "content": "Unique model-fallback question"}]
        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch(
                "server.request_gemini",
                side_effect=[self.quota_error(), "Answer from fallback model"],
            ) as gemini:
                result = request_assistant(messages)

        self.assertEqual(result, ("Answer from fallback model", "gemini"))
        self.assertEqual([call.args[1] for call in gemini.call_args_list], [MODEL, GEMINI_FALLBACK_MODELS[0]])

    def test_all_quota_limited_models_use_local_recommendation(self):
        messages = [{"role": "user", "content": "แนะนำอุทยานใกล้ทะเล"}]
        errors = [self.quota_error() for _ in range(1 + len(GEMINI_FALLBACK_MODELS))]
        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", side_effect=errors) as gemini:
                response = request_assistant(messages)
                repeated_response = request_assistant(messages)

        self.assertEqual(response[1], "local-fallback")
        self.assertIn("ข้อมูลอุทยานในระบบ", response[0])
        self.assertNotIn("RESOURCE_EXHAUSTED", response[0])
        self.assertEqual(repeated_response, response)
        self.assertEqual(gemini.call_count, len(errors))

    # ตรวจคำตอบสำรองและกฎ system prompt เมื่อ AI ไม่พร้อมใช้งาน
    def test_local_fallback_uses_park_statistics_for_an_expanded_park(self):
        response = answer_chat_locally([
            {"role": "user", "content": "ผาแต้มพรุ่งนี้คนเยอะไหม"}
        ])

        self.assertIn("ผาแต้ม ·", response)
        self.assertIn("คาดผู้เข้าชม", response)
        self.assertIn("ค่าอ้างอิงจากสถิติย้อนหลัง", response)
        self.assertNotIn("ยังไม่มีสถิติพยากรณ์ความหนาแน่น", response)

    def test_local_fallback_handles_route_questions(self):
        response = answer_chat_locally([
            {"role": "user", "content": "เดินทางไปเขาใหญ่ยังไง ถ้าไม่มีรถส่วนตัว"}
        ])

        self.assertIn("เดินทางไปเขาใหญ่", response)
        self.assertIn("จากจังหวัดหรือสถานีไหน", response)

    def test_local_fallback_can_forecast_tarutao_with_all_park_model(self):
        response = answer_chat_locally([
            {"role": "user", "content": "ตะรุเตา วันที่ 2026-11-14 คนเยอะไหม"}
        ])

        self.assertIn("ตะรุเตา · 2026-11-14", response)
        self.assertIn("คาดผู้เข้าชม", response)
        self.assertIn("ข้อมูลผู้เข้าชม: แบบจำลองพยากรณ์", response)
        self.assertNotIn("ยังไม่มีสถิติพยากรณ์ความหนาแน่น", response)

    def test_local_fallback_handles_a_park_name_not_found_in_project_files(self):
        response = answer_chat_locally([
            {"role": "user", "content": 'อุทยานแห่งชาติ "อุทยานนอกฐานข้อมูล" พรุ่งนี้คนเยอะไหม'}
        ])

        self.assertIn("ยังไม่มีสถิติพยากรณ์ความหนาแน่น", response)
        self.assertIn("อุทยานนอกฐานข้อมูล", response)
        self.assertIn("ดอยอินทนนท์", response)

    def test_local_fallback_never_replaces_weather_forecast_with_seasonal_estimate(self):
        response = answer_chat_locally([
            {"role": "user", "content": "หมู่เกาะสิมิลัน 25 พฤศจิกายน 2569 ฝนตกไหม"}
        ])

        self.assertIn("ไม่มีข้อมูลพยากรณ์แนบมา", response)
        self.assertIn("ไม่สามารถยืนยันอากาศ", response)
        self.assertNotIn("°C", response)
        self.assertNotIn("%", response)

    def test_chat_system_instruction_limits_numeric_answers_to_grounding_data(self):
        instruction = chat_system_instruction()

        self.assertIn("ตอบเฉพาะเรื่องอุทยานแห่งชาติ", instruction)
        self.assertIn("2–3 ประโยค ไม่เกิน 4 บรรทัด", instruction)
        self.assertIn("จบประโยคให้สมบูรณ์", instruction)
        self.assertIn("ให้ระบุเฉพาะชื่ออุทยาน", instruction)
        self.assertIn("ห้ามใช้ Markdown", instruction)
        self.assertIn("ห้ามคาดเดาหรือสร้างตัวเลขใหม่เองเด็ดขาด", instruction)
        self.assertIn("อ้างอิงเฉพาะค่าที่แนบใน JSON เท่านั้น", instruction)

    # ตรวจ API chat/AI: guard, directory, grounding และรูปแบบคำตอบ
    def test_ai_endpoint_reports_missing_key_instead_of_success_fallback(self):
        request = Request(
            f"{self.server_url}/api/ai",
            data=json.dumps({
                "model": MODEL,
                "messages": [{"role": "user", "content": "hello"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GEMINI_API_KEYS": ""}):
            with self.assertRaises(HTTPError) as response:
                urlopen(request)

        self.assertEqual(response.exception.code, 503)
        payload = json.loads(response.exception.read().decode("utf-8"))
        self.assertIn("GEMINI_API_KEY is not configured", payload["error"])
        self.assertNotIn("ข้อความที่ส่งเข้ามา", payload.get("text", ""))

    def test_chat_endpoint_uses_gemini(self):
        messages = [{"role": "user", "content": "ช่วยแนะนำอุทยาน"}]
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({"messages": messages}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", return_value="**คำตอบจาก Gemini**") as gemini:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["text"], "คำตอบจาก Gemini")
        self.assertEqual(payload["mode"], "gemini")
        self.assertEqual(gemini.call_args.args[0], messages)
        self.assertIn("ตอบเฉพาะเรื่องอุทยานแห่งชาติ", gemini.call_args.args[2])

    def test_chat_allows_route_questions_without_a_private_car(self):
        messages = [{
            "role": "user",
            "content": "เดินทางไปเขาใหญ่ยังไง ถ้าไม่มีรถส่วนตัว",
        }]
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({"messages": messages}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.forecast_for_park", return_value={"supported": False}):
                with patch("server.request_assistant", return_value=("ขอทราบจุดเริ่มต้นก่อนครับ", "gemini")) as assistant:
                    with urlopen(request) as response:
                        payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "gemini")
        self.assertEqual(payload["text"], "ขอทราบจุดเริ่มต้นก่อนครับ")
        self.assertIn("ตอบคำถามเส้นทางและการเดินทางโดยไม่มีรถส่วนตัวได้", assistant.call_args.args[2])

    def test_chat_directory_returns_park_names_without_asking_gemini(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "มีอุทยานไหนบ้าง"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.request_assistant") as assistant:
            with urlopen(request) as response:
                payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "park-directory")
        self.assertIn("เขาใหญ่", payload["text"])
        self.assertIn("ดอยอินทนนท์", payload["text"])
        self.assertNotIn("โปรดระบุชื่ออุทยาน", payload["text"])
        assistant.assert_not_called()

    def test_chat_season_period_maps_winter_across_year_boundary(self):
        period = server._chat_seasonal_period(
            "ฤดูหนาว",
            reference_date=server.date(2026, 6, 15),
        )

        self.assertEqual(
            period["date_ranges"],
            [(server.date(2026, 10, 16), server.date(2027, 2, 15))],
        )
        self.assertIn("ฤดูหนาว", period["label"])

    def test_chat_season_period_from_inside_season_starts_at_reference_date(self):
        period = server._chat_seasonal_period(
            "ช่วงนี้",
            reference_date=server.date(2026, 12, 10),
        )

        self.assertEqual(
            period["date_ranges"],
            [(server.date(2026, 12, 10), server.date(2027, 2, 15))],
        )

    def test_chat_explicit_month_accepts_buddhist_year(self):
        period = server._chat_seasonal_period(
            "อุทยานน่าไปช่วง พ.ย. 2569",
            reference_date=server.date(2027, 3, 1),
        )

        self.assertEqual(
            period["date_ranges"],
            [(server.date(2026, 11, 1), server.date(2026, 11, 30))],
        )

    def test_chat_seasonal_recommendation_precedes_park_directory(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{
                    "role": "user",
                    "content": "ฤดูหนาวมีอุทยานไหนบ้างที่น่าไป",
                }],
                "selected_date": "2026-06-15",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        rankings = [{
            "park": "เขาใหญ่",
            "province": "นครราชสีมา",
        }]

        with patch("server.rank_parks_for_date_ranges", return_value=rankings) as rank_parks:
            with patch("server.request_assistant") as assistant:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "seasonal-recommendation")
        self.assertIn(
            "\nคัดมาเป็นตัวเลือกสำหรับช่วงนี้:\n\n1. เขาใหญ่ (นครราชสีมา)",
            payload["text"],
        )
        self.assertIn(f"จุดเด่น: {server.PARKS['เขาใหญ่']['scenery']}", payload["text"])
        self.assertNotIn("เฉลี่ย", payload["text"])
        self.assertNotIn("คน/วัน", payload["text"])
        self.assertNotIn("ความหนาแน่น", payload["text"])
        self.assertNotIn("แหล่งข้อมูล:", payload["text"])
        self.assertNotIn("หมายเหตุ:", payload["text"])
        rank_parks.assert_called_once_with(
            [(server.date(2026, 10, 16), server.date(2027, 2, 15))],
            limit=len(server.PARKS),
        )
        assistant.assert_not_called()

    def test_chat_varies_recommendations_after_previous_reply_for_same_season(self):
        messages = [{
            "role": "assistant",
            "content": "ฤดูหนาว\n1. เขาใหญ่ (นครราชสีมา)",
        }]
        rankings = [
            {"park": name, "province": server.PARKS[name]["province"]}
            for name in ("เขาใหญ่", "เอราวัณ", "ดอยอินทนนท์", "ดอยสุเทพ-ปุย")
        ]

        with patch("server.rank_parks_for_date_ranges", return_value=rankings) as rank_parks:
            reply = server._seasonal_park_reply(
                "ฤดูหนาวมีอุทยานไหนน่าไป",
                reference_date=server.date(2026, 6, 15),
                messages=messages,
            )

        self.assertIn("ไอเดียสำหรับทริปช่วงนี้:", reply)
        self.assertNotIn("เขาใหญ่", reply)
        self.assertIn("1. เอราวัณ", reply)
        self.assertIn("2. ดอยอินทนนท์", reply)
        self.assertIn("3. ดอยสุเทพ-ปุย", reply)
        self.assertNotIn("คนน้อย", reply)
        rank_parks.assert_called_once_with(
            [(server.date(2026, 10, 16), server.date(2027, 2, 15))],
            limit=len(server.PARKS),
        )

    def test_chat_adds_forecast_and_lags_to_grounding_json(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "ช่วยวางแผนเดินทาง"}],
                "selected_park": "เขาใหญ่",
                "selected_date": "2026-11-14",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "crowd": {
                "estimated_visitors_per_day": 1234,
                "carrying_capacity": 3000,
                "capacity_is_official": True,
                "capacity_ratio_percent": 41,
                "capacity_comparison_label": "ขีดความสามารถ",
                "level": "ปานกลาง",
                "estimate_source": "แบบจำลองพยากรณ์",
            },
            "hidden_radar": {"triggered": True},
            "historical_lags": {
                "lag_1": {"period": "2026-10", "monthly_visitors": 23000},
                "lag_12": {"period": "2025-11", "monthly_visitors": 31000},
            },
            "alternatives": [{
                "name": "ทับลาน",
                "province": "ปราจีนบุรี",
                "estimated_visitors_per_day": 400,
                "capacity_ratio_percent": 40,
                "distance_km": 75,
            }],
        }

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.forecast_for_park", return_value=forecast) as forecast_source:
                with patch("server.request_assistant", return_value=("คำตอบ", "gemini")) as assistant:
                    with urlopen(request) as response:
                        payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["text"], "คำตอบ")
        forecast_source.assert_called_once_with("เขาใหญ่", "2026-11-14")
        instruction = assistant.call_args.args[2]
        self.assertIn('"predicted_visitors_per_day": 1234', instruction)
        self.assertIn('"monthly_visitors": 23000', instruction)
        self.assertIn('"monthly_visitors": 31000', instruction)
        self.assertIn('"crowd_level": "ปานกลาง"', instruction)
        self.assertIn('"crowd_alert": true', instruction)
        self.assertIn('"park": "ทับลาน"', instruction)

    def test_incomplete_crowd_answer_uses_complete_grounded_template(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{
                    "role": "user",
                    "content": "เขาใหญ่ 2026-11-27 คนเยอะไหม",
                }],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "crowd": {
                "estimated_visitors_per_day": 4736,
                "carrying_capacity": 3000,
                "capacity_is_official": True,
                "capacity_ratio_percent": 158,
                "capacity_comparison_label": "ขีดความสามารถ",
                "level": "สูงมาก",
                "estimate_source": "แบบจำลองพยากรณ์",
            },
            "hidden_radar": {"triggered": True},
            "historical_lags": {
                "lag_1": {"period": "2026-10", "monthly_visitors": 23000},
                "lag_12": {"period": "2025-11", "monthly_visitors": 31000},
            },
            "alternatives": [{
                "name": "ทับลาน",
                "province": "ปราจีนบุรี",
                "estimated_visitors_per_day": 400,
                "capacity_ratio_percent": 40,
                "distance_km": 75,
            }],
        }

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.forecast_for_park", return_value=forecast):
                with patch(
                    "server.request_assistant",
                    return_value=("คาด 4,736 คน/วัน อาจมีคนเยอะมากจากแบบ", "gemini"),
                ):
                    with urlopen(request) as response:
                        payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(
            payload["text"],
            "เขาใหญ่ · 2026-11-27\n"
            "คาดผู้เข้าชมประมาณ 4,736 คน/วันครับ\n"
            "ทางเลือกคนน้อยกว่า: ทับลาน",
        )
        self.assertNotIn("จากแบบ", payload["text"])

    def test_simple_crowd_answer_replaces_verbose_gemini_response(self):
        grounding = {
            "supported": True,
            "park": "เขาใหญ่",
            "date": "2026-11-28",
            "predicted_visitors_per_day": 13813,
            "crowd_level": "สูงมาก",
            "crowd_alert": True,
            "unseen_alternatives": [{"park": "ทับลาน"}, {"park": "ปางสีดา"}],
        }
        messages = [{"role": "user", "content": "เขาใหญ่พรุ่งนี้คนเยอะไหม"}]
        text = "13,813 คน/วัน ระดับสูงมาก Lag-12 ทับลาน 727 คน/วัน (48%)"

        self.assertEqual(
            server._ensure_grounded_crowd_answer(text, grounding, messages),
            "เขาใหญ่ · 2026-11-28\n"
            "คาดผู้เข้าชมประมาณ 13,813 คน/วันครับ\n"
            "ทางเลือกคนน้อยกว่า: ทับลาน、ปางสีดา",
        )
        messages = [{"role": "user", "content": "เขาใหญ่พรุ่งนี้ประมาณกี่คน"}]
        self.assertIn(
            "คาดผู้เข้าชมประมาณ 13,813 คน/วันครับ",
            server._ensure_grounded_crowd_answer(text, grounding, messages),
        )

        grounding["unseen_alternatives"] = []
        self.assertEqual(
            server._ensure_grounded_crowd_answer(text, grounding, messages),
            "เขาใหญ่ · 2026-11-28\nคาดผู้เข้าชมประมาณ 13,813 คน/วันครับ",
        )

    def test_crowd_question_with_explicit_details_keeps_gemini_response(self):
        grounding = {
            "supported": True,
            "crowd_level": "สูงมาก",
            "crowd_alert": False,
            "unseen_alternatives": [],
        }
        messages = [{"role": "user", "content": "คนเยอะไหม และสถิติย้อนหลังเป็นอย่างไร"}]
        text = "ความหนาแน่นสูงมาก สถิติย้อนหลัง 23,000 คน/เดือน"

        self.assertEqual(
            server._ensure_grounded_crowd_answer(text, grounding, messages), text
        )

    # ตรวจคำถามอากาศ การถามข้อมูลเพิ่ม และการปฏิเสธเมื่อไม่มีพยากรณ์จริง
    def test_chat_weather_uses_tmd_data_and_gives_it_to_gemini(self):
        messages = [{
            "role": "user",
            "content": "อากาศหมู่เกาะสิมิลันวันที่ 30 พฤศจิกายน พ.ศ. 2569 เป็นอย่างไร",
        }]
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({"messages": messages}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        weather = {
            "forecast_date": "2026-11-30",
            "condition": "มีเมฆบางส่วน",
            "temperature_min_c": 24.0,
            "temperature_max_c": 30.0,
            "rain_probability_percent": 20.0,
            "wind_speed_kmh": 8.0,
            "forecast_area": "จังหวัดพังงา",
            "coverage": "ระดับจังหวัด",
            "source": "กรมอุตุนิยมวิทยา · พยากรณ์อากาศ 7 วันรายจังหวัด",
            "updated_at": "2026-11-23 18:00:00",
        }

        with patch("server.fetch_tmd_forecast", return_value=weather) as fetch:
            with patch("server.request_assistant", return_value=("สรุปจากพยากรณ์จริง", "gemini")) as assistant:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["text"], "สรุปจากพยากรณ์จริง")
        self.assertEqual(payload["mode"], "gemini")
        self.assertEqual(fetch.call_args.args[0]["province"], "พังงา")
        self.assertEqual(fetch.call_args.args[1], "2026-11-30")
        system_instruction = assistant.call_args.args[2]
        self.assertIn("มีเมฆบางส่วน", system_instruction)
        self.assertIn("กรมอุตุนิยมวิทยา", system_instruction)
        self.assertIn("2026-11-23 18:00:00", system_instruction)
        self.assertIn("จังหวัดพังงา", system_instruction)

    def test_chat_weather_without_tmd_forecast_does_not_call_gemini_or_use_estimates(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{
                    "role": "user",
                    "content": "อากาศหมู่เกาะสิมิลันวันที่ 30 พฤศจิกายน พ.ศ. 2569 เป็นอย่างไร",
                }],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch(
            "server.fetch_tmd_forecast",
            side_effect=RuntimeError("กรมอุตุนิยมวิทยายังไม่มีข้อมูลพยากรณ์สำหรับวันที่เลือก"),
        ):
            with patch("server.request_assistant") as assistant:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "weather-unavailable")
        self.assertIn("ยังไม่มีข้อมูลพยากรณ์", payload["text"])
        self.assertIn("ไม่ใช้ข้อมูลย้อนหลังหรือประมาณตามฤดูกาลแทน", payload["text"])
        assistant.assert_not_called()

    def test_chat_weather_follow_up_date_uses_prior_park_and_weather_question(self):
        messages = [
            {"role": "user", "content": "อยากทราบอากาศของหมู่เกาะสิมิลัน"},
            {"role": "assistant", "content": "ต้องการเช็กวันไหนคะ?"},
            {"role": "user", "content": "30 พฤศจิกายน พ.ศ. 2569"},
        ]
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({"messages": messages}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        weather = {
            "forecast_date": "2026-11-30",
            "condition": "มีเมฆบางส่วน",
            "temperature_min_c": 24.0,
            "temperature_max_c": 30.0,
            "rain_probability_percent": 20.0,
            "wind_speed_kmh": 8.0,
            "forecast_area": "จังหวัดพังงา",
            "coverage": "ระดับจังหวัด",
            "source": "กรมอุตุนิยมวิทยา",
            "updated_at": "2026-11-23 18:00:00",
        }

        with patch("server.fetch_tmd_forecast", return_value=weather) as fetch:
            with patch("server.request_assistant", return_value=("สรุปพยากรณ์", "gemini")):
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(fetch.call_args.args[1], "2026-11-30")
        self.assertEqual(payload["text"], "สรุปพยากรณ์")

    def test_chat_weather_asks_for_missing_date_instead_of_assuming_one(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "อากาศหมู่เกาะสิมิลันเป็นอย่างไร"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.fetch_tmd_forecast") as fetch:
            with patch("server.request_assistant") as assistant:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "weather-clarification")
        self.assertIn("วันที่เท่าไร", payload["text"])
        fetch.assert_not_called()
        assistant.assert_not_called()

    def test_chat_endpoint_uses_local_fallback_without_api_key(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "ช่วยแนะนำอุทยาน"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server._configured_api_keys", return_value=[]):
            with patch("server.request_assistant") as assistant:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "local-fallback")
        self.assertIn("อุทยานที่ NeeQueue มีข้อมูล", payload["text"])
        assistant.assert_not_called()

    def test_grounded_chat_fallback_formats_actual_values_without_api_key(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "อยากรู้ความหนาแน่น"}],
                "selected_park": "เขาใหญ่",
                "selected_date": "2026-11-14",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "crowd": {
                "estimated_visitors_per_day": 1234,
                "carrying_capacity": 3000,
                "capacity_is_official": True,
                "capacity_ratio_percent": 41,
                "capacity_comparison_label": "ขีดความสามารถ",
                "level": "สูงมาก",
                "estimate_source": "แบบจำลองพยากรณ์",
            },
            "hidden_radar": {"triggered": True},
            "historical_lags": {
                "lag_1": {"period": "2026-10", "monthly_visitors": 23000},
                "lag_12": {"period": "2025-11", "monthly_visitors": 31000},
            },
            "alternatives": [{
                "name": "ทับลาน",
                "province": "ปราจีนบุรี",
                "estimated_visitors_per_day": 400,
                "capacity_ratio_percent": 40,
                "distance_km": 75,
            }],
        }

        with patch("server._configured_api_keys", return_value=[]):
            with patch("server.forecast_for_park", return_value=forecast):
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "local-fallback")
        self.assertEqual(
            payload["text"],
            "เขาใหญ่ · 2026-11-14\n"
            "คาดผู้เข้าชมประมาณ 1,234 คน/วันครับ\n"
            "ทางเลือกคนน้อยกว่า: ทับลาน",
        )

    def test_grounded_chat_falls_back_when_llm_connection_fails(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "อยากรู้ความหนาแน่น"}],
                "selected_park": "เขาใหญ่",
                "selected_date": "2026-11-14",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "crowd": {
                "estimated_visitors_per_day": 1234,
                "carrying_capacity": 3000,
                "capacity_is_official": True,
                "capacity_ratio_percent": 41,
                "capacity_comparison_label": "ขีดความสามารถ",
                "estimate_source": "แบบจำลองพยากรณ์",
            },
            "historical_lags": {"lag_1": None, "lag_12": None},
            "alternatives": [],
        }

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.forecast_for_park", return_value=forecast):
                with patch("server.request_assistant", side_effect=URLError("offline")):
                    with urlopen(request) as response:
                        payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "local-fallback")
        self.assertIn("1,234 คน/วัน", payload["text"])

    def test_chat_endpoint_hides_raw_quota_error_and_uses_local_fallback(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{"role": "user", "content": "ผาแต้มพรุ่งนี้คนเยอะไหม"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        errors = [self.quota_error("RESOURCE_EXHAUSTED") for _ in range(1 + len(GEMINI_FALLBACK_MODELS))]

        with patch("server._configured_api_keys", return_value=["test-key"]):
            with patch("server.request_gemini", side_effect=errors):
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "local-fallback")
        self.assertNotIn("RESOURCE_EXHAUSTED", payload["text"])
        self.assertIn("ผาแต้ม ·", payload["text"])
        self.assertIn("คาดผู้เข้าชม", payload["text"])
        self.assertNotIn("ค่าอ้างอิงจากสถิติย้อนหลัง", payload["text"])


# เปิดตัวรันทดสอบ unittest เมื่อเรียกไฟล์นี้โดยตรง
if __name__ == "__main__":
    unittest.main()
