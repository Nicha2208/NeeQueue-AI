"""Park crowd forecasting with historical attendance models and a seasonal fallback.

Daily weather forecasts are retrieved separately from the Thai Meteorological
Department and are never inferred from historical climate data in this module.

โมดูลนี้เลือกแหล่งประมาณจำนวนผู้เข้าชม คำนวณระดับความหนาแน่น
และจัดอันดับอุทยานทางเลือก ก่อนส่งผลในรูปแบบที่ API นำไปใช้ได้
"""

# โมดูลนี้คำนวณจำนวนผู้เข้าชมเท่านั้น ส่วนอากาศรายวันต้องดึงจากกรมอุตุนิยมวิทยาแยกต่างหาก
# โมดูลปฏิทินสำหรับคำนวณชื่อฤดูกาลและแกนเวลารายเดือน
import calendar
# อ่านข้อมูลเชิงตารางและค่าจากไฟล์โมเดล/สถิติ
import csv
import json
import os
import re
# แปลงข้อมูลวันที่และคำนวณอัตราส่วนภูมิศาสตร์
from datetime import date, timedelta
from math import asin, cos, isfinite, pi, radians, sin, sqrt


# ข้อมูลตั้งต้นและโปรไฟล์อุทยานที่ใช้เป็นอินพุต/ทางเลือกสำรองของระบบ
# capacity คือค่าความจุอ้างอิง; baseline เรียงตามวันธรรมดา/สุดสัปดาห์/วันหยุด
# peak คือเดือนท่องเที่ยวสูง และ climate เป็นกลุ่มภูมิอากาศสำหรับอุทยานที่ต้องเติมโปรไฟล์
# vibe เป็นเวกเตอร์เปรียบเทียบบรรยากาศ ส่วน official_capacity บอกว่าความจุเป็นข้อมูลทางการหรือไม่
# อุทยานที่ไม่มีค่าทางการจะใช้ค่าต้นแบบ และผลลัพธ์จะแจ้งสถานะนี้แก่ผู้ใช้
PARKS = {
    "เขาใหญ่": {
        "province": "นครราชสีมา", "lat": 14.440, "lon": 101.370,
        "capacity": 3000, "baseline": (1200, 3500, 4500), "peak": (11, 12, 1, 2),
        "climate": "central", "vibe": (0.9, 0.6, 0.4, 0.0, 0.8),
        "hidden": False, "scenery": "ผืนป่า จุดชมวิว และสัตว์ป่า",
        "impact": "ช่วยกระจายรายได้ไปยังที่พัก ร้านอาหาร และชุมชนรอบอุทยาน",
        "official_capacity": True,
    },
    "ดอยอินทนนท์": {
        "province": "เชียงใหม่", "lat": 18.588, "lon": 98.487,
        "capacity": 2500, "baseline": (800, 2800, 3800), "peak": (11, 12, 1, 2),
        "climate": "north", "vibe": (0.7, 1.0, 0.5, 0.0, 0.5),
        "hidden": False, "scenery": "ยอดดอยสูง ป่าดิบเขา และน้ำตก",
        "impact": "สนับสนุนสินค้าและบริการจากชุมชนบนพื้นที่สูง",
        "official_capacity": True,
    },
    "เอราวัณ": {
        "province": "กาญจนบุรี", "lat": 14.370, "lon": 99.140,
        "capacity": 2000, "baseline": (600, 2200, 3000), "peak": (11, 12, 1, 2, 3, 4),
        "climate": "central", "vibe": (0.7, 0.5, 1.0, 0.0, 0.3),
        "hidden": False, "scenery": "น้ำตกหลายชั้นและแอ่งน้ำสีเขียว",
        "impact": "สร้างรายได้ให้ธุรกิจท้องถิ่นในจังหวัดกาญจนบุรี",
        "official_capacity": True,
    },
    "หมู่เกาะสิมิลัน": {
        "province": "พังงา", "lat": 8.650, "lon": 97.640,
        "capacity": 3500, "baseline": (1500, 3000, 4000), "peak": (10, 11, 12, 1, 2, 3, 4, 5),
        "climate": "andaman", "vibe": (0.1, 0.2, 0.3, 1.0, 0.4),
        "hidden": False, "scenery": "ทะเลใส แนวปะการัง และจุดชมวิวชายฝั่ง",
        "impact": "สนับสนุนชุมชนและผู้ประกอบการท่องเที่ยวทางทะเล",
        "official_capacity": True,
    },
    "ภูกระดึง": {
        "province": "เลย", "lat": 16.885, "lon": 101.805,
        "capacity": 2000, "baseline": (500, 1800, 2800), "peak": (10, 11, 12, 1, 2),
        "climate": "north", "vibe": (0.6, 1.0, 0.5, 0.0, 0.3),
        "hidden": False, "scenery": "เส้นทางเดินป่า ลานสน และหน้าผาชมพระอาทิตย์",
        "impact": "สนับสนุนชุมชนและผู้ให้บริการเส้นทางเดินป่าในจังหวัดเลย",
        "official_capacity": True,
    },
    "ดอยสุเทพ-ปุย": {
        "province": "เชียงใหม่", "lat": 18.805, "lon": 98.922,
        "capacity": 2000, "baseline": (900, 2500, 3500), "peak": (11, 12, 1, 2),
        "climate": "north", "vibe": (0.7, 0.8, 0.4, 0.0, 0.3),
        "hidden": False, "scenery": "ป่าเขา น้ำตก และจุดชมวิวเมืองเชียงใหม่",
        "impact": "เชื่อมโยงรายได้กับร้านค้าและชุมชนรอบเมืองเชียงใหม่",
        "official_capacity": True,
    },
    "หาดนพรัตน์ธารา-หมู่เกาะพีพี": {
        "province": "กระบี่", "lat": 7.740, "lon": 98.770,
        "capacity": 4000, "baseline": (2000, 4500, 6000), "peak": (11, 12, 1, 2, 3, 4),
        "climate": "andaman", "vibe": (0.1, 0.1, 0.2, 1.0, 0.4),
        "hidden": False, "scenery": "ชายหาด หน้าผาหินปูน และทะเลอันดามัน",
        "impact": "สนับสนุนอาชีพชุมชนและผู้ประกอบการท่องเที่ยวทางทะเล",
        "official_capacity": True,
    },
    "ทับลาน": {
        "province": "ปราจีนบุรี", "lat": 14.170, "lon": 101.950,
        "capacity": 1500, "baseline": (300, 800, 1200), "peak": (10, 11, 12, 1, 2),
        "climate": "central", "vibe": (0.8, 0.5, 0.5, 0.0, 0.5),
        "hidden": True, "scenery": "ป่าลาน ป่าผืนใหญ่ และเส้นทางธรรมชาติ",
        "impact": "ช่วยกระจายรายได้สู่ชุมชนรอบผืนป่ามรดกโลก",
        "official_capacity": True,
    },
    "แก่งกระจาน": {
        "province": "เพชรบุรี", "lat": 12.820, "lon": 99.580,
        "capacity": 1500, "baseline": (400, 1200, 1800), "peak": (10, 11, 12, 1, 2),
        "climate": "central", "vibe": (0.9, 0.6, 0.4, 0.0, 0.8),
        "hidden": False, "scenery": "ป่ามรดกโลก อ่างเก็บน้ำ และจุดชมทะเลหมอก",
        "impact": "สนับสนุนชุมชนและบริการท้องถิ่นในจังหวัดเพชรบุรี",
        "official_capacity": True,
    },
    "ภูเรือ": {
        "province": "เลย", "lat": 17.480, "lon": 101.350,
        "capacity": 1000, "baseline": (300, 900, 1500), "peak": (10, 11, 12, 1),
        "climate": "north", "vibe": (0.5, 1.0, 0.3, 0.0, 0.2),
        "hidden": False, "scenery": "ยอดภู อากาศเย็น และจุดชมพระอาทิตย์",
        "impact": "สนับสนุนผลผลิตและที่พักของชุมชนจังหวัดเลย",
        "official_capacity": True,
    },
    "อุทยานแห่งชาติภูลังกา": {
        "province": "บึงกาฬ", "lat": 17.9544, "lon": 104.1268,
        "capacity": 1000, "baseline": (250, 650, 900), "peak": (10, 11, 12, 1, 2),
        "climate": "northeast", "vibe": (0.8, 0.6, 0.8, 0.0, 0.2),
        "hidden": True, "scenery": "ภูเขาหินทราย ป่า น้ำตก และถ้ำนาคา",
        "impact": "ช่วยกระจายรายได้สู่ชุมชนและผู้ประกอบการท้องถิ่นในจังหวัดบึงกาฬ",
        "official_capacity": False,
    },
    "แม่ปิง": {
        "province": "ลำพูน", "lat": 17.550, "lon": 98.650,
        "capacity": 1000, "baseline": (250, 650, 900), "peak": (11, 12, 1, 2),
        "climate": "north", "vibe": (0.8, 0.5, 0.6, 0.0, 0.4),
        "hidden": True, "scenery": "ป่า ภูเขา และอ่างเก็บน้ำ",
        "impact": "กระจายรายได้สู่ชุมชนท้องถิ่นในจังหวัดลำพูน",
        "official_capacity": False,
    },
    "ห้วยน้ำดัง": {
        "province": "เชียงใหม่", "lat": 19.303, "lon": 98.618,
        "capacity": 1000, "baseline": (250, 650, 900), "peak": (10, 11, 12, 1, 2),
        "climate": "north", "vibe": (0.7, 1.0, 0.4, 0.0, 0.2),
        "hidden": True, "scenery": "ทะเลหมอกและจุดชมวิวภูเขา",
        "impact": "สนับสนุนที่พักและผลิตภัณฑ์จากชุมชนพื้นที่สูง",
        "official_capacity": False,
    },
    "เขาสก": {
        "province": "สุราษฎร์ธานี", "lat": 8.910, "lon": 98.530,
        "capacity": 1000, "baseline": (400, 900, 1300), "peak": (12, 1, 2, 3, 4),
        "climate": "gulf", "vibe": (0.9, 0.4, 0.8, 0.0, 0.5),
        "hidden": False, "scenery": "ป่าดิบชื้น ภูเขาหินปูน และทะเลสาบ",
        "impact": "สร้างรายได้แก่ชุมชนและผู้ประกอบการท่องเที่ยวในพื้นที่",
        "official_capacity": False,
    },
    "หมู่เกาะอ่างทอง": {
        "province": "สุราษฎร์ธานี", "lat": 9.620, "lon": 99.680,
        "capacity": 1000, "baseline": (350, 800, 1100), "peak": (2, 3, 4, 5, 6, 7, 8),
        "climate": "gulf", "vibe": (0.1, 0.1, 0.2, 1.0, 0.2),
        "hidden": False, "scenery": "หมู่เกาะ จุดชมวิว และทะเลสีเขียวมรกต",
        "impact": "สนับสนุนอาชีพประมงและบริการท่องเที่ยวชุมชน",
        "official_capacity": False,
    },
    "เขาพนมเบญจา": {
        "province": "กระบี่", "lat": 8.260, "lon": 99.020,
        "capacity": 1000, "baseline": (200, 500, 750), "peak": (11, 12, 1, 2),
        "climate": "andaman", "vibe": (0.8, 0.7, 0.9, 0.0, 0.2),
        "hidden": True, "scenery": "ป่าภูเขา น้ำตก และเส้นทางธรรมชาติ",
        "impact": "ช่วยกระจายรายได้จากแหล่งท่องเที่ยวหลักสู่ชุมชนใกล้เคียง",
        "official_capacity": False,
    },
    "ปางสีดา": {
        "province": "สระแก้ว", "lat": 14.020, "lon": 102.200,
        "capacity": 1000, "baseline": (100, 250, 400), "peak": (10, 11, 12, 1, 2),
        "climate": "central", "vibe": (0.9, 0.5, 0.6, 0.0, 0.7),
        "hidden": True, "scenery": "ผืนป่าตะวันออก น้ำตก และแหล่งดูผีเสื้อ",
        "impact": "เพิ่มโอกาสให้ธุรกิจชุมชนและมัคคุเทศก์ท้องถิ่น",
        "official_capacity": False,
    },
    "น้ำตกเจ็ดสาวน้อย": {
        "province": "สระบุรี", "lat": 14.880, "lon": 101.060,
        "capacity": 1000, "baseline": (120, 300, 450), "peak": (10, 11, 12, 1, 2),
        "climate": "central", "vibe": (0.6, 0.2, 1.0, 0.0, 0.1),
        "hidden": True, "scenery": "น้ำตกและแอ่งน้ำกลางผืนป่า",
        "impact": "สนับสนุนร้านอาหารและผู้ประกอบการท้องถิ่นในพื้นที่",
        "official_capacity": False,
    },
}

