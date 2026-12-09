// Redaction review: draw every track over the video, decide tracks, draw missing boxes.
"use strict";
(() => {
  const data = JSON.parse(document.getElementById("rdata").textContent);
  const video = document.getElementById("rvideo");
  const canvas = document.getElementById("roverlay");
  if (!video || !canvas) return;
  const ctx = canvas.getContext("2d");
  const clock = document.getElementById("rclock");
  const optBlur = document.getElementById("rblur");
  const optFalse = document.getElementById("rfalse");
  const kindSel = document.getElementById("rkind");
  const drawBtn = document.getElementById("rdraw");
  const stateEl = document.getElementById("rstate");
  const FPS = 30;
  const PAD = { face: 0.3, plate: 0.2 };
  const COLOR = { pending: "#f5c518", blur: "#e5484d", keep: "#30a46c", false: "#8b8d98" };
  let tracks = data.tracks;
  let selected = null;
  let drawing = false;
  let drag = null;

  const fmt = (t) => {
    const m = Math.floor(t / 60), s = t - m * 60;
    return `${m}:${s.toFixed(1).padStart(4, "0")}`;
  };

  // Same maths as casefile.redact.track.box_at / pad.
  function boxAt(keys, t, hold) {
    if (!keys.length || t < keys[0][0] - hold || t > keys[keys.length - 1][0] + hold) return null;
    if (t <= keys[0][0]) return keys[0].slice(1);
    if (t >= keys[keys.length - 1][0]) return keys[keys.length - 1].slice(1);
    let lo = 0, hi = keys.length - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (keys[mid][0] <= t) lo = mid; else hi = mid; }
    const a = keys[lo], b = keys[hi], f = b[0] > a[0] ? (t - a[0]) / (b[0] - a[0]) : 0;
    return [1, 2, 3, 4].map((i) => a[i] + (b[i] - a[i]) * f);
  }
  function pad([x, y, w, h], frac, W, H) {
    const w2 = Math.max(w * (1 + 2 * frac), 28 / W), h2 = Math.max(h * (1 + 2 * frac), 28 / H);
    const cx = x + w / 2, cy = y + h / 2;
    const x0 = Math.max(0, cx - w2 / 2), y0 = Math.max(0, cy - h2 / 2);
    return [x0, y0, Math.min(1, cx + w2 / 2) - x0, Math.min(1, cy + h2 / 2) - y0];
  }

  // Where the picture sits inside the <video> element (object-fit: contain).
  function rect() {
    const cw = video.clientWidth, ch = video.clientHeight;
    const vw = video.videoWidth || 16, vh = video.videoHeight || 9;
    const k = Math.min(cw / vw, ch / vh);
    return { x: (cw - vw * k) / 2, y: (ch - vh * k) / 2, w: vw * k, h: vh * k, cw, ch };
  }

  function draw() {
    const r = rect(), dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(r.cw * dpr) || canvas.height !== Math.round(r.ch * dpr)) {
      canvas.width = Math.round(r.cw * dpr); canvas.height = Math.round(r.ch * dpr);
      canvas.style.width = r.cw + "px"; canvas.style.height = r.ch + "px";
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.cw, r.ch);
    const t = video.currentTime || 0;
    clock.textContent = fmt(t);
    const W = video.videoWidth || 1920, H = video.videoHeight || 1080;
    for (const tr of tracks) {
      if (tr.status === "false" && !optFalse.checked) continue;
      const b = boxAt(tr.boxes, t, tr.hold);
      if (!b) continue;
      const [x, y, w, h] = pad(b, PAD[tr.kind] ?? 0.1, W, H);
      const px = r.x + x * r.w, py = r.y + y * r.h, pw = w * r.w, ph = h * r.h;
      const face = tr.kind === "face";
      if (tr.status === "blur" && optBlur.checked && video.readyState >= 2) {
        ctx.save();
        ctx.beginPath();
        if (face) ctx.ellipse(px + pw / 2, py + ph / 2, pw / 2, ph / 2, 0, 0, 2 * Math.PI);
        else ctx.rect(px, py, pw, ph);
        ctx.clip();
        ctx.filter = `blur(${Math.max(8, Math.min(pw, ph) / 5)}px)`;
        ctx.drawImage(video, x * W, y * H, w * W, h * H, px, py, pw, ph);
        ctx.restore();
      }
      ctx.save();
      ctx.strokeStyle = COLOR[tr.status];
      ctx.lineWidth = tr.id === selected ? 3 : 1.5;
      if (tr.status === "pending") ctx.setLineDash([6, 4]);
      ctx.beginPath();
      if (face) ctx.ellipse(px + pw / 2, py + ph / 2, pw / 2, ph / 2, 0, 0, 2 * Math.PI);
      else ctx.rect(px, py, pw, ph);
      ctx.stroke();
      ctx.font = "11px ui-monospace, Menlo, monospace";
      ctx.fillStyle = COLOR[tr.status];
      ctx.fillText(`R-${tr.id}`, px, Math.max(10, py - 3));
      ctx.restore();
    }
    if (drag) {
      ctx.strokeStyle = "#fff"; ctx.setLineDash([4, 3]); ctx.lineWidth = 1.5;
      ctx.strokeRect(drag.x0, drag.y0, drag.x1 - drag.x0, drag.y1 - drag.y0);
      ctx.setLineDash([]);
    }
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  function showState(st) {
    if (!st) return;
    const so = st.signed ? "signed off" : st.stale ? "changed since sign-off: reload to sign off again" : "not signed off";
    stateEl.textContent = `${st.pending} pending · ${st.blur} blur · ${st.keep} visible · ${st.false} false · ${so}`;
  }
  const counts = { pending: 0, blur: 0, keep: 0, false: 0 };
  for (const t of tracks) counts[t.status]++;
  showState({ ...counts, signed: null, stale: false });
  stateEl.textContent = stateEl.textContent.replace(" · not signed off", "");

  async function post(url, fields) {
    const fd = new FormData();
    for (const [k, v] of Object.entries(fields)) fd.append(k, v);
    const r = await fetch(url, { method: "POST", body: fd, credentials: "same-origin" });
    const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
    if (!r.ok || j.error) { alert(j.error || "failed"); return null; }
    showState(j.state);
    return j;
  }
  function updateRow(tr) {
    const i = tracks.findIndex((x) => x.id === tr.id);
    if (i >= 0) tracks[i] = tr; else tracks.push(tr);
    const li = document.getElementById(`r-${tr.id}`);
    if (!li) return;
    li.className = `rtrack st-${tr.status}${tr.id === selected ? " sel" : ""}`;
    li.querySelector(".rstatus").textContent = tr.status + (tr.by ? ` · ${tr.by}` : "") + (tr.note ? ` · ${tr.note}` : "");
  }
  async function decide(id, status) {
    const j = await post(`/assets/${data.asset}/redact/tracks/${id}`, { status });
    if (j) updateRow(j.track);
  }
  function select(id, seek) {
    selected = id;
    for (const li of document.querySelectorAll(".rtrack")) li.classList.toggle("sel", Number(li.dataset.id) === id);
    const tr = tracks.find((x) => x.id === id);
    if (tr && seek) { video.pause(); video.currentTime = Math.max(0, tr.t0); }
    document.getElementById(`r-${id}`)?.scrollIntoView({ block: "nearest" });
  }
  function reloadKeepingTime() {
    sessionStorage.setItem(`redact-t-${data.asset}`, String(video.currentTime || 0));
    location.reload();
  }
  const saved = sessionStorage.getItem(`redact-t-${data.asset}`);
  if (saved) {
    sessionStorage.removeItem(`redact-t-${data.asset}`);
    video.addEventListener("loadedmetadata", () => { video.currentTime = parseFloat(saved); }, { once: true });
  }

  for (const li of document.querySelectorAll(".rtrack")) {
    const id = Number(li.dataset.id);
    li.addEventListener("click", (e) => {
      if (e.target.closest("form, details, button")) return;
      select(id, true);
    });
    li.querySelector(".seek").addEventListener("click", (e) => { e.preventDefault(); select(id, true); });
    for (const b of li.querySelectorAll("button.dec")) b.addEventListener("click", () => { select(id, false); decide(id, b.dataset.s); });
  }
  for (const b of document.querySelectorAll("button.bulk")) {
    b.addEventListener("click", async () => {
      if (await post(`/assets/${data.asset}/redact/bulk`, { kind: b.dataset.kind, status: "blur" })) reloadKeepingTime();
    });
  }

  // --- drawing ---------------------------------------------------------------------------
  function setDrawing(on) {
    drawing = on;
    if (on) video.pause();
    canvas.style.pointerEvents = on ? "auto" : "none";
    canvas.style.cursor = on ? "crosshair" : "";
    drawBtn.classList.toggle("primary", on);
  }
  drawBtn.addEventListener("click", () => setDrawing(!drawing));
  const local = (e) => { const b = canvas.getBoundingClientRect(); return { x: e.clientX - b.left, y: e.clientY - b.top }; };
  canvas.addEventListener("mousedown", (e) => { if (!drawing) return; const p = local(e); drag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y }; });
  canvas.addEventListener("mousemove", (e) => { if (drag) { const p = local(e); drag.x1 = p.x; drag.y1 = p.y; } });
  window.addEventListener("mouseup", async () => {
    if (!drag) return;
    const r = rect(), d = drag; drag = null;
    const x0 = (Math.min(d.x0, d.x1) - r.x) / r.w, y0 = (Math.min(d.y0, d.y1) - r.y) / r.h;
    const w = Math.abs(d.x1 - d.x0) / r.w, h = Math.abs(d.y1 - d.y0) / r.h;
    if (w < 0.005 || h < 0.005) return;
    const sel = tracks.find((x) => x.id === selected && x.source === "manual");
    const j = await post(`/assets/${data.asset}/redact/manual`, {
      t: (video.currentTime || 0).toFixed(3), x: x0, y: y0, w, h,
      kind: sel ? sel.kind : kindSel.value, track: sel ? sel.id : "",
    });
    setDrawing(false);
    if (!j) return;
    if (sel) updateRow(j.track); else reloadKeepingTime();
  });

  // --- keys ------------------------------------------------------------------------------
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    const order = [...tracks].sort((a, b) => a.t0 - b.t0);
    const idx = order.findIndex((x) => x.id === selected);
    if (k === " ") video.paused ? video.play() : video.pause();
    else if (k === "ArrowLeft") video.currentTime = Math.max(0, video.currentTime - 1);
    else if (k === "ArrowRight") video.currentTime += 1;
    else if (k === ",") video.currentTime = Math.max(0, video.currentTime - 1 / FPS);
    else if (k === ".") video.currentTime += 1 / FPS;
    else if (k === "j" && order.length) select(order[Math.min(order.length - 1, idx + 1)].id, true);
    else if (k === "k" && order.length) select(order[Math.max(0, idx - 1)].id, true);
    else if (k === "d") setDrawing(!drawing);
    else if (k === "Escape") setDrawing(false);
    else if (selected && { b: 1, v: 1, x: 1, u: 1 }[k]) decide(selected, { b: "blur", v: "keep", x: "false", u: "pending" }[k]);
    else return;
    e.preventDefault();
  });
})();
