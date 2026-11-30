// จัดการ UI ของแผนที่ด้านข้าง: สลับแท็บ พยากรณ์ แนะนำ และบทสนทนา

let w2LastAutoKey = null;
let pendingParkForecast = false;

// จัดการกรณีเปิดพยากรณ์จากหมุดก่อนเลือกวันที่ โดยแจ้งผู้ใช้และรอวันที่
function showParkForecast() {
  switchTab(1);

  const dateInput = document.getElementById("w1-date");
  const warn = document.getElementById("w1-warn");
  if (!dateInput.value) {
    pendingParkForecast = true;
    warn.textContent = "เลือกวันที่เดินทางเพื่อดูสภาพอากาศและความหนาแน่น";
    warn.style.display = "block";
    dateInput.focus();
    return;
  }

  pendingParkForecast = false;
  runWidget1();
}

// ซิงก์อุทยานและวันที่จาก Widget 1 ไปยังวันที่อ้างอิงของหน้าแนะนำ
function syncFromWidget1() {
  const park = document.getElementById("w1-park").value.trim();
  const rawDate = document.getElementById("w1-date").value;
  const summaryEl = document.getElementById("w2-ref-summary");
  const recommendDateEl = document.getElementById("recommend-date");

  if (recommendDateEl) {
    recommendDateEl.textContent = rawDate
      ? `อ้างอิงวันเดินทาง: ${formatThaiDate(rawDate)}`
      : "อ้างอิงวันเดินทาง: ยังไม่ได้เลือก";
  }

  if (!summaryEl) return;
  if (!rawDate) {
    summaryEl.innerHTML = `ยังไม่ได้กรอกข้อมูล — กรุณากรอกในหน้า "พยากรณ์ความหนาแน่น" ก่อน`;
    return;
  }
  const date = formatThaiDate(rawDate);
  const daytype = getDayType(rawDate);
  summaryEl.innerHTML =
    `<span class="label">อ้างอิงจากหน้าพยากรณ์ความหนาแน่น</span>` +
    `อุทยาน: <strong>${park || "(ไม่ระบุ)"}</strong> · วันที่: <strong>${date}</strong> · <span class="pill">${daytype}</span>`;
}

// เมื่อสลับมาแท็บ Smart Recommender และมีข้อมูลจาก Widget 1 แล้ว ให้แสดงผลทันทีโดยไม่ต้องกดซ้ำ
function maybeAutoRunWidget2() {
  const rawDate = document.getElementById("w1-date").value;
  const park = document.getElementById("w1-park").value.trim();
  if (!rawDate) return;
  const key = `${park}|${rawDate}`;
  if (w2LastAutoKey === key) return; // เคยแสดงผลของชุดข้อมูลนี้ไปแล้ว
  w2LastAutoKey = key;
  runWidget2();
}

// แปลง Markdown เฉพาะรูปแบบที่ระบบใช้ (ตาราง ตัวหนา หัวข้อ และย่อหน้า) เป็น HTML
function renderResult(md) {
  // Escape อักขระ HTML ก่อนสร้าง markup เพื่อไม่ให้ข้อความจาก AI ถูกตีความเป็นแท็ก
  const esc = s => s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  const lines = md.split("\n");
  let html = "";
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("|")) {
      let tableLines = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        tableLines.push(lines[i]);
        i++;
      }
      const rows = tableLines
        .filter(l => !/^\|[\s\-:|]+\|$/.test(l.trim()))
        .map(l => l.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim()));
      if (rows.length) {
        html += "<table>";
        rows.forEach((r, idx) => {
          const tag = idx === 0 ? "th" : "td";
          html += "<tr>" + r.map(c => `<${tag}>${esc(c)}</${tag}>`).join("") + "</tr>";
        });
        html += "</table>";
      }
    } else {
      let para = [];
      while (i < lines.length && !lines[i].trim().startsWith("|")) {
        para.push(lines[i]);
        i++;
      }
      const text = para.join("\n").trim();
      if (text) {
        text.split(/\n{2,}/).forEach(block => {
          const trimmed = block.trim();
          if (!trimmed) return;
          if (/^-{3,}$/.test(trimmed)) {
            html += "<hr>";
            return;
          }
          const headingMatch = trimmed.match(/^#{1,6}\s+(.*)$/);
          if (headingMatch) {
            const bolded = esc(headingMatch[1]).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
            html += `<p class="result-heading">${bolded}</p>`;
            return;
          }
          const bolded = esc(trimmed).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
          html += `<p>${bolded.replace(/\n/g, "<br>")}</p>`;
        });
      }
    }
  }
  return html;
}

