// หน้าแดชบอร์ด: โหลดข้อมูลสรุปจาก /api/dashboard แล้ววาดกราฟและตารางด้วย Chart.js/DOM

// แปลงชื่อเดือนให้เป็นรูปแบบตัวย่อสำหรับแกนกราฟ
const monthNames = {
  "ต.ค.": "ต.ค.", "พ.ย.": "พ.ย.", "ธ.ค.": "ธ.ค.", "ม.ค.": "ม.ค.",
  "ก.พ.": "ก.พ.", "มี.ค.": "มี.ค.", "เม.ย.": "เม.ย.", "พ.ค.": "พ.ค.",
  "มิ.ย.": "มิ.ย.", "ก.ค.": "ก.ค.", "ส.ค.": "ส.ค.", "ก.ย.": "ก.ย."
};
// เก็บ chart instance ตาม element id เพื่อทำลายก่อนวาดกราฟใหม่
const chartInstances = {};
// ใช้รูปแบบตัวเลขภาษาไทยและชุดสีของกราฟในแดชบอร์ด
const numberFormat = new Intl.NumberFormat("th-TH");
const palette = ["#84cc16", "#58a6a0", "#eaa449", "#8c78bd", "#df795e", "#6e9be8"];

// แสดงสถานะการโหลดหรือข้อผิดพลาดในแถบแจ้งเตือนของหน้า
function showStatus(message, isError = false) {
  const status = document.getElementById("dashboard-status");
  status.textContent = message;
  status.classList.add("visible");
  status.classList.toggle("error", isError);
}

// ซ่อนแถบแจ้งเตือนเมื่องานโหลดข้อมูลสำเร็จ
function hideStatus() {
  document.getElementById("dashboard-status").classList.remove("visible", "error");
}

// ทำลายกราฟเดิมก่อนแทนที่ เพื่อไม่ให้ Chart.js ซ้อน instance บน canvas เดิม
function destroyChart(id) {
  if (chartInstances[id]) {
    chartInstances[id].destroy();
    delete chartInstances[id];
  }
}

// สร้างตัวเลือกหน้าตากราฟชุดกลาง พร้อมชื่อแกนและ tooltip ภาษาไทย
function chartOptions(yTitle, beginAtZero = true) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { intersect: false, mode: "index" },
    plugins: {
      legend: {
        labels: { color: "#c5cfbf", usePointStyle: true, boxWidth: 7, font: { family: "'DM Sans', 'IBM Plex Sans Thai', sans-serif", size: 10 } }
      },
      tooltip: {
        backgroundColor: "#18251a",
        borderColor: "#243527",
        borderWidth: 1,
        titleColor: "#f1f2e9",
        bodyColor: "#d0d9ca",
        callbacks: { label: context => `${context.dataset.label}: ${numberFormat.format(context.raw)} คน` }
      }
    },
    scales: {
      x: {
        grid: { color: "rgba(132, 204, 22, .06)" },
        ticks: { color: "#9ca792", font: { size: 9 } }
      },
      y: {
        beginAtZero,
        grid: { color: "rgba(132, 204, 22, .09)" },
        ticks: {
          color: "#9ca792",
          font: { size: 9 },
          callback: value => value >= 1000000 ? `${(value / 1000000).toFixed(0)}M` : value >= 1000 ? `${(value / 1000).toFixed(0)}k` : value
        },
        title: { display: true, text: yTitle, color: "#9ca792", font: { size: 9 } }
      }
    }
  };
}

// ปลั๊กอินวาดแถบสีพื้นหลังเพื่อแยกช่วง High season และ Low season
const seasonBands = {
  id: "seasonBands",
  beforeDraw(chart, args, options) {
    const { ctx, chartArea, scales } = chart;
    if (!chartArea || !scales.x) return;
    const groups = options.groups || [];
    const step = chartArea.width / chart.data.labels.length;
    ctx.save();
    for (const group of groups) {
      const start = scales.x.getPixelForValue(group.start) - step / 2;
      const end = scales.x.getPixelForValue(group.end) + step / 2;
      ctx.fillStyle = group.color;
      ctx.fillRect(Math.max(start, chartArea.left), chartArea.top, Math.min(end, chartArea.right) - Math.max(start, chartArea.left), chartArea.height);
    }
    ctx.restore();
  }
};

// วาดกราฟเปรียบเทียบข้อมูลจริงกับผลทำนายในชุดทดสอบ
function renderActualVsPredicted(series) {
  const id = "actual-predicted-chart";
  destroyChart(id);
  const ctx = document.getElementById(id).getContext("2d");
  chartInstances[id] = new Chart(ctx, {
    type: "line",
    data: {
      labels: series.labels.map(label => monthNames[label] || label),
      datasets: [
        {
          label: "Actual",
          data: series.actual,
          borderColor: "#eaa449",
          backgroundColor: "rgba(234, 164, 73, .13)",
          pointBackgroundColor: series.month_numbers.map(month => [11, 12, 1].includes(month) ? "#84cc16" : "#65a6a0"),
          pointBorderColor: "#0b120c",
          pointRadius: 4,
          borderWidth: 2,
          tension: .28
        },
        {
          label: "Predicted",
          data: series.predicted,
          borderColor: "#84cc16",
          backgroundColor: "rgba(132, 204, 22, .08)",
          pointBackgroundColor: series.month_numbers.map(month => [11, 12, 1].includes(month) ? "#84cc16" : "#65a6a0"),
          pointBorderColor: "#0b120c",
          pointRadius: 4,
          borderWidth: 2,
          borderDash: [5, 4],
          tension: .28
        }
      ]
    },
    options: {
      ...chartOptions("ผู้เข้าชมรวม"),
      plugins: {
        ...chartOptions("ผู้เข้าชมรวม").plugins,
        seasonBands: {
          groups: [
            { start: 0, end: 2, color: "rgba(132, 204, 22, .045)" },
            { start: 3, end: 5, color: "rgba(101, 166, 160, .045)" }
          ]
        }
      }
    },
    plugins: [seasonBands]
  });
  document.getElementById("actual-predicted-note").textContent =
    `ชุดทดสอบ FY ${series.test_year} · พ.ย.–ม.ค. High season · มิ.ย.–ส.ค. Low season`;
}

