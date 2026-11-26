"""Combine yearly national-park visitor workbooks into one CSV.

สคริปต์นี้ปรับตาราง Excel รายปีให้มีหัวคอลัมน์มาตรฐาน แล้วรวมเป็น CSV
สำหรับขั้นตอนสร้างข้อมูลฝึกโมเดลใน train_model.py

Install the optional Excel dependencies with:
    python -m pip install pandas openpyxl
"""

# ใช้ argparse เพื่อรับพารามิเตอร์จากบรรทัดคำสั่งของผู้ใช้
import argparse
# ใช้ os เพื่อสร้างและจัดการเส้นทางโฟลเดอร์/ไฟล์แบบอิสระจากระบบปฏิบัติการ
import os
# ใช้ sys เพื่อแสดงข้อความใน stdout/stderr และกำหนดรหัสจบการทำงาน
import sys


# ตั้งค่าการเข้ารหัสข้อความให้รองรับภาษาไทยในหน้าต่างคำสั่งทั้งช่องทางแสดงผลปกติและข้อผิดพลาด
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")


# ระบุโฟลเดอร์หลักและโฟลเดอร์เก็บไฟล์ต้นฉบับ/ผลลัพธ์
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data", "raw")
PROCESSED_DIR = os.path.join(ROOT, "data", "processed")
# เก็บคู่ปีงบประมาณและชื่อไฟล์ Excel ที่ต้องอ่าน
FILE_INFO = (
    ("2564", "รวม นทท2564.xlsx"),
    ("2565", "รวมนทท2565.xlsx"),
    ("2566", "รวมนทท2566.xlsx"),
    ("2567", "รวมนทท2567.xlsx"),
    ("2568", "รวมนทท2568.xlsx"),
    ("2569", "รวมนทท2569.xlsx"),
)
# กำหนดลำดับเดือนของปีงบประมาณตามงวดต.ค.-ก.ย.
MONTHS_ORDER = (
    "ต.ค.",
    "พ.ย.",
    "ธ.ค.",
    "ม.ค.",
    "ก.พ.",
    "มี.ค.",
    "เม.ย.",
    "พ.ค.",
    "มิ.ย.",
    "ก.ค.",
    "ส.ค.",
    "ก.ย.",
)
# กำหนดชื่อคอลัมน์เป้าหมายสำหรับตารางข้อมูลนักท่องเที่ยว
COLUMNS = ("ลำดับ", "อุทยานแห่งชาติ", *MONTHS_ORDER, "รวมทั้งปี")


# อ่านและปรับรูปตารางข้อมูลในไฟล์ Excel หนึ่งไฟล์ให้พร้อมนำไปรวมกัน
def read_year_file(pd, file_path, year):
    """อ่านชีตสถิติของปีหนึ่งปี แล้วแปลงหัวคอลัมน์ให้เป็นรูปแบบมาตรฐาน"""
    try:
        # เปิดไฟล์ Excel พร้อมเลือกชีตที่บันทึกข้อมูลรวมสถิตินักท่องเที่ยว
        with pd.ExcelFile(file_path) as workbook:
            sheet_name = (
                "รวมนทท"
                if "รวมนทท" in workbook.sheet_names
                else next(
                    (name for name in workbook.sheet_names if "รวมนทท" in name),
                    workbook.sheet_names[0],
                )
            )
            raw = pd.read_excel(workbook, sheet_name=sheet_name, header=None)
    except ImportError as error:
        # แจ้งสาเหตุเมื่อยังไม่มีไลบรารี pandas/openpyxl
        raise RuntimeError(
            "ยังไม่ได้ติดตั้ง pandas/openpyxl กรุณารัน: "
            "python -m pip install pandas openpyxl"
        ) from error
    # ตัวแปรนี้จะเก็บเลขแถวที่เป็นหัวตาราง
    header_index = None

    # ค้นหาแถวหัวตารางจากคำว่า "ลำดับที่" หรือ "อุทยานแห่งชาติ"
    for index, row in raw.iterrows():
        cells = {str(value).strip() for value in row.values}
        if "ลำดับที่" in cells or "อุทยานแห่งชาติ" in cells:
            header_index = index
            break

    if header_index is None:
        raise ValueError(f"ไม่พบแถวหัวตารางในไฟล์ {os.path.basename(file_path)}")

    # ข้ามแถวหัวและดึงเฉพาะข้อมูลจริงต่อจากแถวหัวตาราง
    data_rows = raw.iloc[header_index + 2 :].copy()
    if data_rows.shape[1] < len(COLUMNS):
        raise ValueError(
            f"ไฟล์ {os.path.basename(file_path)} มี {data_rows.shape[1]} คอลัมน์ "
            f"แต่ต้องมีอย่างน้อย {len(COLUMNS)} คอลัมน์"
        )

    data_rows = data_rows.iloc[:, : len(COLUMNS)]
    data_rows.columns = COLUMNS
    data_rows = data_rows.dropna(how="all")
    data_rows = data_rows[data_rows["อุทยานแห่งชาติ"].notna()].copy()
    data_rows["ปีงบประมาณ"] = int(year)
    return data_rows


