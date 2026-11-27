"""Build historical park/weather data and train crowd forecasting models.

สคริปต์นี้เตรียมยอดผู้เข้าชมและสภาพอากาศรายเดือน สร้างฟีเจอร์ Lag/ฤดูกาล
เปรียบเทียบโมเดล และบันทึกโมเดลพร้อมผลประเมินให้ forecast.py ใช้
"""

# รับคำสั่งงานฝึกโมเดลจากบรรทัดคำสั่ง
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import joblib
import numpy as np
import pandas as pd
# แยกและแปลงฟีเจอร์ประเภทข้อความ/ตัวเลขก่อนส่งเข้าโมเดล
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBRegressor

from forecast import PARKS, canonical_park_name
from import_tourism_stats import (
    DATA_DIR as RAW_DATA_DIR,
    MONTHS_ORDER,
    PROCESSED_DIR,
    import_tourism_stats,
)


ROOT = os.path.dirname(os.path.abspath(__file__))
WEATHER_PATH = os.path.join(PROCESSED_DIR, "historical_weather_daily.csv")
TRAINING_DATA_PATH = os.path.join(PROCESSED_DIR, "park_visitors_weather_training.csv")
MODEL_DIR = os.path.join(ROOT, "models")
MODEL_PATH = os.path.join(MODEL_DIR, "park_crowd_model.joblib")
METRICS_PATH = os.path.join(MODEL_DIR, "training_metrics.json")
# ฟีเจอร์ที่โมเดลใช้ร่วมกัน; target คือยอดผู้เข้าชมรายเดือนในคอลัมน์ visitors
FEATURE_COLUMNS = (
    "park",
    "province",
    "lag_12",
    "temperature_c",
    "precipitation_mm",
    "rainy_days",
    "month_sin",
    "month_cos",
)
CATEGORICAL_FEATURES = ("park", "province")
NUMERIC_FEATURES = tuple(
    column for column in FEATURE_COLUMNS if column not in CATEGORICAL_FEATURES
)
MONTH_NUMBERS = {
    "ต.ค.": 10,
    "พ.ย.": 11,
    "ธ.ค.": 12,
    "ม.ค.": 1,
    "ก.พ.": 2,
    "มี.ค.": 3,
    "เม.ย.": 4,
    "พ.ค.": 5,
    "มิ.ย.": 6,
    "ก.ค.": 7,
    "ส.ค.": 8,
    "ก.ย.": 9,
}
START_DATE = "2020-10-01"
END_DATE = "2026-09-30"
WEATHER_REQUEST_INTERVAL_SECONDS = 3
WEATHER_RETRY_ATTEMPTS = 4


