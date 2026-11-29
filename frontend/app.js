/* EmptySeatNavigation 前端：座位图 + 实时状态 + 分区统计 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const canvas = $("map");
  const ctx = canvas.getContext("2d");

  const state = {
    layout: null,
    seats: {},
    stats: null,
    version: -1,
    source: "mock",
    dirty: true,
    pulses: {},
    es: null,
    polling: false,
  };

  const C = {
    freeFill: "rgba(45, 212, 191, 0.30)",
    freeStroke: "rgba(94, 234, 212, 0.95)",
    occFill: "rgba(100, 116, 139, 0.16)",
    occStroke: "rgba(148, 163, 184, 0.30)",
    freeText: "#eafffb",
    occText: "#7f8ea6",
  };

  function view() {
    const iw = (state.layout && state.layout.image && state.layout.image.width) || 1920;
    const ih = (state.layout && state.layout.image && state.layout.image.height) || 1080;
    const dpr = window.devicePixelRatio || 1;
    const cw = canvas.clientWidth || 1;
    const ch = canvas.clientHeight || 1;
    const bw = Math.round(cw * dpr);
    const bh = Math.round(ch * dpr);
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    const scale = Math.min(cw / iw, ch / ih);
    return { scale, ox: (cw - iw * scale) / 2, oy: (ch - ih * scale) / 2, dpr };
  }

  function draw(now) {
    const v = view();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(v.dpr, 0, 0, v.dpr, 0, 0);

    if (!state.layout) return;
    const seats = state.layout.seats || [];
    ctx.font = "500 11px 'PingFang SC','Microsoft YaHei',sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";

    for (const seat of seats) {
      const poly = seat.polygon || [];
      if (poly.length < 3) continue;
      const st = state.seats[seat.id];
      const occupied = !!(st && st.occupied);

      ctx.beginPath();
      for (let i = 0; i < poly.length; i++) {
        const x = v.ox + poly[i][0] * v.scale;
        const y = v.oy + poly[i][1] * v.scale;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.closePath();

      if (occupied) {
        ctx.fillStyle = C.occFill;
        ctx.fill();
        ctx.lineWidth = 1;
        ctx.strokeStyle = C.occStroke;
        ctx.stroke();
      } else {
        ctx.save();
        ctx.shadowColor = "rgba(45, 212, 191, 0.55)";
        ctx.shadowBlur = 12;
        ctx.fillStyle = C.freeFill;
        ctx.fill();
        ctx.restore();
        ctx.lineWidth = 1.2;
        ctx.strokeStyle = C.freeStroke;
        ctx.stroke();
      }

      // 刚空出来的座位：外扩光环提示（找座位时最抓眼）
      const pulse = state.pulses[seat.id];
      if (pulse && now - pulse < 1100) {
        const t = (now - pulse) / 1100;
        const c = seat.center || poly[0];
        const cx = v.ox + c[0] * v.scale;
        const cy = v.oy + c[1] * v.scale;
        ctx.beginPath();
        ctx.arc(cx, cy, (10 + 26 * t) * Math.max(0.6, v.scale), 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(94, 234, 212, " + (0.75 * (1 - t)).toFixed(3) + ")";
        ctx.lineWidth = 2 * (1 - t) + 0.4;
        ctx.stroke();
      }

      // 座位号：格子足够大时才画，避免糊成一片
      const xs = poly.map((p) => p[0]);
      const ys = poly.map((p) => p[1]);
      const wpx = (Math.max.apply(null, xs) - Math.min.apply(null, xs)) * v.scale;
      const hpx = (Math.max.apply(null, ys) - Math.min.apply(null, ys)) * v.scale;
      if (wpx > 22 && hpx > 12) {
        const c = seat.center || poly[0];
        ctx.fillStyle = occupied ? C.occText : C.freeText;
        ctx.fillText(seat.label || seat.id, v.ox + c[0] * v.scale, v.oy + c[1] * v.scale);
      }
    }
  }

  function apply(snap) {
    if (!snap || typeof snap.version !== "number") return;
    if (snap.version <= state.version) return;

    const prev = state.seats;
    const next = {};
    const pulses = state.pulses;
    const now = performance.now();

    for (const s of snap.seats || []) {
      next[s.id] = s;
      if (prev[s.id] && prev[s.id].occupied && !s.occupied) {
        pulses[s.id] = now;
      }
    }

    state.version = snap.version;
    state.seats = next;
    state.stats = snap.stats;
    state.source = snap.source || "mock";
    state.dirty = true;

    renderPanel(snap);
    renderSource();
  }

  function renderSource() {
    const badge = $("badge-source");
    const note = $("source-note");
    badge.className = "badge";
    if (state.source === "vision") {
      badge.classList.add("badge-vision");
      badge.textContent = "实时识别";
      note.textContent = "YOLO + 跟踪 + 座位状态机";
    } else if (state.source === "file") {
      badge.classList.add("badge-file");
      badge.textContent = "视频回放";
      note.textContent = "视觉进程写入 state.json";
    } else {
      badge.classList.add("badge-mock");
      badge.textContent = "模拟数据";
      note.textContent = "未接入摄像头，演示用";
    }
  }

  function renderPanel(snap) {
    const st = snap.stats;
    if (!st) return;
    $("free-count").textContent = st.free;
    $("total-count").textContent = st.total;
    const pct = Math.round((st.occupancyRate || 0) * 100);
    $("occ-rate").textContent = pct + "%";
    $("occ-bar").style.width = pct + "%";
    $("updated").textContent = new Date((snap.ts || 0) * 1000).toLocaleTimeString("zh-CN", { hour12: false });
    renderZones();
  }

  function renderZones() {
    if (!state.layout) return;
    const groups = new Map();
    for (const seat of state.layout.seats) {
      const zone = seat.zone || "其他";
      if (!groups.has(zone)) groups.set(zone, { total: 0, free: 0 });
      const g = groups.get(zone);
      g.total += 1;
      const st = state.seats[seat.id];
      if (!st || !st.occupied) g.free += 1;
    }

    const box = $("zones");
    const rows = [];
    for (const [zone, g] of groups) {
      const pct = g.total ? Math.round((g.free / g.total) * 100) : 0;
      rows.push(
        '<div class="zone-row">' +
          '<span class="zone-name">' + zone + "</span>" +
          '<span class="zone-track"><i style="width:' + pct + '%"></i></span>' +
          '<span class="zone-count"><b>' + g.free + "</b>/" + g.total + "</span>" +
        "</div>"
      );
    }
    box.innerHTML = rows.join("") || '<div class="zone-empty">暂无分区</div>';
  }

  function setConn(kind) {
    const el = $("conn");
    el.className = "pill";
    if (kind === "on") {
      el.classList.add("pill-on");
      el.textContent = "实时已连接";
    } else if (kind === "wait") {
      el.classList.add("pill-wait");
      el.textContent = "连接中";
    } else {
      el.classList.add("pill-off");
      el.textContent = "重连中";
    }
  }

  function connect() {
    if (!("EventSource" in window)) {
      setConn("off");
      return;
    }
    if (state.es) state.es.close();
    const es = new EventSource("/api/stream");
    state.es = es;
    setConn("wait");

    es.onopen = () => setConn("on");
    es.onerror = () => setConn("off");
    es.addEventListener("state", (ev) => {
      setConn("on");
      try {
        apply(JSON.parse(ev.data));
      } catch (err) {
        console.warn("bad SSE payload", err);
      }
    });
  }

  async function pollOnce() {
    if (state.polling) return;
    state.polling = true;
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (res.ok) apply(await res.json());
    } catch (err) {
      /* SSE 已连接时这里失败无所谓 */
    } finally {
      state.polling = false;
    }
  }

  async function boot() {
    try {
      const res = await fetch("/api/config", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      state.layout = await res.json();
      $("camera").textContent = state.layout.cameraId || "camera";
      $("map-hint").classList.add("hidden");
    } catch (err) {
      $("map-hint").textContent = "座位布局加载失败：" + err.message;
      return;
    }

    setConn("wait");
    connect();
    pollOnce();

    setInterval(() => {
      $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    }, 1000);
    $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });

    setInterval(pollOnce, 2500);
    window.addEventListener("resize", () => { state.dirty = true; });
  }

  function loop(now) {
    const pulses = state.pulses;
    for (const id in pulses) {
      if (now - pulses[id] > 1200) delete pulses[id];
      else state.dirty = true;
    }
    if (state.dirty) {
      state.dirty = false;
      draw(now);
    }
    requestAnimationFrame(loop);
  }

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "f" || ev.key === "F") {
      if (!document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
        document.body.classList.add("bigscreen");
      } else {
        document.exitFullscreen().catch(() => {});
        document.body.classList.remove("bigscreen");
      }
      state.dirty = true;
    }
  });
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement) document.body.classList.remove("bigscreen");
    state.dirty = true;
  });

  boot();
  requestAnimationFrame(loop);
})();
