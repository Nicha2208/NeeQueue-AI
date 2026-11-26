"""ชุดทดสอบการนำเข้าสถิติ แคชอากาศ และการสร้างฟีเจอร์ฝึกโมเดล"""

import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

import pandas as pd

from import_tourism_stats import PROCESSED_DIR
from train_model import (
    END_DATE,
    START_DATE,
    load_monthly_visitors,
    load_or_download_weather,
    prepare_training_data,
)


class HistoricalTrainingDataTests(unittest.TestCase):
    """ทดสอบการนำเข้าข้อมูลรายเดือน แคชอากาศ และการสร้างฟีเจอร์ฝึกโมเดล"""

    # ตรวจการดาวน์โหลดแบบต่อเนื่องเมื่อบางอุทยานล้มเหลวระหว่างทาง
    def test_weather_download_saves_completed_parks_and_resumes_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "weather.csv")
            park_names = ["เขาใหญ่", "ตะรุเตา"]
            first_park, failing_park = sorted(park_names)
            fail_once = [True]

            def weather_response(park_name, coordinates):
                if park_name == failing_park and fail_once[0]:
                    fail_once[0] = False
                    raise RuntimeError("simulated download failure")
                return [
                    {
                        "park": park_name,
                        "province": coordinates["province"],
                        "date": day,
                        "temperature_c": 25.0,
                        "precipitation_mm": 1.0,
                    }
                    for day in (START_DATE, END_DATE)
                ]

            with patch("train_model._read_weather_response", side_effect=weather_response):
                with self.assertRaisesRegex(RuntimeError, "simulated download failure"):
                    load_or_download_weather(park_names, path)

            saved = pd.read_csv(path, encoding="utf-8-sig")
            self.assertEqual(set(saved["park"]), {first_park})

            with patch("train_model._read_weather_response", side_effect=weather_response) as download:
                resumed = load_or_download_weather(park_names, path)

            download.assert_called_once()
            self.assertEqual(set(resumed["park"]), set(park_names))

    # ตรวจการแปลงชื่ออุทยานและปีงบประมาณจากไฟล์ที่นำเข้า
    def test_imported_tourism_statistics_include_tarutao(self):
        visitors = load_monthly_visitors(
            os.path.join(PROCESSED_DIR, "tourism_stats.csv")
        )
        tarutao = visitors[visitors["park"] == "ตะรุเตา"]

        self.assertEqual(set(tarutao["year"]), {2564, 2565, 2566, 2567, 2568, 2569})
        self.assertEqual(set(tarutao["province"]), {"สตูล"})
        self.assertGreater(len(tarutao), 0)

    def test_workbook_spelling_variation_maps_to_kitchakut(self):
        visitors = load_monthly_visitors(
            os.path.join(PROCESSED_DIR, "tourism_stats.csv")
        )

        self.assertIn("เขาคิชฌกูฏ", set(visitors["park"]))

    def test_imported_fiscal_months_map_to_calendar_periods(self):
        row = {
            "อุทยานแห่งชาติ": "อุทยานแห่งชาติเขาใหญ่",
            "ปีงบประมาณ": 2564,
            "ต.ค.": 100,
            "พ.ย.": 200,
            "ธ.ค.": 300,
            "ม.ค.": 400,
            "ก.พ.": None,
            "มี.ค.": None,
            "เม.ย.": None,
            "พ.ค.": None,
            "มิ.ย.": None,
            "ก.ค.": None,
            "ส.ค.": None,
            "ก.ย.": None,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "visitors.csv")
            pd.DataFrame([row]).to_csv(path, index=False, encoding="utf-8-sig")
            visitors = load_monthly_visitors(path)

        october = visitors[visitors["month_num"] == 10].iloc[0]
        january = visitors[visitors["month_num"] == 1].iloc[0]
        self.assertEqual(october["calendar_year"], 2020)
        self.assertEqual(october["visitors"], 100)
        self.assertEqual(january["calendar_year"], 2021)
        self.assertEqual(january["visitors"], 400)

    # ตรวจการ join สภาพอากาศรายเดือนและการสร้าง Lag-12
    def test_weather_join_uses_same_month_of_previous_year_as_lag(self):
        visitors = []
        weather = []
        for year in (2020, 2021):
            for month in range(1, 13):
                fiscal_year = year + 543 + (month >= 10)
                period_id = year * 12 + month
                visitors.append(
                    {
                        "park": "เขาใหญ่",
                        "province": "นครราชสีมา",
                        "year": fiscal_year,
                        "month_num": month,
                        "calendar_year": year,
                        "period_id": period_id,
                        "visitors": year * 100 + month,
                    }
                )
                weather.append(
                    {
                        "park": "เขาใหญ่",
                        "province": "นครราชสีมา",
                        "date": date(year, month, 15),
                        "temperature_c": 25.0,
                        "precipitation_mm": 2.0,
                    }
                )

        training, _ = prepare_training_data(pd.DataFrame(visitors), pd.DataFrame(weather))
        target = training[
            (training["calendar_year"] == 2021) & (training["month_num"] == 10)
        ].iloc[0]
        self.assertEqual(target["lag_12"], 2020 * 100 + 10)
        self.assertEqual(target["rainy_days"], 1)
        self.assertEqual(target["precipitation_mm"], 2.0)


# เปิดตัวรันทดสอบ unittest เมื่อเรียกไฟล์นี้โดยตรง
if __name__ == "__main__":
    unittest.main()