ROOT = os.path.dirname(os.path.abspath(__file__))
# กำหนดไฟล์ข้อมูลสถิติและโมเดลที่ใช้ประกอบการพยากรณ์
MODEL_PATH = os.path.join(ROOT, "models", "park_crowd_model.joblib")
TOURISM_STATS_PATH = os.path.join(ROOT, "data", "processed", "tourism_stats.csv")
NATIONAL_PARKS_PATH = os.path.join(ROOT, "data", "national_parks.json")
_MODEL_BUNDLE = None


# ลำดับเดือนตามปีงบประมาณ (ต.ค.-ก.ย.) และ alias สำหรับปรับชื่อจากแหล่งข้อมูลต่างกัน
MONTH_COLUMNS = (
    ("ต.ค.", 10),
    ("พ.ย.", 11),
    ("ธ.ค.", 12),
    ("ม.ค.", 1),
    ("ก.พ.", 2),
    ("มี.ค.", 3),
    ("เม.ย.", 4),
    ("พ.ค.", 5),
    ("มิ.ย.", 6),
    ("ก.ค.", 7),
    ("ส.ค.", 8),
    ("ก.ย.", 9),
)
PARK_NAME_ALIASES = {
    "ภูลังกา": "อุทยานแห่งชาติภูลังกา",
    "ภูลดอาว": "อุทยานแห่งชาติภูลังกา",
    "อุทยานแห่งชาติภูลดอาว": "อุทยานแห่งชาติภูลังกา",
    "เขาคิชฌกูฎ": "เขาคิชฌกูฏ",
}