// วาดแนวโน้มจำนวนผู้เข้าชมรายเดือนแยกตามปีงบประมาณ
function renderFiscalTrend(tourism) {
  const id = "fiscal-trend-chart";
  destroyChart(id);
  const fiscalMonths = tourism.months.map(month => monthNames[month] || month);
  const datasets = tourism.fiscal_years.map((year, index) => ({
    label: `FY ${year}`,
    data: tourism.monthly_totals[String(year)],
    borderColor: palette[index % palette.length],
    backgroundColor: palette[index % palette.length],
    pointRadius: 2.5,
    pointHoverRadius: 5,
    borderWidth: year === Math.max(...tourism.fiscal_years) ? 2.5 : 1.5,
    tension: .3
  }));
  chartInstances[id] = new Chart(document.getElementById(id), {
    type: "line",
    data: { labels: fiscalMonths, datasets },
    options: chartOptions("ผู้เข้าชมรวม/เดือน")
  });
}

// เติมแถวจัดอันดับอุทยาน หรือแสดงข้อความเมื่อไม่มีรายการให้แสดง
function renderRankingRows(elementId, parks, emptyMessage) {
  const body = document.getElementById(elementId);
  body.replaceChildren();
  if (!parks.length) {
    const row = body.insertRow();
    const cell = row.insertCell();
    cell.colSpan = 4;
    cell.className = "empty-row";
    cell.textContent = emptyMessage;
    return;
  }

  parks.forEach((park, index) => {
    const row = body.insertRow();
    const rank = row.insertCell();
    rank.textContent = String(index + 1).padStart(2, "0");
    const name = row.insertCell();
    name.textContent = `${park.park} · ${park.province}`;
    const visitors = row.insertCell();
    visitors.textContent = numberFormat.format(park.estimated_visitors_per_day);
    const ratio = row.insertCell();
    ratio.textContent = `${park.capacity_ratio_percent}%`;
    ratio.className = `ratio-cell${park.capacity_ratio_percent >= 80 ? " high" : ""}`;
    ratio.title = park.capacity_is_official ? "เทียบกับขีดความสามารถทางการ" : "เทียบกับค่าอ้างอิง ไม่ใช่ขีดความสามารถทางการ";
  });
}

// กระจายข้อมูลจาก API ไปยังกราฟ ตารางอันดับ และข้อความสรุปบนหน้า
function renderDashboard(data) {
  const tourism = data.tourism;
  const model = data.model;
  const rankings = data.rankings;
  document.getElementById("ranking-meta").textContent =
    `วันที่ ${rankings.forecast_date} · ประเมินได้ ${rankings.supported_park_count} อุทยาน`;
  document.getElementById("generated-at").textContent =
    `อัปเดตข้อมูลแดชบอร์ด ${new Date(data.generated_at).toLocaleString("th-TH")}`;

  renderActualVsPredicted(model.actual_vs_predicted);
  renderFiscalTrend(tourism);
  renderRankingRows("high-density-rows", rankings.high_density, "ไม่มีข้อมูลความหนาแน่นสำหรับวันที่เลือก");
  renderRankingRows(
    "unseen-rows",
    rankings.unseen_low_density,
    "ยังไม่มีอุทยาน Hidden ที่ผ่านเกณฑ์และมีข้อมูลสำหรับวันที่เลือก"
  );
}

// โหลดข้อมูลแดชบอร์ดตามวันที่ที่เลือก แล้วแสดงสถานะสำเร็จหรือผิดพลาด
async function loadDashboard() {
  const dateInput = document.getElementById("ranking-date");
  const selectedDate = dateInput.value;
  showStatus("กำลังโหลดสถิติและคำนวณอันดับจากข้อมูลอุทยาน...");
  try {
    const url = selectedDate
      ? `/api/dashboard?date=${encodeURIComponent(selectedDate)}`
      : "/api/dashboard";
    const response = await fetch(url);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "โหลดข้อมูลแดชบอร์ดไม่สำเร็จ");
    renderDashboard(payload);
    hideStatus();
  } catch (error) {
    showStatus(error.message || "โหลดข้อมูลแดชบอร์ดไม่สำเร็จ กรุณาลองใหม่", true);
  }
}

// ตั้งวันที่เริ่มต้นเป็นวันนี้ ผูกการเปลี่ยนวันที่ และเริ่มโหลดกราฟเมื่อ Chart.js พร้อม
document.addEventListener("DOMContentLoaded", () => {
  const dateInput = document.getElementById("ranking-date");
  const today = new Date();
  dateInput.value = [
    today.getFullYear(),
    String(today.getMonth() + 1).padStart(2, "0"),
    String(today.getDate()).padStart(2, "0")
  ].join("-");
  dateInput.addEventListener("change", loadDashboard);

  if (window.Chart) {
    loadDashboard();
  } else {
    showStatus("โหลด Chart.js ไม่สำเร็จ กรุณาตรวจการเชื่อมต่ออินเทอร์เน็ต", true);
  }
});
