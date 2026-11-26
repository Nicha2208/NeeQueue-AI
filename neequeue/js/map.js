// สร้างแผนที่ Leaflet โหลดทะเบียนอุทยาน ค้นหา/เลือกหมุด และส่งชื่อไปยังฟอร์มพยากรณ์

// อ้างอิงองค์ประกอบแผนที่และจำนวนหมุดอุทยานบนหน้าเว็บ
const mapElement = document.getElementById("thailand-map");
const parkDataCount = document.getElementById("park-data-count");

// หากไลบรารี Leaflet โหลดไม่สำเร็จ ให้แจ้งผู้ใช้ในบริเวณแผนที่แทนการสร้างแผนที่
if (typeof L === "undefined") {
  mapElement.textContent = "โหลดแผนที่ไม่สำเร็จ กรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ต";
  mapElement.style.cssText = "display:grid;place-items:center;padding:24px;color:#dce5d4;text-align:center;font-size:14px";
} else {
  // สร้างแผนที่พร้อมกำหนดระดับซูมต่ำสุดและสูงสุดที่ผู้ใช้เลือกได้
  const map = L.map(mapElement, {
    zoomControl: true,
    scrollWheelZoom: true,
    minZoom: 5,
    maxZoom: 12
  });
  // กำหนดขอบเขตประเทศไทยและจัดมุมมองเริ่มต้นให้ครอบคลุมพื้นที่ดังกล่าว
  const thailandBounds = L.latLngBounds([[5.6, 97.2], [20.6, 106.0]]);
  map.fitBounds(thailandBounds, { padding: [24, 24], maxZoom: 6 });

  // โหลดแผนที่พื้นหลังจาก OpenStreetMap พร้อมระบุเครดิตแหล่งข้อมูล
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    subdomains: "abc",
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);

  // เก็บข้อมูลหมุดไว้ค้นหาอุทยาน และรวมหมุดที่อยู่ใกล้กันเป็นกลุ่ม
  const parkMarkers = [];
  const parkMarkerLayer = L.markerClusterGroup({
    // ซ่อนวงขอบเขตกลุ่มและรวมหมุดจนกว่าจะซูมเข้าใกล้ระดับที่กำหนด
    showCoverageOnHover: false,
    maxClusterRadius: 35,
    disableClusteringAtZoom: 8
  }).addTo(map);
  // สร้างไอคอนหมุดแบบ HTML เพื่อให้ปรับแต่งรูปลักษณ์ผ่าน CSS ได้
  const markerIcon = L.divIcon({
    className: "park-marker-wrap",
    html: '<div class="park-marker"></div>',
    iconSize: [19, 19],
    iconAnchor: [9, 9]
  });

  // แปลงอักขระพิเศษเป็น HTML entities ก่อนนำข้อมูลจากไฟล์มาแสดงใน popup
  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, character => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[character]);
  }

  // ปรับชื่ออุทยานให้อยู่ในรูปแบบเดียวกันเพื่อใช้เทียบชื่อได้แม่นยำขึ้น
  function normalizeParkName(value) {
    return String(value || "")
      .replace(/^อุทยานแห่งชาติ\s*/u, "")
      .trim()
      .toLocaleLowerCase("th");
  }

  // ตรวจชื่อที่ผู้ใช้ระบุเทียบกับชื่อหลัก ชื่อทางการ และชื่อเรียกอื่น
  function parkMatchesName(park, name) {
    const query = normalizeParkName(name);
    return [park.name, park.official_name, ...(park.aliases || [])]
      .some(candidate => normalizeParkName(candidate) === query);
  }

  // เมื่อเลือกหมุด ให้ซิงก์ชื่ออุทยานไปยังหน้าพยากรณ์และเปิดแท็บที่เกี่ยวข้อง
  function choosePark(park, marker) {
    document.getElementById("w1-park").value = park.name;
    // อัปเดตข้อมูลอ้างอิงของหน้าคำแนะนำก่อนเปลี่ยนแท็บไปยังพยากรณ์
    syncFromWidget1();
    switchTab(1);
    document.querySelectorAll(".park-marker").forEach(element => element.classList.remove("selected"));
    const markerElement = marker.getElement();
    if (markerElement) markerElement.querySelector(".park-marker").classList.add("selected");
    if (document.getElementById("w1-date").value) {
      runWidget1();
    } else {
      document.getElementById("w1-result").style.display = "none";
    }
  }

  const searchInput = document.getElementById("map-search");

  // เปิดอุทยานจากส่วนอื่นของหน้าเว็บ โดยเลื่อนแผนที่ไปยังหมุดและเลือกหมุดนั้น
  window.focusParkOnMap = name => {
    const match = parkMarkers.find(({ park }) => parkMatchesName(park, name));
    if (!match) return;
    searchInput.value = "";
    searchInput.dispatchEvent(new Event("input"));
    map.flyTo(match.marker.getLatLng(), 8, { duration: 0.5 });
    match.marker.fire("click");
  };

  // กรองหมุดตามชื่ออุทยาน ชื่อทางการ จังหวัด หรือชื่อเรียกอื่นที่ตรงกับคำค้น
  searchInput.addEventListener("input", () => {
    const query = searchInput.value.trim().toLocaleLowerCase("th");
    let visibleCount = 0;

    parkMarkers.forEach(({ park, marker }) => {
      // ค้นจากชื่อที่แสดง ชื่อทางการ จังหวัด และ alias โดยไม่สนตัวพิมพ์เล็ก/ใหญ่
      const searchable = [park.name, park.official_name, park.province, ...(park.aliases || [])];
      const matches = !query || searchable.some(value => value.toLocaleLowerCase("th").includes(query));

      if (matches) {
        if (!parkMarkerLayer.hasLayer(marker)) parkMarkerLayer.addLayer(marker);
        visibleCount++;
      } else if (parkMarkerLayer.hasLayer(marker)) {
        parkMarkerLayer.removeLayer(marker);
      }
    });

    if (query && visibleCount === 1) {
      const match = parkMarkers.find(({ park }) =>
        [park.name, park.official_name, park.province, ...(park.aliases || [])]
          .some(value => value.toLocaleLowerCase("th").includes(query))
      );
      if (match) map.flyTo(match.marker.getLatLng(), 8, { duration: 0.5 });
    } else if (!query) {
      map.fitBounds(thailandBounds, { padding: [24, 24], maxZoom: 6 });
    }
  });

  // โหลดข้อมูลอุทยานจาก JSON แล้วสร้างหมุดพร้อม popup สำหรับแต่ละแห่ง
  fetch("data/national_parks.json")
    .then(response => {
      // ยกข้อผิดพลาดเมื่อเซิร์ฟเวอร์ตอบกลับไม่สำเร็จ
      if (!response.ok) throw new Error(`Park data request failed: HTTP ${response.status}`);
      return response.json();
    })
    .then(data => {
      // ตรวจสอบโครงสร้างและจำนวนข้อมูลก่อนนำไปสร้างหมุด
      if (!Array.isArray(data.parks) || data.parks.length !== data.gazetted_count) {
        throw new Error("Park data is incomplete or invalid.");
      }

      data.parks.forEach(park => {
        // จัดรูปแบบพื้นที่เป็นตัวเลขที่อ่านง่ายตามรูปแบบภาษาไทย
        const areaKm2 = Number(park.area_km2).toLocaleString("th-TH", { maximumFractionDigits: 2 });
        const areaRai = Number(park.area_rai).toLocaleString("th-TH", { maximumFractionDigits: 2 });
        // สร้างหมุดและ popup ที่แสดงชื่อ จังหวัด พื้นที่ และปุ่มไปหน้าพยากรณ์
        const marker = L.marker([park.lat, park.lng], { icon: markerIcon, title: park.official_name })
          .bindPopup(
            `<strong>${escapeHtml(park.official_name)}</strong><br>` +
            `<span>${escapeHtml(park.province)}</span><br>` +
            `<span>พื้นที่ พ.ศ. ${data.area_year_be}: ${areaKm2} ตร.กม. (${areaRai} ไร่)</span><br>` +
            '<button class="park-forecast-button" onclick="showParkForecast()">ดูสภาพอากาศและความหนาแน่น →</button>'
          );

        // เมื่อคลิกหมุด ให้เลือกอุทยานและเพิ่มหมุดลงในกลุ่มที่แสดงบนแผนที่
        marker.on("click", () => choosePark(park, marker));
        parkMarkerLayer.addLayer(marker);
        parkMarkers.push({ park, marker });
      });

      if (parkDataCount) parkDataCount.textContent = `แสดงหมุดอุทยานแห่งชาติ ${parkMarkers.length} แห่ง`;
      // เรียกตัวกรองอีกครั้งเพื่อให้ผลค้นหาปัจจุบันมีผลกับหมุดที่เพิ่งโหลด
      searchInput.dispatchEvent(new Event("input"));
    })
    .catch(error => {
      // บันทึกรายละเอียดข้อผิดพลาดสำหรับผู้พัฒนา และแสดงสถานะที่เข้าใจง่ายแก่ผู้ใช้
      console.error("Could not load national park map data.", error);
      if (parkDataCount) parkDataCount.textContent = "โหลดข้อมูลหมุดอุทยานไม่สำเร็จ";
    });
}
