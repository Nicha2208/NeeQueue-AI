// ฟังก์ชันวันที่ที่หน้าเว็บใช้ร่วมกัน: แปลงวันที่ไทยและจัดประเภทวันเดินทาง

// เก็บชื่อเดือนเป็นอักษรไทยสำหรับแปลงเลขเดือนเป็นข้อความ
const THAI_MONTHS = ["มกราคม","กุมภาพันธ์","มีนาคม","เมษายน","พฤษภาคม","มิถุนายน",
  "กรกฎาคม","สิงหาคม","กันยายน","ตุลาคม","พฤศจิกายน","ธันวาคม"];

// เก็บวันหยุดนักขัตฤกษ์ไทยที่ตรงวันที่แน่นอนทุกปี
const FIXED_HOLIDAYS = new Set([
  "1-1","4-6","4-13","4-14","4-15","5-1","5-4",
  "7-28","8-12","10-13","10-23","12-5","12-10","12-31"
]);

function parseDateInput(isoDate) {
  // แยกปี เดือน และวันจากค่า ISO ที่ <input type="date"> ส่งมา
  const [y, m, d] = isoDate.split("-").map(Number);
  // สร้างวันที่โดยแปลงเดือนจากรูปแบบเริ่มที่ 0 เป็นรูปแบบปฏิทินจริงเริ่มที่ 1
  return new Date(y, m - 1, d);
}

// แปลงวันที่ ISO เป็นข้อความภาษาไทยพร้อมพุทธศักราช
// แสดงวันที่ในรูปแบบไทยและแปลงปีคริสต์ศักราชเป็นพุทธศักราช
function formatThaiDate(isoDate) {
  const d = parseDateInput(isoDate);
  const buddhistYear = d.getFullYear() + 543;
  return `${d.getDate()} ${THAI_MONTHS[d.getMonth()]} ${buddhistYear}`;
}

// ตรวจประเภทวันจากวันหยุด วันเสาร์-อาทิตย์ และวันธรรมดา
// ระบุวันหยุดประจำปีหรือวันสุดสัปดาห์เพื่อแสดงประเภทวันเดินทาง
function getDayType(isoDate) {
  const d = parseDateInput(isoDate);
  const key = `${d.getMonth() + 1}-${d.getDate()}`;
  const dow = d.getDay(); // 0 = อาทิตย์, 6 = เสาร์
  if (FIXED_HOLIDAYS.has(key)) return "วันนักขัตฤกษ์";
  if (dow === 0 || dow === 6) return "เสาร์-อาทิตย์";
  return "วันธรรมดา";
}

// อัปเดตป้ายแสดงประเภทวันที่หน้าจอตาม prefix ของ widget
// เขียนประเภทวันที่คำนวณได้ลงในช่องคำใบ้ของ widget ที่ระบุ
function updateDayType(prefix) {
  const dateEl = document.getElementById(`${prefix}-date`);
  const hintEl = document.getElementById(`${prefix}-daytype-hint`);
  if (!dateEl.value) { hintEl.innerHTML = ""; return; }
  const type = getDayType(dateEl.value);
  hintEl.innerHTML = `ประเภทวัน (ตรวจจับอัตโนมัติ): <span class="pill">${type}</span>`;
}

// ---------------------------------------------------------------
// ซิงก์ข้อมูลจากหน้า "พยากรณ์ความหนาแน่น" (Widget 1) มาให้ Widget 2 ใช้
// ผู้ใช้ไม่ต้องพิมพ์อุทยาน/วันที่ซ้ำอีกรอบ
// ---------------------------------------------------------------
