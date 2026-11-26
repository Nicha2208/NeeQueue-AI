"""ชุดทดสอบ API อากาศ TMD, ขอบเขตแชต และข้อมูลแดชบอร์ด"""

import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

import server
from forecast import PARKS
from server import NeeQueueHandler, fetch_tmd_forecast


TMD_7DAY_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<WeatherForecast7Days>
  <header><LastBuildDate>2026-11-18 22:00:00</LastBuildDate></header>
  <Provinces><Province>
    <ProvinceNameThai>นครราชสีมา</ProvinceNameThai>
    <SevenDaysForecast>
      <ForecastDate>20/11/2026</ForecastDate>
      <MaximumTemperature Unit="celsius">31.0</MaximumTemperature>
      <MinimumTemperature Unit="celsius">22.0</MinimumTemperature>
      <WindSpeed Unit="knot">5</WindSpeed>
      <PercentRainCover Unit="%">30</PercentRainCover>
      <DescriptionThai>มีเมฆบางส่วน</DescriptionThai>
      <ForecastDate>21/11/2026</ForecastDate>
      <MaximumTemperature Unit="celsius">29.0</MaximumTemperature>
      <MinimumTemperature Unit="celsius">21.0</MinimumTemperature>
      <WindSpeed Unit="knot">8</WindSpeed>
      <PercentRainCover Unit="%">70</PercentRainCover>
      <DescriptionThai>ฝนตกหนัก</DescriptionThai>
    </SevenDaysForecast>
  </Province></Provinces>
