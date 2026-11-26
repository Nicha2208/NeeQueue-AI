// รวมตัวช่วยเรียก API AI/แชต และตรวจรูปแบบผลตอบก่อนส่งกลับให้ UI

// ส่งคำขอไปยัง API ฝั่ง AI แบบธรรมดา
// ส่งประวัติข้อความไปยัง endpoint AI สำหรับคำแนะนำแบบครั้งเดียว
async function callAI(messages) {
  return requestText("/api/ai", messages);
}

// ส่งคำขอไปยัง API ฝั่งแชตที่รักษาบริบทสนทนา
// ส่งประวัติการสนทนาไปยัง endpoint แชตที่รองรับบริบทต่อเนื่อง
async function callChat(messages, selectedPark, selectedDate) {
  return requestText(
    "/api/chat",
    messages,
    { selected_park: selectedPark, selected_date: selectedDate },
    true
  );
}

// ส่ง JSON ไปยัง endpoint กลาง ตรวจ error และคืนข้อความหรือ metadata ตามผู้เรียก
async function requestText(endpoint, messages, context = {}, includeMetadata = false) {
  // ส่งโมเดล ขีดจำกัดจำนวน token และรายการข้อความไปยังเซิร์ฟเวอร์
  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: MODEL, max_tokens: 1000, messages, ...context })
  });

  // แปลง response body ให้เป็นข้อมูล JSON
  const data = await res.json();
  // แจ้งข้อผิดพลาดจากเซิร์ฟเวอร์เมื่อสถานะ HTTP ไม่สำเร็จ
  if (!res.ok) {
    throw new Error(data.error || "AI request failed");
  }

  // ป้องกันกรณีผู้ให้บริการ AI ส่งข้อความว่างกลับมา
  if (typeof data.text !== "string" || !data.text) {
    throw new Error("AI provider returned an empty response");
  }
  return includeMetadata
    ? { text: data.text, suggestions: Array.isArray(data.suggestions) ? data.suggestions : [] }
    : data.text;
}

// ---------------------------------------------------------------
// วันที่ & ประเภทวัน — คำนวณอัตโนมัติจากปฏิทินจริงของวันที่ที่เลือก
// (ไม่ให้ผู้ใช้เลือกเอง เพื่อให้ตรงกับปีจริงเสมอ)
// ---------------------------------------------------------------