def _normalized_park_name(value):
    """ปรับชื่ออุทยานให้เปรียบเทียบได้โดยไม่ติดคำนำหน้า ช่องว่าง หรือขีด"""
    name = re.sub(r"^อุทยานแห่งชาติ\s*", "", str(value)).strip().casefold()
    return re.sub(r"[\s\-–—]+", "", name)


with open(NATIONAL_PARKS_PATH, encoding="utf-8-sig") as file:
    NATIONAL_PARK_RECORDS = json.load(file)["parks"]

# สร้างดัชนีชื่อที่ผ่านการ normalize แล้ว เพื่อค้นหาชื่อทางการหรือชื่อย่อได้รวดเร็ว
_PARK_NAME_LOOKUP = {
    _normalized_park_name(name): name
    for name in PARKS
}
for _record in NATIONAL_PARK_RECORDS:
    _PARK_NAME_LOOKUP.setdefault(
        _normalized_park_name(_record["name"]),
        _record["name"],
    )


def canonical_park_name(value):
    """แปลงชื่อจากชุดสถิติให้เป็นชื่อหลักที่ใช้ในทะเบียนอุทยานของระบบ"""
    name = re.sub(r"^อุทยานแห่งชาติ\s*", "", str(value)).strip()
    name = PARK_NAME_ALIASES.get(name, name)
    return _PARK_NAME_LOOKUP.get(_normalized_park_name(name), name)