def _weather_retry_delay(error, attempt):
    """กำหนดเวลารอก่อนลองเรียก API อากาศซ้ำ โดยเคารพ Retry-After"""
    if isinstance(error, HTTPError) and error.code == 429:
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                try:
                    retry_date = parsedate_to_datetime(retry_after)
                    if retry_date.tzinfo is None:
                        retry_date = retry_date.replace(tzinfo=timezone.utc)
                    delay = (retry_date - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = 0
            return max(15 * (2 ** attempt), delay, 0)
        return 15 * (2 ** attempt)
    return 2 ** attempt


def _write_weather_cache(records, output_path):
    """ตรวจชนิดข้อมูลอากาศ ตัดแถวซ้ำ/ไม่สมบูรณ์ แล้วบันทึกเป็น CSV"""
    weather = pd.DataFrame(records)
    if weather.empty:
        raise ValueError("ไม่พบข้อมูลสภาพอากาศย้อนหลัง")
    weather["date"] = pd.to_datetime(weather["date"], errors="coerce")
    weather["temperature_c"] = pd.to_numeric(weather["temperature_c"], errors="coerce")
    weather["precipitation_mm"] = pd.to_numeric(
        weather["precipitation_mm"], errors="coerce"
    )
    weather = weather.dropna(subset=["date", "temperature_c", "precipitation_mm"])
    weather = weather.drop_duplicates(["park", "date"]).sort_values(["park", "date"])
    weather.to_csv(output_path, index=False, encoding="utf-8-sig")
    return weather.reset_index(drop=True)

##แปลงข้อมูลจากตารางรายปีให้เป็น หนึ่งอุทยานต่อหนึ่งเดือน รวมถึงแปลงปีงบประมาณเป็นปีปฏิทิน
def load_monthly_visitors(csv_path):
    """แปลงสถิติปีงบประมาณจากตารางกว้างเป็นระเบียนอุทยาน/เดือน"""
    data = pd.read_csv(csv_path, encoding="utf-8-sig")
    required = {"อุทยานแห่งชาติ", "ปีงบประมาณ", *MONTHS_ORDER}
    missing = required.difference(data.columns)
    if missing:
        raise ValueError(f"tourism CSV ขาดคอลัมน์ที่จำเป็น: {sorted(missing)}")

    long_data = data.melt(
        id_vars=["อุทยานแห่งชาติ", "ปีงบประมาณ"],
        value_vars=list(MONTHS_ORDER),
        var_name="month_name",
        value_name="visitors",
    )
    long_data["park"] = long_data["อุทยานแห่งชาติ"].map(canonical_park_name)
    long_data = long_data[long_data["park"].isin(PARKS)].copy()
    long_data["year"] = pd.to_numeric(long_data["ปีงบประมาณ"], errors="coerce")
    long_data["visitors"] = pd.to_numeric(long_data["visitors"], errors="coerce")
    long_data["month_num"] = long_data["month_name"].map(MONTH_NUMBERS)
    long_data = long_data.dropna(subset=["year", "visitors", "month_num"]).copy()
    long_data["year"] = long_data["year"].astype(int)
    long_data["month_num"] = long_data["month_num"].astype(int)
    if (long_data["visitors"] < 0).any():
        raise ValueError("พบจำนวนผู้เข้าชมติดลบในไฟล์สถิติ")

    long_data["calendar_year"] = long_data["year"] - 543
    long_data.loc[long_data["month_num"] >= 10, "calendar_year"] -= 1
    long_data["period_id"] = long_data["calendar_year"] * 12 + long_data["month_num"]
    long_data["province"] = long_data["park"].map(
        {name: park["province"] for name, park in PARKS.items()}
    )
    result = (
        long_data.groupby(
            ["park", "province", "year", "month_num", "calendar_year", "period_id"],
            as_index=False,
        )["visitors"]
        .sum()
        .sort_values(["park", "period_id"])
        .reset_index(drop=True)
    )
    if result.empty:
        raise ValueError("ไม่มีข้อมูลรายเดือนที่ตรงกับอุทยานซึ่งรองรับในแอป")
    return result


def _read_weather_response(park_name, coordinates):
    """เรียกข้อมูลอากาศรายวันย้อนหลังของอุทยานจาก Open-Meteo"""
    query = urlencode(
        {
            "latitude": coordinates["lat"],
            "longitude": coordinates["lon"],
            "start_date": START_DATE,
            "end_date": END_DATE,
            "daily": "temperature_2m_mean,precipitation_sum",
            "timezone": "Asia/Bangkok",
        }
    )
    request = Request(
        f"https://archive-api.open-meteo.com/v1/archive?{query}",
        headers={"User-Agent": "NeeQueue historical training dataset"},
    )
    for attempt in range(WEATHER_RETRY_ATTEMPTS):
        try:
            with urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except (HTTPError, URLError, TimeoutError) as error:
            if attempt == WEATHER_RETRY_ATTEMPTS - 1:
                raise RuntimeError(
                    f"ดึงข้อมูลอากาศย้อนหลังของ {park_name} จาก Open-Meteo ไม่สำเร็จ: {error}"
                ) from error
            delay = _weather_retry_delay(error, attempt)
            if isinstance(error, HTTPError):
                error.close()
            print(
                f"Open-Meteo ตอบกลับผิดพลาดสำหรับ {park_name}; "
                f"ลองใหม่ใน {delay:g} วินาที ({attempt + 1}/{WEATHER_RETRY_ATTEMPTS - 1})",
                file=sys.stderr,
            )
            time.sleep(delay)

    daily = payload.get("daily")
    if not isinstance(daily, dict):
        raise ValueError(f"Open-Meteo ไม่ส่งข้อมูล daily สำหรับ {park_name}: {payload}")
    dates = daily.get("time", [])
    temperatures = daily.get("temperature_2m_mean", [])
    rainfall = daily.get("precipitation_sum", [])
    if not dates or not (len(dates) == len(temperatures) == len(rainfall)):
        raise ValueError(f"ข้อมูลอากาศรายวันไม่ครบหรือจำนวนแถวไม่ตรงกันสำหรับ {park_name}")

    return [
        {
            "park": park_name,
            "province": coordinates["province"],
            "date": day,
            "temperature_c": temperature,
            "precipitation_mm": precipitation,
        }
        for day, temperature, precipitation in zip(dates, temperatures, rainfall)
    ]


def load_or_download_weather(park_names, output_path, refresh=False):
    """ใช้ข้อมูลอากาศที่แคชไว้ หรือดาวน์โหลดเฉพาะอุทยานที่ยังขาดข้อมูล"""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    cached = pd.DataFrame()
    if not refresh and os.path.isfile(output_path):
        cached = pd.read_csv(output_path, encoding="utf-8-sig")

    if not cached.empty:
        cached["date"] = pd.to_datetime(cached["date"], errors="coerce")
    records = []
    parks_to_download = []
    for park_name in sorted(park_names):
        park = PARKS[park_name]
        park_cache = cached[cached["park"] == park_name] if not cached.empty else cached
        cache_is_complete = (
            not park_cache.empty
            and park_cache["date"].min() <= pd.Timestamp(START_DATE)
            and park_cache["date"].max() >= pd.Timestamp(END_DATE)
        )
        if cache_is_complete:
            records.extend(park_cache.to_dict("records"))
            continue

        parks_to_download.append(park_name)

    for index, park_name in enumerate(parks_to_download):
        park = PARKS[park_name]
        coordinates = {
            "lat": park["lat"],
            "lon": park["lon"],
            "province": park["province"],
        }
        print(f"กำลังดึงสภาพอากาศย้อนหลัง: {park_name}")
        records.extend(_read_weather_response(park_name, coordinates))
        if not refresh:
            _write_weather_cache(records, output_path)
        if index < len(parks_to_download) - 1:
            time.sleep(WEATHER_REQUEST_INTERVAL_SECONDS)

    return _write_weather_cache(records, output_path)

## รวมข้อมูลผู้เข้าชมกับอากาศย้อนหลังจาก Open-Meteo และสร้างฟีเจอร์
#ฟีเจอร์สำคัญ: อุทยาน จังหวัด จำนวนผู้เข้าชมเดือนเดียวกันปีก่อน (lag_12) อุณหภูมิ ปริมาณฝน จำนวนวันฝนตก และเดือนที่แปลง##
def prepare_training_data(visitors, weather_daily):
    """รวมข้อมูลผู้เข้าชมกับอากาศและสร้างฟีเจอร์สำหรับฝึกโมเดล"""
    weather = weather_daily.copy()
    # สรุปอากาศรายวันเป็นฟีเจอร์รายเดือนก่อนจับคู่กับยอดผู้เข้าชม
    weather["date"] = pd.to_datetime(weather["date"], errors="coerce")
    weather["calendar_year"] = weather["date"].dt.year
    weather["month_num"] = weather["date"].dt.month
    weather["period_id"] = weather["calendar_year"] * 12 + weather["month_num"]
    weather["year"] = weather["calendar_year"] + 543
    weather.loc[weather["month_num"] >= 10, "year"] += 1
    weather["rainy_day"] = (weather["precipitation_mm"] >= 1.0).astype(int)

    monthly_weather = (
        weather.groupby(
            ["park", "province", "year", "calendar_year", "month_num", "period_id"],
            as_index=False,
        )
        .agg(
            temperature_c=("temperature_c", "mean"),
            precipitation_mm=("precipitation_mm", "sum"),
            rainy_days=("rainy_day", "sum"),
        )
    )
    monthly = visitors.merge(
        monthly_weather,
        on=["park", "province", "year", "calendar_year", "month_num", "period_id"],
        how="inner",
        validate="one_to_one",
    )
    # ผูกยอดของเดือนเดียวกันปีก่อนด้วย period_id ที่เลื่อนไป 12 เดือน
    lagged = visitors[["park", "period_id", "visitors"]].copy()
    lagged["period_id"] += 12
    lagged = lagged.rename(columns={"visitors": "lag_12"})
    monthly = monthly.merge(
        lagged, on=["park", "period_id"], how="left", validate="one_to_one"
    )
    monthly["month_sin"] = np.sin(2 * np.pi * monthly["month_num"] / 12)
    monthly["month_cos"] = np.cos(2 * np.pi * monthly["month_num"] / 12)
    # ตัดแถวที่ขาดฟีเจอร์หรือ target เพื่อไม่ส่งข้อมูลไม่ครบเข้าโมเดล
    training = monthly.dropna(
        subset=list(FEATURE_COLUMNS) + ["visitors"]
    ).copy()
    if training.empty:
        raise ValueError("รวมข้อมูลผู้เข้าชมกับอากาศแล้วไม่มีแถวที่มีข้อมูลครบ")
    return training, monthly_weather


def _make_estimator(regressor):
    """สร้าง pipeline ที่แปลงข้อมูลหมวดหมู่ก่อนส่งเข้า regressor"""
    preprocessor = ColumnTransformer(
        [
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
            ("numeric", "passthrough", NUMERIC_FEATURES),
        ]
    )
    return Pipeline([("preprocess", preprocessor), ("regressor", regressor)])

# คำนวณ MAE, RMSE, MAPE เฉพาะค่าจริงที่ไม่เป็นศูนย์ และ R²
def _score(actual, predicted):
    """คำนวณตัวชี้วัดความคลาดเคลื่อนและความพอดีของผลทำนาย"""
    actual = np.asarray(actual, dtype=float)
    predicted = np.maximum(np.asarray(predicted, dtype=float), 0)
    nonzero = actual != 0
    mape = (
        float(np.mean(np.abs((actual[nonzero] - predicted[nonzero]) / actual[nonzero])) * 100)
        if nonzero.any()
        else None
    )
    return {
        "mae_visitors": float(mean_absolute_error(actual, predicted)),
        "rmse_visitors": float(np.sqrt(mean_squared_error(actual, predicted))),
        "mape_percent_nonzero": mape,
        "r2": float(r2_score(actual, predicted)) if len(actual) > 1 else None,
    }

#train_models เปรียบเทียบ Random Forest กับ XGBoost
#แบ่งข้อมูลตามเวลา: ฝึกถึงปีงบประมาณ 2567, validation 2568, test 2569
#เลือกโมเดลจาก MAE ของ validation ที่ต่ำที่สุด แล้วฝึกโมเดลสำหรับใช้งานใหม่ด้วยข้อมูลทั้งหมด
def train_models(training, monthly_weather, model_path=MODEL_PATH, metrics_path=METRICS_PATH):
    """ฝึก เปรียบเทียบ และบันทึกโมเดลพร้อมรายงานผลประเมิน"""
    # แยกปีตามลำดับเวลาเพื่อกันข้อมูลอนาคตไหลเข้า train
    train = training[training["year"] <= 2567]
    validation = training[training["year"] == 2568]
    test = training[training["year"] == 2569]
    if train.empty or validation.empty or test.empty:
        raise ValueError(
            "ต้องมีข้อมูลพร้อมใช้ใน FY 2564–2567 (train), FY 2568 (validation), "
            "และ FY 2569 (test); ตรวจสอบไฟล์ผู้เข้าชมและข้อมูลอากาศ"
        )

    specifications = {
        "Random Forest": RandomForestRegressor(
            n_estimators=400, min_samples_leaf=2, random_state=42, n_jobs=-1
        ),
        "XGBoost": XGBRegressor(
            n_estimators=400,
            max_depth=4,
            learning_rate=0.04,
            subsample=0.85,
            colsample_bytree=0.85,
            reg_lambda=1.0,
            objective="reg:squarederror",
            eval_metric="rmse",
            random_state=42,
            n_jobs=-1,
            tree_method="hist",
        ),
    }
    model_metrics = {}
    validation_mae = {}
    for name, regressor in specifications.items():
        estimator = _make_estimator(regressor)
        estimator.fit(train[list(FEATURE_COLUMNS)], train["visitors"])
        model_metrics[name] = {}
        for split_name, split in (("validation_fy_2568", validation), ("test_fy_2569", test)):
            predictions = estimator.predict(split[list(FEATURE_COLUMNS)])
            model_metrics[name][split_name] = {
                "rows": int(len(split)),
                **_score(split["visitors"], predictions),
            }
        validation_mae[name] = model_metrics[name]["validation_fy_2568"]["mae_visitors"]

    # เลือกจาก validation MAE เท่านั้น แล้วค่อยฝึกโมเดลใช้งานจริงด้วยข้อมูลทั้งหมด
    selected_model = min(validation_mae, key=validation_mae.get)
    final_estimator = _make_estimator(specifications[selected_model])
    final_estimator.fit(training[list(FEATURE_COLUMNS)], training["visitors"])

    climate = (
        monthly_weather.groupby(["park", "month_num"], as_index=False)
        .agg(
            temperature_c=("temperature_c", "mean"),
            precipitation_mm=("precipitation_mm", "mean"),
            rainy_days=("rainy_days", "mean"),
        )
        .to_dict("records")
    )
    history = {
        (row.park, int(row.period_id)): float(row.visitors)
        for row in training.itertuples(index=False)
    }
    bundle = {
        "format_version": 1,
        "estimator": final_estimator,
        "selected_model": selected_model,
        "feature_columns": list(FEATURE_COLUMNS),
        "history": history,
        "climatology": {
            (row["park"], int(row["month_num"])): {
                "temperature_c": float(row["temperature_c"]),
                "precipitation_mm": float(row["precipitation_mm"]),
                "rainy_days": float(row["rainy_days"]),
            }
            for row in climate
        },
        "training_period": {
            "first_fiscal_year": int(training["year"].min()),
            "last_fiscal_year": int(training["year"].max()),
            "rows": int(len(training)),
        },
        "metrics": model_metrics,
    }
    os.makedirs(os.path.dirname(os.path.abspath(model_path)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(metrics_path)), exist_ok=True)
    joblib.dump(bundle, model_path)

    report = {
        "selected_model": selected_model,
        "selection_rule": "lowest validation MAE on FY 2568",
        "training_period": bundle["training_period"],
        "evaluation": model_metrics,
        "weather_source": (
            "Open-Meteo Archive API; daily historical reanalysis at each park coordinate"
        ),
        "test_note": (
            "FY 2569 test uses observed historical archive weather and prior-year visitor lag. "
            "Future app forecasts use historical weather climatology, not a live weather forecast."
        ),
    }
    with open(metrics_path, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    return bundle, report


def main():
    """ประมวลผลตัวเลือก CLI แล้วนำเข้าข้อมูล ฝึกโมเดล และรายงานผล"""
    parser = argparse.ArgumentParser(
        description="รวมสถิติผู้เข้าชม ดึงอากาศย้อนหลัง และฝึก Random Forest/XGBoost"
    )
    parser.add_argument(
        "--refresh-weather",
        action="store_true",
        help="ดึงข้อมูลอากาศย้อนหลังจาก Open-Meteo ใหม่ทั้งหมด",
    )
    parser.add_argument(
        "--refresh-tourism",
        action="store_true",
        help="นำเข้าข้อมูล Excel ใหม่แม้มีไฟล์ CSV เดิมอยู่แล้ว",
    )
    parser.add_argument(
        "--tourism-csv",
        default=os.path.join(PROCESSED_DIR, "tourism_stats.csv"),
        help="ไฟล์ CSV สถิติผู้เข้าชมที่รวมจาก Excel",
    )
    args = parser.parse_args()

    os.makedirs(PROCESSED_DIR, exist_ok=True)
    if args.refresh_tourism or not os.path.isfile(args.tourism_csv):
        row_count, imported_count, missing_count = import_tourism_stats(
            RAW_DATA_DIR, args.tourism_csv
        )
        print(
            f"นำเข้าสถิติสำเร็จ: {row_count:,} แถว จาก {imported_count} ไฟล์ "
            f"(ขาด {missing_count} ไฟล์)"
        )
    visitors = load_monthly_visitors(args.tourism_csv)
    park_names = sorted(visitors["park"].unique())
    weather = load_or_download_weather(
        park_names, WEATHER_PATH, refresh=args.refresh_weather
    )
    training, monthly_weather = prepare_training_data(visitors, weather)
    training.to_csv(TRAINING_DATA_PATH, index=False, encoding="utf-8-sig")
    bundle, report = train_models(training, monthly_weather)
    print(
        f"ชุดฝึกพร้อมใช้: {len(training):,} แถว | {len(park_names)} อุทยาน | "
        f"อากาศรายวัน {len(weather):,} แถว"
    )
    print(f"โมเดลที่เลือก: {bundle['selected_model']}")
    print(f"บันทึกโมเดล: {MODEL_PATH}")
    print(f"บันทึกผลประเมิน: {METRICS_PATH}")
    print(f"บันทึกชุดฝึก: {TRAINING_DATA_PATH}")
    return 0


# เริ่มขั้นตอนฝึกโมเดลเฉพาะเมื่อรันสคริปต์นี้โดยตรง
if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