// ---------------------------------------------------------------
// Tabs
// ---------------------------------------------------------------
// สลับคลาส active ระหว่างแท็บ เมนู และแผงเนื้อหาที่เลือก
function switchTab(n) {
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".chat-panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".tabbar .tab").forEach(t => t.classList.remove("active"));
  document.getElementById(n === 3 ? "panel-3" : `panel-${n}`).classList.add("active");
  document.querySelector(`.tab[data-tab="${n}"]`).classList.add("active");
}

// สร้างการ์ดพยากรณ์ที่มีทั้งข้อมูลอากาศ ความหนาแน่น และรายการทางเลือก
// forecast: ข้อมูลพยากรณ์อุทยานที่ได้จาก API
// forecast.park: ข้อมูลอุทยาน (name, province)
// forecast.date: วันที่พยากรณ์
// forecast.day_type: ประเภทวัน (เช่น วันธรรมดา วันหยุด)
// forecast.travel_weather: ข้อมูลพยากรณ์อากาศจริง (condition, temperature_min_c, temperature_max_c, rain_probability_percent, rainfall_mm, wind_speed_kmh, source, forecast_area, updated_at)
// forecast.travel_weather_error: ข้อความแสดงข้อผิดพลาดเมื่อไม่สามารถดึงพยากรณ์อากาศได้
function renderForecastResult(forecast) {
  const resultEl = document.getElementById("w1-result");
  // ใช้ textContent สำหรับข้อความและ DOM API เพื่อไม่แทรกค่าพยากรณ์เป็น HTML โดยตรง
  const makeElement = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text) element.textContent = text;
    return element;
  };

  resultEl.replaceChildren();
  resultEl.classList.add("forecast-result");

  const heading = makeElement("div", "forecast-title");
  heading.append(
    makeElement("span", "section-kicker", "NEEQUEUE AI FORECAST"),
    makeElement("strong", "", `${forecast.park.name} · ${forecast.park.province}`),
    makeElement("span", "forecast-date", `${formatThaiDate(forecast.date)} · ${forecast.day_type}`)
  );
  resultEl.append(heading);

  // แสดงพยากรณ์อากาศจริงจาก API หรือข้อความแจ้งเมื่อไม่มีข้อมูลของวันนั้น
  const weather = makeElement("section", "forecast-block");
  const travelWeather = forecast.travel_weather;
  weather.append(makeElement("h3", "", "🌤️ พยากรณ์อากาศสำหรับวันที่เลือก"));
  if (travelWeather) {
    weather.append(
      makeElement(
        "p",
        "forecast-weather-values",
        `${travelWeather.condition} · ${travelWeather.temperature_min_c}–${travelWeather.temperature_max_c}°C · ${travelWeather.rain_probability_percent !== undefined ? `โอกาสฝน ${travelWeather.rain_probability_percent}%` : `ฝน ${travelWeather.rainfall_mm} มม.`} · ลม ${travelWeather.wind_speed_kmh} กม./ชม.`
      ),
      makeElement(
        "p",
        "forecast-muted",
        `${travelWeather.source}${travelWeather.forecast_area ? ` · พื้นที่ ${travelWeather.forecast_area}` : ""}${travelWeather.updated_at ? ` · ปรับปรุง ${travelWeather.updated_at}` : " · ไม่ระบุเวลาอัปเดต"}`
      )
    );
  } else {
    weather.append(
      makeElement(
        "p",
        "forecast-muted",
        forecast.travel_weather_error || "ไม่มีข้อมูลพยากรณ์จากกรมอุตุนิยมวิทยาสำหรับวันที่เลือก"
      )
    );
  }
  resultEl.append(weather);

  // เลือกสีระดับความหนาแน่นจากสัดส่วนการใช้ความจุ และจำกัดความกว้างแถบไว้ที่ 100%
  const crowd = makeElement("section", "forecast-block");
  const levelClass = forecast.crowd.capacity_ratio_percent > 100
    ? "density-critical"
    : forecast.crowd.capacity_ratio_percent >= 80
      ? "density-high"
      : forecast.crowd.capacity_ratio_percent >= 40
        ? "density-medium"
        : "density-low";
  const crowdHeading = makeElement("div", "forecast-crowd-heading");
  crowdHeading.append(
    makeElement("h3", "", "👥 ความหนาแน่น"),
    makeElement("span", `density-badge ${levelClass}`, forecast.crowd.level)
  );

  const ratio = forecast.crowd.capacity_ratio_percent;
  const capacity = makeElement("div", "capacity-meter");
  capacity.setAttribute("role", "img");
  capacity.setAttribute("aria-label", `ใช้ขีดความสามารถประมาณ ${ratio}%`);
  const meterTrack = makeElement("div", "capacity-track");
  const meterFill = makeElement("span", `capacity-fill ${levelClass}`);
  meterFill.style.width = `${Math.min(ratio, 100)}%`;
  meterTrack.append(meterFill);
  capacity.append(
    meterTrack,
    makeElement("div", "capacity-labels", `ประมาณ ${ratio}% ของ${forecast.crowd.capacity_comparison_label}`)
  );

  crowd.append(
    crowdHeading,
    makeElement("p", "forecast-weather-values", `${forecast.crowd.estimated_visitors_per_day.toLocaleString("th-TH")} คน/วัน`),
    capacity,
    makeElement(
      "p",
      "forecast-muted",
      `${forecast.crowd.estimate_source} · ${forecast.crowd.capacity_basis}: ${forecast.crowd.carrying_capacity.toLocaleString("th-TH")} คน/วัน${forecast.crowd.capacity_is_official ? "" : " (ไม่ใช่ขีดความสามารถทางการ)"}`
    )
  );
  resultEl.append(crowd);

  // แสดงคำเตือนและอุทยานทดแทนเมื่อเข้าเงื่อนไข Hidden Radar
  const radar = makeElement("section", `forecast-radar${forecast.hidden_radar.triggered ? " radar-triggered" : ""}`);
  radar.append(
    makeElement("span", "section-kicker", forecast.hidden_radar.triggered ? "UNSEEN RADAR · ALERT" : "UNSEEN RADAR"),
    makeElement("h3", "", forecast.hidden_radar.triggered ? "กำลังหนาแน่น — เจอทางเลือกใกล้เคียงหรือยัง?" : "ยังไม่เข้าเกณฑ์แจ้งเตือน"),
    makeElement("p", "forecast-muted", forecast.hidden_radar.message)
  );

  if (forecast.hidden_radar.triggered && forecast.hidden_radar.candidates.length) {
    forecast.hidden_radar.candidates.forEach(candidate => {
      const card = makeElement("article", "gem-card");
      card.append(
        makeElement("strong", "gem-name", candidate.name),
        makeElement("span", "gem-location", `${candidate.province} · ห่างประมาณ ${candidate.distance_km} กม.`),
        makeElement("span", "gem-metrics", `บรรยากาศใกล้เคียง ${candidate.vibe_similarity_percent}% · คนประมาณ ${candidate.capacity_ratio_percent}% ของขีดความสามารถ`),
        makeElement("span", "gem-scenery", candidate.scenic_highlights),
        makeElement("span", "gem-impact", `ชุมชน: ${candidate.local_impact}`)
      );
      const chooseButton = makeElement("button", "gem-action", "เลือกอุทยานนี้บนแผนที่ →");
      chooseButton.type = "button";
      chooseButton.disabled = typeof window.focusParkOnMap !== "function";
      chooseButton.addEventListener("click", () => window.focusParkOnMap(candidate.name));
      card.append(chooseButton);
      if (!candidate.capacity_is_official) {
        card.append(makeElement("span", "gem-estimate-note", "ขีดความสามารถของตัวเลือกนี้เป็นค่าประมาณในต้นแบบ"));
      }
      radar.append(card);
    });
  }
  resultEl.append(radar);
  resultEl.style.display = "block";
}