def _load_visitor_history():
    """อ่าน CSV สถิติรายเดือน โดยข้ามชื่ออุทยาน ปี และจำนวนผู้เข้าชมที่ไม่ถูกต้อง"""
    history = {}
    with open(TOURISM_STATS_PATH, encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            # แปลงชื่อในไฟล์ให้เป็นชื่อหลักก่อนตรวจว่าอยู่ในทะเบียนอุทยานหรือไม่
            name = canonical_park_name(row.get("อุทยานแห่งชาติ", ""))
            if name not in _PARK_NAME_LOOKUP.values():
                continue
            # ปีในไฟล์เป็นปีงบประมาณ พ.ศ.; เก็บคู่ปี/เดือนเพื่อคำนวณย้อนกลับในภายหลัง
            try:
                fiscal_year = int(float(row["ปีงบประมาณ"]))
            except (KeyError, TypeError, ValueError):
                continue

            # เพิ่มเฉพาะจำนวนผู้เข้าชมที่เป็นตัวเลข finite และไม่ติดลบ
            for column, month in MONTH_COLUMNS:
                raw_visitors = row.get(column)
                if raw_visitors in (None, ""):
                    continue
                try:
                    visitors = float(raw_visitors)
                except ValueError:
                    continue
                if not isfinite(visitors) or visitors < 0:
                    continue
                history.setdefault(name, []).append((fiscal_year, month, visitors))
    return history


# โหลดประวัติครั้งเดียวตอนนำเข้าโมดูล เพื่อใช้ร่วมกันในคำขอพยากรณ์
VISITOR_HISTORY = _load_visitor_history()
# แยกอุทยานที่มีโปรไฟล์ baseline แบบกำหนดไว้ ออกจากอุทยานที่อาศัยสถิติย้อนหลัง
STATIC_PARK_NAMES = frozenset(PARKS)


def _historical_lags(park_name, travel_date):
    """คืนสถิติรายเดือนจริงของเดือนก่อนหน้าและเดือนเดียวกันปีก่อน"""
    monthly_visitors = {}
    for fiscal_year, month, visitors in VISITOR_HISTORY.get(park_name, []):
        calendar_year = fiscal_year - 543 - (month >= 10)
        period_id = calendar_year * 12 + month
        monthly_visitors[period_id] = visitors

    current_period = travel_date.year * 12 + travel_date.month

    def lag_for(period_id):
        """คืนยอดจริงของงวดที่ระบุ หรือ None เมื่อไม่มีข้อมูลในประวัติ"""
        visitors = monthly_visitors.get(period_id)
        if visitors is None:
            return None
        year, month = divmod(period_id - 1, 12)
        return {
            "period": f"{year:04d}-{month + 1:02d}",
            "monthly_visitors": round(visitors),
        }

    return {
        "lag_1": lag_for(current_period - 1),
        "lag_12": lag_for(current_period - 12),
    }


def _profile_climate(latitude, longitude):
    """จัดพิกัดเป็นภูมิภาคภูมิอากาศคร่าว ๆ เพื่อเติมข้อมูลให้ทะเบียนที่ขาดโปรไฟล์"""
    # ตรวจจากเงื่อนไขพื้นที่เฉพาะก่อน แล้วใช้ภูมิภาคกลางเป็นค่าปริยาย
    if longitude < 99.5 and latitude < 16:
        return "andaman"
    if latitude < 11.5:
        return "gulf"
    if latitude >= 16:
        return "north"
    if longitude >= 102:
        return "northeast"
    return "central"


# เพิ่มอุทยานจากทะเบียนทางการที่ยังไม่มีใน PARKS โดยใช้สถิติย้อนหลังถ้ามี
# ค่าความจุที่สร้างในขั้นตอนนี้เป็นค่าอ้างอิง ไม่ใช่ขีดความสามารถทางการ
for _record in NATIONAL_PARK_RECORDS:
    _name = canonical_park_name(_record["name"])
    if _name in PARKS:
        continue

    _latitude = float(_record["lat"])
    _longitude = float(_record["lng"])
    _history = VISITOR_HISTORY.get(_name, [])
    # แปลงยอดรายเดือนเป็นค่าเฉลี่ยต่อวัน เพื่อใช้เป็นฐานอ้างอิงจากข้อมูลที่มี
    _daily_history = [
        visitors / calendar.monthrange(
            fiscal_year - 543 - (month >= 10), month
        )[1]
        for fiscal_year, month, visitors in _history
        if visitors > 0
    ]
    _capacity_reference = max(1, round(max(_daily_history, default=1)))
    _province = str(_record.get("province", "")).split()[0]
    PARKS[_name] = {
        "province": _province,
        "lat": _latitude,
        "lon": _longitude,
        "capacity": _capacity_reference,
        "baseline": (1, 1, 1),
        "peak": (),
        "climate": _profile_climate(_latitude, _longitude),
        "vibe": (0.0, 0.0, 0.0, 0.0, 0.0),
        "hidden": False,
        "scenery": "พื้นที่ธรรมชาติและระบบนิเวศของอุทยาน",
        "impact": f"สนับสนุนชุมชนในจังหวัด{_province}",
        "official_capacity": False,
        "capacity_basis": "ค่าเฉลี่ยรายวันสูงสุดจากสถิติผู้เข้าชมรายเดือน",
    }


def _day_bucket(travel_date):
    """คืนชื่อประเภทวันและดัชนีที่ใช้เลือก baseline ของวันนั้น"""
    # ตรวจวันหยุดแบบวันที่คงที่ก่อนตรวจวันในสัปดาห์; วันหยุดตามจันทรคติไม่ได้รวมในรายการนี้
    if (travel_date.month, travel_date.day) in {
        (1, 1), (4, 6), (4, 13), (4, 14), (4, 15), (5, 1), (5, 4),
        (7, 28), (8, 12), (10, 13), (10, 23), (12, 5), (12, 10), (12, 31),
    }:
        return "วันหยุดนักขัตฤกษ์", 2
    if travel_date.weekday() >= 5:
        return "เสาร์-อาทิตย์", 1
    return "วันธรรมดา", 0


def _load_model_bundle():
    """โหลดไฟล์โมเดลแบบ lazy และเก็บไว้ในหน่วยความจำหลังตรวจเวอร์ชัน"""
    global _MODEL_BUNDLE
    if _MODEL_BUNDLE is not None:
        return _MODEL_BUNDLE
    if not os.path.isfile(MODEL_PATH):
        return None

    import joblib

    bundle = joblib.load(MODEL_PATH)
    if not isinstance(bundle, dict) or bundle.get("format_version") != 1:
        raise ValueError(f"รูปแบบไฟล์โมเดลไม่รองรับ: {MODEL_PATH}")
    _MODEL_BUNDLE = bundle
    return bundle

#เมื่อใช้โมเดล _historical_model_estimate จะ:
    #นำยอดผู้เข้าชมเดือนเดียวกันปีก่อนและข้อมูลอากาศเฉลี่ยย้อนหลังมาเป็นฟีเจอร์
    #ให้โมเดลทำนายจำนวนผู้เข้าชม รายเดือน
    #แปลงเป็นค่าเฉลี่ย รายวัน
    #ปรับตามประเภทวัน เช่น วันธรรมดาหรือวันหยุด
def _historical_model_estimate(park_name, park, travel_date, day_index):
    """ทำนายยอดรายเดือนด้วยโมเดล แล้วปรับเป็นยอดรายวันตามประเภทวันที่เลือก"""
    bundle = _load_model_bundle()
    if bundle is None:
        return None

    # lag_12 ใช้ยอดเดือนเดียวกันของปีก่อน ส่วนสภาพอากาศใช้ค่าเฉลี่ยย้อนหลังของเดือนเป้าหมาย
    month_num = travel_date.month
    period_id = travel_date.year * 12 + month_num
    previous_year_visitors = bundle["history"].get((park_name, period_id - 12))
    climate = bundle["climatology"].get((park_name, month_num))
    if previous_year_visitors is None or climate is None:
        return None

    import pandas as pd

    # สร้างฟีเจอร์ให้ตรงกับคอลัมน์ที่โมเดลบันทึกไว้ใน bundle
    features = {
        "park": park_name,
        "province": park["province"],
        "lag_12": previous_year_visitors,
        "temperature_c": climate["temperature_c"],
        "precipitation_mm": climate["precipitation_mm"],
        "rainy_days": climate["rainy_days"],
        "month_sin": sin(2 * pi * month_num / 12),
        "month_cos": cos(2 * pi * month_num / 12),
    }
    feature_frame = pd.DataFrame([features], columns=bundle["feature_columns"])
    # โมเดลคืนจำนวนผู้เข้าชมรายเดือน จึงแปลงเป็นค่าเฉลี่ยรายวันก่อนปรับตามวัน
    monthly_prediction = float(bundle["estimator"].predict(feature_frame)[0])
    if not isfinite(monthly_prediction):
        raise ValueError(f"โมเดลให้ค่าพยากรณ์ไม่ถูกต้องสำหรับ {park_name}")
    monthly_visitors = max(0, monthly_prediction)
    days_in_month = calendar.monthrange(travel_date.year, month_num)[1]
    # คำนวณ baseline เฉลี่ยของทุกวันในเดือน เพื่อเทียบวันที่เลือกกับวันทั่วไปของเดือน
    typical_daily_visitors = sum(
        park["baseline"][_day_bucket(date(travel_date.year, month_num, day))[1]]
        for day in range(1, days_in_month + 1)
    ) / days_in_month
    # ปรับค่าเฉลี่ยรายวันให้สะท้อน baseline ของประเภทวันที่ผู้ใช้เลือก
    day_adjustment = park["baseline"][day_index] / typical_daily_visitors
    visitors = round(monthly_visitors / days_in_month * day_adjustment)

    # ใช้สัดส่วนผู้เข้าชมต่อความจุเป็นเกณฑ์จัดระดับความหนาแน่น
    ratio = visitors / park["capacity"]
    level = "สูงมาก" if ratio >= 1 else "สูง" if ratio >= 0.8 else "ปานกลาง" if ratio >= 0.4 else "ต่ำ"
    return visitors, ratio, level, bundle["selected_model"]


# เส้นทางประมาณสำรอง: โมเดลที่ฝึกแล้ว -> สถิติอุทยาน -> baseline ตามฤดูกาล
def _estimate(park, travel_date, day_index, park_name=None):
    """เลือกแหล่งประมาณตามลำดับโมเดล, สถิติย้อนหลัง, baseline ตามฤดูกาล"""
    if park_name:
        # ใช้โมเดลที่ฝึกแล้วก่อน หากข้อมูลฟีเจอร์ไม่ครบจึงพิจารณาแหล่งอื่น
        historical_estimate = _historical_model_estimate(
            park_name, park, travel_date, day_index
        )
        if historical_estimate is not None:
            return historical_estimate

        if park_name not in STATIC_PARK_NAMES:
            # อุทยานที่ไม่มี baseline เฉพาะใช้ค่าเฉลี่ยรายวันจากสถิติ 3 ปีงบประมาณล่าสุด
            monthly_records = [
                (fiscal_year, visitors)
                for fiscal_year, month, visitors in VISITOR_HISTORY.get(park_name, [])
                if month == travel_date.month and visitors >= 0
            ]
            if monthly_records:
                recent_records = sorted(monthly_records)[-3:]
                daily_visitors = [
                    visitors / calendar.monthrange(
                        fiscal_year - 543 - (travel_date.month >= 10),
                        travel_date.month,
                    )[1]
                    for fiscal_year, visitors in recent_records
                ]
                visitors = round(sum(daily_visitors) / len(daily_visitors))
                ratio = visitors / park["capacity"]
                level = (
                    "สูงมาก" if ratio >= 1
                    else "สูง" if ratio >= 0.8
                    else "ปานกลาง" if ratio >= 0.4
                    else "ต่ำ"
                )
                return visitors, ratio, level, None

    # เมื่อไม่มีโมเดลหรือสถิติรายเดือน ใช้ baseline ตามประเภทวันและปรับตามฤดูกาล
    season_factor = 1.4 if travel_date.month in park["peak"] else 0.55 if travel_date.month in (5, 6, 7, 8, 9) else 0.9
    visitors = round(park["baseline"][day_index] * season_factor)
    ratio = visitors / park["capacity"]

    if ratio >= 1:
        level = "สูงมาก"
    elif ratio >= 0.8:
        level = "สูง"
    elif ratio >= 0.4:
        level = "ปานกลาง"
    else:
        level = "ต่ำ"

    return visitors, ratio, level, None


def _distance_km(first, second):
    """ใช้สูตร Haversine หาระยะทางเส้นตรงระหว่างพิกัดละติจูด/ลองจิจูด"""
    lat1, lat2 = radians(first["lat"]), radians(second["lat"])
    dlat = lat2 - lat1
    dlon = radians(second["lon"] - first["lon"])
    haversine = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 6371 * 2 * asin(sqrt(haversine))


def _cosine_similarity(first, second):
    """เปรียบเทียบเวกเตอร์ vibe ด้วย cosine similarity และคืนศูนย์เมื่อไม่มีข้อมูล"""
    dot = sum(a * b for a, b in zip(first, second))
    norm_first = sqrt(sum(value * value for value in first))
    norm_second = sqrt(sum(value * value for value in second))
    if not norm_first or not norm_second:
        return 0.0
    return dot / (norm_first * norm_second)

#การแนะนำทางเลือก
#_hidden_gems คัดทางเลือกจากระยะทาง ความคล้ายของสถานที่ และความหนาแน่น #ส่วนการแจ้งเตือนเกิดเมื่อสัดส่วนผู้เข้าชม เกิน 80% ของค่าความจุหรือค่าอ้างอิง
def _hidden_gems(source_name, source, travel_date):
    """คัดอุทยาน Hidden ที่อยู่ในระยะ 350 กม. คล้ายอย่างน้อย 70% และใช้ความจุต่ำกว่า 70%"""
    candidates = []
    _, day_index = _day_bucket(travel_date)
    for name, park in PARKS.items():
        if name == source_name or not park["hidden"]:
            continue

        distance = _distance_km(source, park)
        similarity = _cosine_similarity(source["vibe"], park["vibe"])
        # ตัดตัวเลือกที่ไกลเกินไปหรือมีลักษณะต่างจากอุทยานต้นทางเกินเกณฑ์
        if distance > 350 or similarity < 0.7:
            continue

        visitors, ratio, _, _ = _estimate(park, travel_date, day_index, name)
        # ตัวเลือกต้องมีผู้เข้าชมคาดการณ์ต่ำกว่า 70% ของความจุ
        if ratio >= 0.7:
            continue

        candidates.append({
            "name": name,
            "province": park["province"],
            "distance_km": round(distance),
            "vibe_similarity_percent": round(similarity * 100),
            "estimated_visitors_per_day": visitors,
            "carrying_capacity": park["capacity"],
            "capacity_is_official": park["official_capacity"],
            "capacity_ratio_percent": round(ratio * 100),
            "scenic_highlights": park["scenery"],
            "local_impact": park["impact"],
        })

    # เรียงจากความคล้ายมากไปน้อย ใช้ระยะใกล้เป็นตัวตัดสิน และแสดงไม่เกิน 3 แห่ง
    return sorted(candidates, key=lambda item: (-item["vibe_similarity_percent"], item["distance_km"]))[:3]


# จุดเข้าหลักของโมดูล: ตรวจอินพุต พยากรณ์ จัดระดับ และประกอบผลลัพธ์
# รับชื่ออุทยานและวันที่ แล้วพยายามใช้โมเดลก่อน โดยนำ Lag-12 และค่าเฉลี่ยสภาพอากาศย้อนหลังของเดือนนั้นเข้าโมเดล เมื่อได้ยอดรายเดือนแล้วจึงแปลงเป็นยอดรายวัน และปรับตามประเภทวัน
def forecast_for_park(park_name, iso_date):
    """ตรวจอุทยาน/วันที่ แล้วประกอบผลความหนาแน่น แหล่งประมาณ และ Hidden Gem"""
    if not isinstance(park_name, str) or not park_name.strip():
        raise ValueError("กรุณาระบุชื่ออุทยาน")
    try:
        travel_date = date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        raise ValueError("วันที่ไม่ถูกต้อง กรุณาเลือกวันที่เดินทาง") from None

    # ใช้ชื่อหลักเพื่อรองรับ alias และรูปแบบชื่อจากแหล่งข้อมูลที่แตกต่างกัน
    source_name = park_name.strip()
    source_name = canonical_park_name(source_name)
    park = PARKS.get(source_name)
    # อุทยานต้องมีโปรไฟล์หรือสถิติย้อนหลังจึงจะรองรับการประมาณได้
    if not park or (
        source_name not in STATIC_PARK_NAMES
        and not VISITOR_HISTORY.get(source_name)
    ):
        return {"supported": False}
    if source_name not in STATIC_PARK_NAMES and not any(
        month == travel_date.month
        for _, month, _ in VISITOR_HISTORY[source_name]
    ):
        # มีข้อมูลอุทยานแต่ไม่มีข้อมูลในเดือนเป้าหมาย จึงไม่สร้างค่าประมาณแทนข้อมูลที่ขาด
        return {"supported": False, "reason": "no_monthly_history"}

    # เลือก baseline ตามประเภทวัน แล้วสร้างค่าประมาณสำหรับวันที่ร้องขอ
    day_type, day_index = _day_bucket(travel_date)
    visitors, ratio, level, model_name = _estimate(
        park, travel_date, day_index, source_name
    )
    capacity_comparison_label = (
        "ค่าอ้างอิงจากสถิติย้อนหลัง"
        if source_name not in STATIC_PARK_NAMES
        else "ขีดความสามารถ"
    )
    # แจ้งเตือนเฉพาะเมื่อสัดส่วนเกิน 80% (เท่ากับ 80% พอดียังไม่แจ้ง)
    threshold = 0.8
    triggered = ratio > threshold
    alternatives = _hidden_gems(source_name, park, travel_date)
    recommendations = alternatives if triggered else []

    if not triggered:
        message = f"ความหนาแน่นยังไม่ถึงเกณฑ์แจ้งเตือน 80% ของ{capacity_comparison_label}"
    elif recommendations:
        message = f"คาดว่ามีผู้เข้าชมเกิน 80% ของ{capacity_comparison_label} พบทางเลือกใกล้เคียงที่ผ่านเกณฑ์ความหนาแน่น"
    else:
        message = f"คาดว่ามีผู้เข้าชมเกิน 80% ของ{capacity_comparison_label} แต่ยังไม่พบ Hidden Gem ใกล้เคียงที่ผ่านเกณฑ์ทุกข้อ"

    # ระบุขั้นและแหล่งที่มาของผล เพื่อแยกโมเดลจริงออกจากค่าประมาณได้
    if model_name:
        model_stage = "trained"
        model_algorithm = model_name
        model_note = (
            "โมเดลผู้เข้าชมใช้สถิติย้อนหลัง; พยากรณ์อากาศรายวันดึงจากกรมอุตุนิยมวิทยาแยกต่างหาก"
        )
    elif source_name not in STATIC_PARK_NAMES:
        model_stage = "historical"
        model_algorithm = "recent monthly visitor-statistics average"
        model_note = (
            "ประมาณจากสถิติผู้เข้าชมรายเดือนล่าสุดไม่เกิน 3 ปีงบประมาณ; "
            "ค่าความจุเป็นค่าอ้างอิงจากค่าเฉลี่ยรายวันสูงสุด ไม่ใช่ขีดความสามารถทางการ"
        )
    else:
        model_stage = "prototype"
        model_algorithm = "seasonal attendance baseline"
        model_note = "ยังไม่มีโมเดลผู้เข้าชมสำหรับอุทยาน/ช่วงเวลานี้ จึงใช้ค่าประมาณผู้เข้าชมตามฤดูกาล"

    # สรุปข้อมูลโมเดล และแนบผลประเมินเมื่อใช้โมเดลที่ฝึกแล้ว
    model_info = {
        "stage": model_stage,
        "algorithm": model_algorithm,
        "planned_models": ["Random Forest Regressor", "XGBoost Regressor"],
        "trained": model_name is not None,
        "note": model_note,
    }
    if model_name:
        bundle = _load_model_bundle()
        model_info["training_period"] = bundle["training_period"]
        model_info["evaluation"] = bundle["metrics"].get(model_name, {})

    # จัดรูปข้อมูลเป็น payload เดียวสำหรับ API และหน้าเว็บ
    return {
        "supported": True,
        "park": {"name": source_name, "province": park["province"]},
        "date": travel_date.isoformat(),
        "day_type": day_type,
        "crowd": {
            "estimated_visitors_per_day": visitors,
            "carrying_capacity": park["capacity"],
            "capacity_is_official": park["official_capacity"],
            "capacity_comparison_label": capacity_comparison_label,
            "capacity_basis": park.get(
                "capacity_basis",
                "ข้อมูลขีดความสามารถในชุดข้อมูล" if park["official_capacity"] else "ค่าประมาณต้นแบบ",
            ),
            "capacity_ratio_percent": round(ratio * 100),
            "level": level,
            "estimate_source": (
                "สถิติผู้เข้าชมรายเดือนล่าสุดไม่เกิน 3 ปีงบประมาณ"
                if source_name not in STATIC_PARK_NAMES and not model_name
                else "แบบจำลองพยากรณ์" if model_name
                else "ค่าประมาณผู้เข้าชมตามฤดูกาล"
            ),
        },
        "hidden_radar": {
            "triggered": triggered,
            "trigger_threshold_percent": 80,
            "candidate_max_capacity_percent": 70,
            "message": message,
            "candidates": recommendations,
        },
        "historical_lags": _historical_lags(source_name, travel_date),
        "alternatives": alternatives,
        "model_info": model_info,
    }


def rank_parks_for_months(month_years, limit=5):
    """จัดอันดับอุทยานตามค่าเฉลี่ยความหนาแน่นที่คาดการณ์ในเดือนที่ระบุ"""
    date_ranges = []
    for year, month in month_years:
        year = int(year)
        month = int(month)
        if not 1 <= month <= 12:
            raise ValueError("เดือนต้องอยู่ระหว่าง 1 ถึง 12")
        days_in_month = calendar.monthrange(year, month)[1]
        date_ranges.append((date(year, month, 1), date(year, month, days_in_month)))
    return rank_parks_for_date_ranges(date_ranges, limit=limit)


def rank_parks_for_date_ranges(date_ranges, limit=5):
    """จัดอันดับอุทยานจากค่าเฉลี่ยพยากรณ์ตลอดช่วงวันที่กำหนด"""
    monthly_day_counts = {}
    for start_date, end_date in date_ranges:
        if start_date > end_date:
            raise ValueError("วันเริ่มต้นต้องไม่อยู่หลังวันสิ้นสุด")
        current_date = start_date
        while current_date <= end_date:
            month_key = (current_date.year, current_date.month)
            if month_key not in monthly_day_counts:
                monthly_day_counts[month_key] = [0, 0, 0]
            _, day_index = _day_bucket(current_date)
            monthly_day_counts[month_key][day_index] += 1
            current_date += timedelta(days=1)
    if not monthly_day_counts:
        return []

    total_days = sum(sum(counts) for counts in monthly_day_counts.values())
    rankings = []
    for park_name, park in PARKS.items():
        history = VISITOR_HISTORY.get(park_name, [])
        if park_name not in STATIC_PARK_NAMES:
            available_months = {month for _, month, _ in history}
            if not history or any(
                month not in available_months for _, month in monthly_day_counts
            ):
                continue

        weighted_visitors = 0
        sources = set()
        for (year, month), day_type_counts in monthly_day_counts.items():
            month_start = date(year, month, 1)
            for day_index, day_count in enumerate(day_type_counts):
                if not day_count:
                    continue
                visitors, _, _, model_name = _estimate(
                    park, month_start, day_index, park_name
                )
                weighted_visitors += visitors * day_count
                if model_name:
                    sources.add("trained")
                elif park_name not in STATIC_PARK_NAMES:
                    sources.add("historical")
                else:
                    sources.add("seasonal")

        average_visitors = round(weighted_visitors / total_days)
        capacity_percent = round(
            weighted_visitors / total_days / park["capacity"] * 100
        )
        if sources == {"trained"}:
            estimate_source = "แบบจำลองพยากรณ์"
        elif sources == {"historical"}:
            estimate_source = "สถิติผู้เข้าชมย้อนหลัง"
        elif sources == {"seasonal"}:
            estimate_source = "ค่าประมาณตามฤดูกาล"
        else:
            estimate_source = "ข้อมูลแบบผสมจากโมเดลและค่าประมาณ"

        rankings.append({
            "park": park_name,
            "province": park["province"],
            "estimated_visitors_per_day": average_visitors,
            "capacity_ratio_percent": capacity_percent,
            "carrying_capacity": park["capacity"],
            "capacity_is_official": park["official_capacity"],
            "estimate_source": estimate_source,
        })

    return sorted(
        rankings,
        key=lambda item: (
            item["capacity_ratio_percent"],
            item["estimated_visitors_per_day"],
        ),
    )[:limit]
