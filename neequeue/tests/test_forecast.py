"""ชุดทดสอบผลพยากรณ์ fallback, Lag, เกณฑ์แจ้งเตือน และอุทยานทางเลือก"""

import unittest
from datetime import date
from unittest.mock import patch

from forecast import (
    PARKS,
    forecast_for_park,
    rank_parks_for_date_ranges,
    rank_parks_for_months,
)


class FakeEstimator:
    """ตัวแทนโมเดลที่คืนค่าคงที่ เพื่อทดสอบเส้นทางประเมินผลอย่างทำซ้ำได้"""

    def predict(self, features):
        """คืนค่าคงที่แทนโมเดลจริงเพื่อให้ทดสอบการแปลงผลได้แน่นอน"""
        return [60000]


class ForecastPrototypeTests(unittest.TestCase):
    """ทดสอบระดับความหนาแน่น กรณีข้อมูลไม่รองรับ และการเลือกโมเดลพยากรณ์"""

    def setUp(self):
        """แยกแต่ละกรณีออกจากไฟล์โมเดลจริงที่ติดตั้งอยู่ในเครื่อง"""
        # ปิดการโหลดโมเดลจริงเป็นค่าเริ่มต้น แล้วให้แต่ละกรณีระบุโมเดลที่ต้องใช้เอง
        patcher = patch("forecast._load_model_bundle", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    # กลุ่มนี้ตรวจผลพยากรณ์ ระดับความหนาแน่น และเงื่อนไข Hidden Radar
    def test_peak_weekend_triggers_radar_with_eligible_candidates(self):
        result = forecast_for_park("เขาใหญ่", "2026-11-14")

        self.assertEqual(result["day_type"], "เสาร์-อาทิตย์")
        self.assertGreater(result["crowd"]["capacity_ratio_percent"], 80)
        self.assertTrue(result["hidden_radar"]["triggered"])
        for candidate in result["hidden_radar"]["candidates"]:
            self.assertLessEqual(candidate["distance_km"], 350)
            self.assertGreaterEqual(candidate["vibe_similarity_percent"], 70)
            self.assertLess(candidate["capacity_ratio_percent"], 70)
            self.assertNotIn("weather", candidate)

    def test_low_season_does_not_trigger_radar(self):
        result = forecast_for_park("เขาใหญ่", "2026-06-13")

        self.assertLessEqual(result["crowd"]["capacity_ratio_percent"], 80)
        self.assertFalse(result["hidden_radar"]["triggered"])
        self.assertEqual(result["hidden_radar"]["candidates"], [])
        self.assertTrue(all(
            candidate["capacity_ratio_percent"] < 70
            for candidate in result["alternatives"]
        ))

    def test_forecast_includes_actual_lag_months(self):
        history = {
            "เขาใหญ่": [
                (2570, 10, 3100),
                (2569, 11, 22000),
            ],
        }
        with patch.dict("forecast.VISITOR_HISTORY", history):
            result = forecast_for_park("เขาใหญ่", "2026-11-14")

        self.assertEqual(
            result["historical_lags"],
            {
                "lag_1": {"period": "2026-10", "monthly_visitors": 3100},
                "lag_12": {"period": "2025-11", "monthly_visitors": 22000},
            },
        )

    def test_alternatives_use_the_requested_travel_date_day_type(self):
        with patch("forecast._estimate", return_value=(100, 0.05, "ต่ำ", None)) as estimate:
            result = forecast_for_park("เขาใหญ่", "2026-11-16")

        self.assertTrue(result["alternatives"])
        self.assertTrue(all(call.args[2] == 0 for call in estimate.call_args_list))

    def test_exactly_eighty_percent_does_not_trigger_strict_threshold(self):
        with patch.dict(PARKS["เขาใหญ่"], {"capacity": 2100}):
            result = forecast_for_park("เขาใหญ่", "2026-11-16")

        self.assertEqual(result["crowd"]["capacity_ratio_percent"], 80)
        self.assertFalse(result["hidden_radar"]["triggered"])

    def test_unprofiled_park_is_reported_as_unsupported(self):
        self.assertEqual(forecast_for_park("อุทยานที่ไม่มีในชุดข้อมูล", "2026-11-14"), {"supported": False})

    def test_monthly_rank_uses_capacity_ratio_to_find_less_crowded_parks(self):
        parks = {
            "Large capacity": {
                "province": "จังหวัด A",
                "capacity": 1000,
                "official_capacity": True,
            },
            "Small capacity": {
                "province": "จังหวัด B",
                "capacity": 200,
                "official_capacity": False,
            },
        }

        def estimate(_, __, ___, park_name):
            visitors = 100 if park_name == "Large capacity" else 50
            return visitors, 0.0, "ต่ำ", None

        with patch("forecast.PARKS", parks):
            with patch("forecast.STATIC_PARK_NAMES", frozenset(parks)):
                with patch("forecast._estimate", side_effect=estimate):
                    rankings = rank_parks_for_months([(2026, 11)], limit=2)

        self.assertEqual(
            [park["park"] for park in rankings],
            ["Large capacity", "Small capacity"],
        )
        self.assertEqual(
            [park["capacity_ratio_percent"] for park in rankings],
            [10, 25],
        )

    def test_date_range_rank_weights_only_days_inside_the_period(self):
        parks = {
            "Test park": {
                "province": "จังหวัด A",
                "capacity": 1000,
                "official_capacity": True,
            },
        }

        def estimate(_, __, day_index, ___):
            visitors = {0: 10, 1: 100, 2: 200}[day_index]
            return visitors, 0.0, "ต่ำ", None

        with patch("forecast.PARKS", parks):
            with patch("forecast.STATIC_PARK_NAMES", frozenset(parks)):
                with patch("forecast._estimate", side_effect=estimate):
                    rankings = rank_parks_for_date_ranges(
                        [(date(2026, 11, 14), date(2026, 11, 16))],
                    )

        self.assertEqual(rankings[0]["estimated_visitors_per_day"], 70)
        self.assertEqual(rankings[0]["capacity_ratio_percent"], 7)

    # กลุ่มนี้ตรวจการรองรับชื่อ alias และสถิติของอุทยานจากข้อมูลจริง
    def test_phu_langka_is_supported_with_estimated_capacity(self):
        result = forecast_for_park("อุทยานแห่งชาติภูลังกา", "2026-10-28")

        self.assertTrue(result["supported"])
        self.assertEqual(result["park"]["name"], "อุทยานแห่งชาติภูลังกา")
        self.assertEqual(result["park"]["province"], "บึงกาฬ")
        self.assertEqual(PARKS["อุทยานแห่งชาติภูลังกา"]["lat"], 17.9544)
        self.assertEqual(PARKS["อุทยานแห่งชาติภูลังกา"]["lon"], 104.1268)
        self.assertFalse(result["crowd"]["capacity_is_official"])

    def test_phu_langka_aliases_resolve_to_canonical_name(self):
        for alias in ("ภูลังกา", "ภูลดอาว"):
            with self.subTest(alias=alias):
                result = forecast_for_park(alias, "2026-10-28")
                self.assertEqual(result["park"]["name"], "อุทยานแห่งชาติภูลังกา")

    def test_tarutao_uses_imported_monthly_visitor_statistics(self):
        result = forecast_for_park("อุทยานแห่งชาติตะรุเตา", "2026-11-14")

        self.assertTrue(result["supported"])
        self.assertEqual(result["park"]["name"], "ตะรุเตา")
        self.assertGreater(result["crowd"]["estimated_visitors_per_day"], 0)
        self.assertEqual(
            result["crowd"]["estimate_source"],
            "สถิติผู้เข้าชมรายเดือนล่าสุดไม่เกิน 3 ปีงบประมาณ",
        )
        self.assertEqual(
            result["crowd"]["capacity_comparison_label"],
            "ค่าอ้างอิงจากสถิติย้อนหลัง",
        )
        self.assertFalse(result["crowd"]["capacity_is_official"])
        self.assertEqual(result["model_info"]["stage"], "historical")

    def test_kitchakut_workbook_spelling_resolves_to_registry_name(self):
        result = forecast_for_park("เขาคิชฌกูฏ", "2026-11-14")

        self.assertTrue(result["supported"])
        self.assertEqual(result["park"]["name"], "เขาคิชฌกูฏ")
        self.assertGreater(result["crowd"]["estimated_visitors_per_day"], 0)

    # กลุ่มนี้ตรวจอินพุตผิดรูปแบบและการใช้โมเดลที่ฝึกแล้ว
    def test_invalid_park_and_date_are_rejected(self):
        with self.assertRaises(ValueError):
            forecast_for_park("", "2026-11-14")
        with self.assertRaises(ValueError):
            forecast_for_park("เขาใหญ่", "not-a-date")

    def test_trained_model_uses_prior_year_attendance_and_historical_weather(self):
        bundle = {
            "format_version": 1,
            "estimator": FakeEstimator(),
            "selected_model": "Random Forest",
            "feature_columns": [
                "park",
                "province",
                "lag_12",
                "temperature_c",
                "precipitation_mm",
                "rainy_days",
                "month_sin",
                "month_cos",
            ],
            "history": {("เขาใหญ่", 2025 * 12 + 11): 50000},
            "climatology": {
                ("เขาใหญ่", 11): {
                    "temperature_c": 25.2,
                    "precipitation_mm": 31.5,
                    "rainy_days": 4.0,
                }
            },
            "training_period": {"first_fiscal_year": 2565, "last_fiscal_year": 2569},
            "metrics": {},
        }

        with patch("forecast._load_model_bundle", return_value=bundle):
            result = forecast_for_park("เขาใหญ่", "2026-11-14")

        self.assertTrue(result["model_info"]["trained"])
        self.assertEqual(result["model_info"]["algorithm"], "Random Forest")
        self.assertNotIn("weather", result)
        self.assertIn("กรมอุตุนิยมวิทยา", result["model_info"]["note"])
        self.assertGreater(result["crowd"]["estimated_visitors_per_day"], 0)


# เปิดตัวรันทดสอบ unittest เมื่อเรียกไฟล์นี้โดยตรง
if __name__ == "__main__":
    unittest.main()