def import_tourism_stats(data_dir, output_path):
    """รวมไฟล์ Excel ที่พบทั้งหมดและบันทึกข้อมูลรวมเป็น CSV"""
    available_files = [
        (year, os.path.join(data_dir, filename))
        for year, filename in FILE_INFO
        if os.path.isfile(os.path.join(data_dir, filename))
    ]
    missing_files = [
        filename
        for _, filename in FILE_INFO
        if not os.path.isfile(os.path.join(data_dir, filename))
    ]
    for filename in missing_files:
        print(f"ไม่พบไฟล์: {os.path.join(data_dir, filename)}", file=sys.stderr)

    if not available_files:
        raise FileNotFoundError(
            f"ไม่พบไฟล์ Excel สำหรับนำเข้าใน {data_dir}; "
            "กรุณาวางไฟล์ปี 2564–2569 ในโฟลเดอร์นี้"
        )

    try:
        import pandas as pd
    except ImportError as error:
        raise RuntimeError(
            "ยังไม่ได้ติดตั้ง pandas/openpyxl กรุณารัน: "
            "python -m pip install pandas openpyxl"
        ) from error

    yearly_frames = []
    for year, file_path in available_files:
        print(f"กำลังอ่านไฟล์: {os.path.basename(file_path)}...")
        yearly_frames.append(read_year_file(pd, file_path, year))

    master = pd.concat(yearly_frames, ignore_index=True)
    output_directory = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_directory, exist_ok=True)
    master.to_csv(output_path, index=False, encoding="utf-8-sig")
    return len(master), len(available_files), len(missing_files)


def main():
    """อ่านอาร์กิวเมนต์ CLI เรียกตัวนำเข้า และรายงานผลหรือข้อผิดพลาด"""
    parser = argparse.ArgumentParser(
        description="รวมสถิตินักท่องเที่ยวอุทยานแห่งชาติจากไฟล์ Excel ปีงบประมาณ 2564–2569"
    )
    parser.add_argument(
        "--data-dir",
        default=DATA_DIR,
        help="โฟลเดอร์ที่เก็บไฟล์ Excel (ค่าเริ่มต้น: สถิตินักท่องเที่ยวปี64-69 ในโปรเจกต์)",
    )
    parser.add_argument(
        "--output",
        default=os.path.join(PROCESSED_DIR, "tourism_stats.csv"),
        help="ตำแหน่งไฟล์ CSV ผลลัพธ์",
    )
    args = parser.parse_args()

    try:
        row_count, imported_count, missing_count = import_tourism_stats(
            args.data_dir, args.output
        )
    except (FileNotFoundError, RuntimeError, ValueError, OSError) as error:
        print(f"นำเข้าข้อมูลไม่สำเร็จ: {error}", file=sys.stderr)
        return 1

    print(f"รวมข้อมูลสำเร็จ: {row_count} แถว จาก {imported_count} ไฟล์")
    if missing_count:
        print(f"หมายเหตุ: ข้ามไฟล์ที่ไม่พบ {missing_count} ไฟล์")
    print(f"บันทึกผลลัพธ์ที่: {args.output}")
    return 0


# เรียก CLI เฉพาะเมื่อเปิดไฟล์นี้โดยตรง ไม่เรียกซ้ำเมื่อนำเข้าเป็นโมดูล
if __name__ == "__main__":
    raise SystemExit(main())