// แสดงเฉพาะพยากรณ์อากาศ เมื่ออุทยานยังไม่มีสถิติสำหรับคำนวณความหนาแน่น
function renderWeatherOnlyResult(forecast) {
  const resultEl = document.getElementById("w1-result");
  const makeElement = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text) element.textContent = text;
    return element;
  };
  const parkName = forecast.requested_park || "อุทยานที่เลือก";
  const date = forecast.date ? formatThaiDate(forecast.date) : "";

  resultEl.replaceChildren();
  resultEl.classList.add("forecast-result");

  const heading = makeElement("div", "forecast-title");
  heading.append(
    makeElement("span", "section-kicker", "NEEQUEUE WEATHER"),
    makeElement("strong", "", parkName),
    makeElement("span", "forecast-date", date)
  );
  resultEl.append(heading);

  const weather = makeElement("section", "forecast-block");
  weather.append(makeElement("h3", "", "🌤️ พยากรณ์อากาศจากกรมอุตุนิยมวิทยา"));
  if (forecast.travel_weather) {
    const travelWeather = forecast.travel_weather;
    weather.append(
      makeElement(
        "p",
        "forecast-weather-values",
        `${travelWeather.condition} · ${travelWeather.temperature_min_c}–${travelWeather.temperature_max_c}°C · ${travelWeather.rain_probability_percent !== undefined ? `โอกาสฝน ${travelWeather.rain_probability_percent}%` : `ฝน ${travelWeather.rainfall_mm} มม.`} · ลม ${travelWeather.wind_speed_kmh} กม./ชม.`
      ),
      makeElement(
        "p",
        "forecast-muted",
        `${travelWeather.source}${travelWeather.forecast_area ? ` · พื้นที่ ${travelWeather.forecast_area}` : ""}${travelWeather.updated_at ? ` · ปรับปรุง ${travelWeather.updated_at}` : " · ไม่ระบุเวลาอัปเดต"}`
      )
    );
  } else {
    weather.append(
      makeElement(
        "p",
        "forecast-muted",
        forecast.travel_weather_error || "ไม่มีข้อมูลพยากรณ์จากกรมอุตุนิยมวิทยาสำหรับวันที่เลือก"
      )
    );
  }
  resultEl.append(
    weather,
    makeElement(
      "p",
      "forecast-muted",
      "อุทยานนี้ยังไม่มีข้อมูลสถิติผู้เข้าชมเพียงพอสำหรับประเมินความหนาแน่น"
    )
  );
  resultEl.style.display = "block";
}