</WeatherForecast7Days>""".encode("utf-8")


class TmdForecastTests(unittest.TestCase):
    """ทดสอบการอ่านพยากรณ์ TMD และการเชื่อมต่อผลอากาศเข้ากับ API"""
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

    # ตรวจข้อมูลสรุปและวันที่ที่ API แดชบอร์ดรับจากหน้าเว็บ
    def test_dashboard_tourism_rollup_uses_available_actual_records(self):
        tourism = server._dashboard_tourism_series()

        self.assertEqual(tourism["fiscal_years"], [2564, 2565, 2566, 2567, 2568, 2569])
        self.assertEqual(tourism["parks_with_visitor_records"], 158)
        self.assertEqual(tourism["total_visitors"], 92845776)
        self.assertEqual(tourism["average_per_year"], 15474296)

    def test_dashboard_api_accepts_a_selected_ranking_date(self):
        request = Request(f"{self.server_url}/api/dashboard?date=2026-11-25")
        payload = {
            "registered_park_count": 133,
            "rankings": {"forecast_date": "2026-11-25"},
        }

        with patch("server.dashboard_data", return_value=payload) as build_dashboard:
            with urlopen(request) as response:
                body = json.loads(response.read().decode("utf-8"))

        self.assertEqual(body["rankings"]["forecast_date"], "2026-11-25")
        build_dashboard.assert_called_once_with("2026-11-25")

    # ตรวจ guard คำถามนอกขอบเขตและการตอบต่อเนื่องในแชต
    def test_general_question_about_chat_scope_does_not_trigger_weather_clarification(self):
        messages = [
            {"role": "user", "content": "อยากทราบอากาศของอุทยาน"},
            {
                "role": "assistant",
                "content": "ต้องการทราบพยากรณ์อากาศของอุทยานแห่งชาติใดคะ? กรุณาระบุชื่ออุทยานค่ะ",
            },
            {"role": "user", "content": "ให้เป็นคำถามทั่วไปเลย ไม่ต้องเจาะจงแค่อากาศ"},
        ]

        self.assertIsNone(server._chat_weather_request(messages))

    def test_chat_scope_request_is_rejected_with_suggested_questions(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [
                    {"role": "user", "content": "อยากทราบอากาศของอุทยาน"},
                    {
                        "role": "assistant",
                        "content": "ต้องการทราบพยากรณ์อากาศของอุทยานแห่งชาติใดคะ? กรุณาระบุชื่ออุทยานค่ะ",
                    },
                    {"role": "user", "content": "ให้เป็นคำถามทั่วไปเลย ไม่ต้องเจาะจงแค่อากาศ"},
                ],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.request_assistant") as assistant:
            with urlopen(request) as response:
                payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "out-of-domain")
        self.assertEqual(
            payload["text"],
            "ขออภัยครับ ระบบ NeeQueue ตอบได้เฉพาะข้อมูลอุทยานแห่งชาติ เส้นทางและการเดินทาง "
            "การพยากรณ์ความหนาแน่น สภาพอากาศ และคำแนะนำวางแผนท่องเที่ยวเท่านั้นครับ",
        )
        self.assertTrue(payload["suggestions"])
        assistant.assert_not_called()

    def test_chat_rejects_programming_even_when_a_park_is_mentioned(self):
        request = Request(
            f"{self.server_url}/api/chat",
            data=json.dumps({
                "messages": [{
                    "role": "user",
                    "content": "ช่วยเขียนโค้ดพยากรณ์เขาใหญ่",
                }],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.request_assistant") as assistant:
            with urlopen(request) as response:
                payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["mode"], "out-of-domain")
        self.assertTrue(payload["suggestions"])
        assistant.assert_not_called()

    # ตรวจการอ่านรูปแบบ API สาธารณะและ NWP รวมถึงการเลือกวัน/พิกัด
    def test_public_tmd_forecast_selects_data_for_the_requested_date(self):
        with patch.dict(os.environ, {"TMD_NWP_ACCESS_TOKEN": ""}):
            with patch("server.urlopen", return_value=BytesIO(TMD_7DAY_RESPONSE)) as mocked_urlopen:
                weather = fetch_tmd_forecast(PARKS["เขาใหญ่"], "2026-11-20")

        self.assertEqual(mocked_urlopen.call_args.args[0].full_url, "https://data.tmd.go.th/api/WeatherForecast7Days/v2/?uid=api&ukey=api12345")
        self.assertEqual(weather["forecast_date"], "2026-11-20")
        self.assertEqual(weather["temperature_min_c"], 22.0)
        self.assertEqual(weather["temperature_max_c"], 31.0)
        self.assertEqual(weather["rain_probability_percent"], 30.0)
        self.assertEqual(weather["wind_speed_kmh"], 9.3)
        self.assertEqual(weather["condition"], "มีเมฆบางส่วน")
        self.assertEqual(weather["updated_at"], "2026-11-18 22:00:00")

    def test_nwp_forecast_uses_token_coordinates_and_selected_date(self):
        response = BytesIO(json.dumps({
            "weather_forecast": {
                "locations": [{
                    "forecasts": [{
                        "time": "2026-12-10T00:00:00+07:00",
                        "data": {
                            "tc_min": 20.0,
                            "tc_max": 30.5,
                            "rh": 75,
                            "rain": 2.4,
                            "ws10m": 3.0,
                            "wd10m": 100,
                            "cond": 5,
                        },
                    }]
                }]
            }
        }).encode("utf-8"))

        with patch.dict(os.environ, {"TMD_NWP_ACCESS_TOKEN": "test-token"}):
            with patch("server.urlopen", return_value=response) as mocked_urlopen:
                weather = fetch_tmd_forecast(PARKS["เขาใหญ่"], "2026-12-10")

        request = mocked_urlopen.call_args.args[0]
        query = parse_qs(urlparse(request.full_url).query)
        self.assertEqual(query["date"], ["2026-12-10"])
        self.assertEqual(query["lat"], [str(PARKS["เขาใหญ่"]["lat"])])
        self.assertEqual(query["lon"], [str(PARKS["เขาใหญ่"]["lon"])])
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(weather["rainfall_mm"], 2.4)
        self.assertEqual(weather["wind_speed_kmh"], 10.8)
        self.assertEqual(weather["condition"], "ฝนตกเล็กน้อย")

    def test_public_forecast_does_not_substitute_historical_data_outside_its_range(self):
        with patch.dict(os.environ, {"TMD_NWP_ACCESS_TOKEN": ""}):
            with patch("server.urlopen", return_value=BytesIO(TMD_7DAY_RESPONSE)):
                with self.assertRaisesRegex(RuntimeError, "พยากรณ์ล่วงหน้า 7 วัน"):
                    fetch_tmd_forecast(PARKS["เขาใหญ่"], "2026-11-22")

    # ตรวจการประกอบผลจาก TMD เข้ากับ endpoint และกรณีข้อมูลไม่ครบ
    def test_forecast_endpoint_uses_weather_for_selected_date(self):
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "date": "2026-11-20",
        }
        travel_weather = {"forecast_date": "2026-11-20", "condition": "ฝนตกเล็กน้อย"}
        request = Request(
            f"{self.server_url}/api/forecast",
            data=json.dumps({"park": "เขาใหญ่", "date": "2026-11-20"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.forecast_for_park", return_value=forecast):
            with patch("server.fetch_tmd_forecast", return_value=travel_weather) as fetch:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        fetch.assert_called_once_with(PARKS["เขาใหญ่"], "2026-11-20")
        self.assertEqual(payload["travel_weather"], travel_weather)
        self.assertIsNone(payload["travel_weather_error"])

    def test_forecast_endpoint_returns_weather_for_registered_park_without_crowd_data(self):
        request = Request(
            f"{self.server_url}/api/forecast",
            data=json.dumps({
                "park": "คลองลาน",
                "date": "2026-11-20",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        travel_weather = {
            "forecast_date": "2026-11-20",
            "condition": "มีเมฆบางส่วน",
            "forecast_area": "จังหวัดกำแพงเพชร",
            "coverage": "ระดับจังหวัด",
            "source": "กรมอุตุนิยมวิทยา",
        }

        with patch("server.forecast_for_park", return_value={"supported": False}):
            with patch("server.fetch_tmd_forecast", return_value=travel_weather) as fetch:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertFalse(payload["supported"])
        self.assertEqual(payload["requested_park"], "คลองลาน")
        self.assertEqual(payload["travel_weather"], travel_weather)
        self.assertEqual(fetch.call_args.args[0]["province"], "กำแพงเพชร")
        self.assertEqual(fetch.call_args.args[1], "2026-11-20")

    def test_tarutao_forecast_endpoint_uses_imported_attendance_statistics(self):
        request = Request(
            f"{self.server_url}/api/forecast",
            data=json.dumps({
                "park": "ตะรุเตา",
                "date": "2026-11-14",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        travel_weather = {"forecast_date": "2026-11-14", "condition": "แจ่มใส"}

        with patch("forecast._load_model_bundle", return_value=None):
            with patch("server.fetch_tmd_forecast", return_value=travel_weather) as fetch:
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertTrue(payload["supported"])
        self.assertGreater(payload["crowd"]["estimated_visitors_per_day"], 0)
        self.assertEqual(
            payload["crowd"]["estimate_source"],
            "สถิติผู้เข้าชมรายเดือนล่าสุดไม่เกิน 3 ปีงบประมาณ",
        )
        self.assertFalse(payload["crowd"]["capacity_is_official"])
        fetch.assert_called_once_with(PARKS["ตะรุเตา"], "2026-11-14")

    def test_forecast_keeps_crowd_result_but_reports_missing_tmd_forecast(self):
        forecast = {
            "supported": True,
            "park": {"name": "เขาใหญ่"},
            "date": "2026-11-20",
            "crowd": {"estimated_visitors_per_day": 1200},
        }
        request = Request(
            f"{self.server_url}/api/forecast",
            data=json.dumps({"park": "เขาใหญ่", "date": "2026-11-20"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.forecast_for_park", return_value=forecast):
            with patch("server.fetch_tmd_forecast", side_effect=RuntimeError("ไม่มีพยากรณ์")):
                with urlopen(request) as response:
                    payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["crowd"]["estimated_visitors_per_day"], 1200)
        self.assertIsNone(payload["travel_weather"])
        self.assertEqual(payload["travel_weather_error"], "ไม่มีพยากรณ์")


# เปิดตัวรันทดสอบ unittest เมื่อเรียกไฟล์นี้โดยตรง
if __name__ == "__main__":
    unittest.main()