// ---------------------------------------------------------------
// Widget 1
// ---------------------------------------------------------------
// Widget 1 เป็นเส้นทางหลักจากข้อมูลฟอร์ม -> /api/forecast -> การ์ดผลลัพธ์
// ตรวจวันที่ ส่งคำขอพยากรณ์ไปยังเซิร์ฟเวอร์ แล้วแสดงผลตามข้อมูลที่รองรับ
async function runWidget1() {
  const park = document.getElementById("w1-park").value.trim();
  const rawDate = document.getElementById("w1-date").value;
  const warn = document.getElementById("w1-warn");
  const spinner = document.getElementById("w1-spinner");
  const resultEl = document.getElementById("w1-result");
  const btn = document.getElementById("w1-btn");

  warn.style.display = "none";
  resultEl.style.display = "none";
  if (!rawDate) { warn.style.display = "block"; return; }

  const date = formatThaiDate(rawDate);
  const daytype = getDayType(rawDate);

  btn.disabled = true;
  spinner.style.display = "flex";
  try {
    const response = await fetch("/api/forecast", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ park, date: rawDate })
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || "Forecast request failed");
    }

    const forecast = await response.json();
    if (forecast.supported) {
      renderForecastResult(forecast);
    } else {
      renderWeatherOnlyResult(forecast);
    }
  } catch (e) {
    resultEl.textContent = e.message || "เกิดข้อผิดพลาดในการพยากรณ์ กรุณาลองใหม่อีกครั้ง";
    resultEl.style.display = "block";
  } finally {
    spinner.style.display = "none";
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------
// Widget 2
// ---------------------------------------------------------------
// Widget 2 ขออากาศจริงก่อน แล้วส่งบริบทและรายชื่ออุทยานให้ prompt สำหรับคำแนะนำ
// โหลดสภาพอากาศของอุทยานที่เลือกและขอ AI สร้างคำแนะนำทางเลือก
async function runWidget2() {
  const park = document.getElementById("w1-park").value.trim();
  const rawDate = document.getElementById("w1-date").value;
  const warn = document.getElementById("w2-warn");
  const spinner = document.getElementById("w2-spinner");
  const resultEl = document.getElementById("w2-result");
  const btn = document.getElementById("w2-btn");

  warn.style.display = "none";
  resultEl.style.display = "none";
  if (!rawDate) {
    warn.textContent = 'กรุณากรอกวันที่ต้องการเดินทางในหน้า "พยากรณ์ความหนาแน่น" ก่อน';
    warn.style.display = "block";
    return;
  }

  const date = formatThaiDate(rawDate);
  const daytype = getDayType(rawDate);

  btn.disabled = true;
  spinner.style.display = "flex";
  try {
    let travelWeather = null;
    let weatherError = null;
    if (park) {
      try {
        const forecastResponse = await fetch("/api/forecast", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ park, date: rawDate })
        });
        const forecast = await forecastResponse.json();
        if (!forecastResponse.ok) {
          throw new Error(forecast.error || "โหลดพยากรณ์อากาศไม่สำเร็จ");
        }
        travelWeather = forecast.travel_weather;
        weatherError = forecast.travel_weather_error;
      } catch (error) {
        weatherError = error.message || "โหลดพยากรณ์อากาศไม่สำเร็จ";
      }
    } else {
      weatherError = "กรุณาระบุชื่ออุทยานเพื่อดึงพยากรณ์อากาศ";
    }
    const parkNames = await getNationalParkNames();
    const prompt = WIDGET_2_PROMPT(
      park || "(ไม่ระบุ)",
      date,
      daytype,
      parkNames,
      travelWeather,
      weatherError
    );
    const text = await callAI([{ role: "user", content: prompt }]);
    resultEl.innerHTML = renderResult(text);
    resultEl.style.display = "block";
  } catch (e) {
    resultEl.textContent = e.message || "เกิดข้อผิดพลาดในการค้นหาทางเลือก กรุณาลองใหม่อีกครั้ง";
    resultEl.style.display = "block";
  } finally {
    spinner.style.display = "none";
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------
// Widget 3: Chat
// ---------------------------------------------------------------
// Widget 3 เก็บประวัติ ส่งบริบทอุทยาน/วันไป API และแสดงคำตอบกับคำถามแนะนำ
// เก็บข้อความสนทนาตามลำดับเพื่อส่งบริบทให้ endpoint แชต
let chatHistory = [];

// สร้าง bubble สำหรับข้อความและเลื่อนพื้นที่แชตลงไปยังข้อความล่าสุด
function addBubble(role, text) {
  const body = document.getElementById("chat-body");
  const div = document.createElement("div");
  div.className = "bubble " + role;
  div.textContent = text;
  body.appendChild(div);
  const scroll = document.getElementById("chat-scroll");
  scroll.scrollTop = scroll.scrollHeight;
  return div;
}

// แสดงปุ่มคำถามที่ API แนะนำโดยใช้ textContent เพื่อไม่แทรก markup จาก response
function renderChatSuggestions(suggestions) {
  const container = document.querySelector(".chat-suggestions");
  if (!container) return;
  container.replaceChildren();
  suggestions.forEach(prompt => {
    if (typeof prompt !== "string" || !prompt.trim()) return;
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.chatPrompt = prompt;
    button.textContent = prompt;
    button.addEventListener("click", () => sendChat(prompt));
    container.appendChild(button);
  });
}

// ส่งข้อความของผู้ใช้ แสดงสถานะกำลังตอบ และเก็บคำตอบกลับในประวัติสนทนา
async function sendChat(suggestedText) {
  const input = document.getElementById("chat-input");
  const sendBtn = document.getElementById("chat-send-btn");
  const text = (suggestedText || input.value).trim();
  if (!text || sendBtn.disabled) return;
  if (!suggestedText) input.value = "";
  addBubble("user", text);
  chatHistory.push({ role: "user", content: text });

  sendBtn.disabled = true;
  const thinking = addBubble("assistant", "กำลังพิมพ์...");
  try {
    const selectedPark = document.getElementById("w1-park").value.trim();
    const selectedDate = document.getElementById("w1-date").value;
    const reply = await callChat(chatHistory, selectedPark, selectedDate);
    thinking.textContent = reply.text;
    chatHistory.push({ role: "assistant", content: reply.text });
    if (reply.suggestions.length) renderChatSuggestions(reply.suggestions);
  } catch (e) {
    thinking.textContent = e.message || "ขออภัยครับ เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
  } finally {
    sendBtn.disabled = false;
  }
}

// เริ่มต้นแชตด้วยข้อความต้อนรับที่กำหนดไว้ใน prompts.js
addBubble("assistant", WIDGET_3_INITIAL_MESSAGE);

// ผูกปุ่มคำถามตัวอย่างให้ส่งข้อความที่กำหนดไว้โดยไม่ต้องพิมพ์เอง
document.querySelectorAll("[data-chat-prompt]").forEach(button => {
  button.addEventListener("click", () => sendChat(button.dataset.chatPrompt));
});

// กรองรายการอุทยานแนะนำตามภูมิภาคและปรับจำนวนรายการที่แสดง
document.querySelectorAll(".region-chip").forEach(button => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".region-chip").forEach(chip => chip.classList.remove("active"));
    button.classList.add("active");

    const region = button.dataset.region;
    let visibleCount = 0;
    document.querySelectorAll(".recommend-card").forEach(card => {
      const matches = region === "all" || card.dataset.region.split(" ").includes(region);
      card.hidden = !matches;
      if (matches) visibleCount++;
    });
    document.getElementById("recommend-count").textContent =
      visibleCount ? `แสดง ${visibleCount} อุทยานในแนะนำ` : "ไม่พบอุทยานในภูมิภาคนี้";
  });
});

// นำอุทยานจากการ์ดแนะนำไปเลือกใน Widget 1 และขอวันที่หากยังไม่ได้เลือก
document.querySelectorAll(".recommend-action").forEach(button => {
  button.addEventListener("click", () => {
    const park = button.dataset.park;
    document.getElementById("w1-park").value = park;
    syncFromWidget1();
    switchTab(1);
    if (typeof window.focusParkOnMap === "function") {
      window.focusParkOnMap(park);
    }
    if (document.getElementById("w1-date").value) {
      runWidget1();
    } else {
      pendingParkForecast = true;
      document.getElementById("w1-warn").textContent =
        "เลือกวันที่เดินทางเพื่อดูสภาพอากาศและความหนาแน่น";
      document.getElementById("w1-warn").style.display = "block";
      document.getElementById("w1-date").focus();
    }
  });
});
