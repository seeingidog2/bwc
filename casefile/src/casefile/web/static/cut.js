// Cut page player: scrub a file, mark in/out into the add-shot form, preview shots.
"use strict";
(() => {
  const data = JSON.parse(document.getElementById("cutdata").textContent);
  const video = document.getElementById("pvideo");
  const pick = document.getElementById("pfile");
  const clock = document.getElementById("pclock");
  const inc = document.getElementById("pinc");
  const marks = document.getElementById("marks");
  const fIn = document.getElementById("f_in"), fOut = document.getElementById("f_out");
  const fActive = document.getElementById("f_active");
  const stopBadge = document.getElementById("pstop");
  const FPS = 30;
  let stopAt = null;
  const byId = new Map(data.assets.map((a) => [String(a.id), a]));
  const t0 = data.t0 ? Date.parse(data.t0) : null;

  const fmt = (t) => {
    if (t == null || isNaN(t)) return "";
    const sign = t < 0 ? "-" : "";
    t = Math.abs(t);
    const m = Math.floor(t / 60), s = t - m * 60;
    return `${sign}${m}:${s.toFixed(1).padStart(4, "0")}`;
  };
  const cur = () => byId.get(pick.value);

  function load(id, at, until) {
    if (!id) return;
    if (pick.value !== String(id) || !video.src) {
      pick.value = String(id);
      video.src = `/assets/${id}/proxy.mp4`;
    }
    const go = () => {
      if (at != null) video.currentTime = at;
      stopAt = until ?? null;
      stopBadge.hidden = stopAt == null;
      if (until != null) video.play();
    };
    if (video.readyState >= 1) go(); else video.addEventListener("loadedmetadata", go, { once: true });
  }

  function tick() {
    const a = cur();
    const t = video.currentTime || 0;
    clock.textContent = fmt(t);
    if (a && a.offset != null) {
      const it = t + a.offset;
      let s = `incident ${fmt(it)}`;
      if (t0 != null) s += " · " + new Date(t0 + it * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      inc.textContent = s;
    } else inc.textContent = "not on the incident clock";
    if (stopAt != null && t >= stopAt && !video.paused) { video.pause(); stopAt = null; stopBadge.hidden = true; }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);

  function showMarks() {
    marks.textContent = fIn.value || fOut.value ? `in ${fIn.value || "?"} → out ${fOut.value || "?"}` : "no marks";
  }
  function mark(which) {
    (which === "in" ? fIn : fOut).value = fmt(video.currentTime);
    fActive.value = pick.value;
    showMarks();
  }
  document.getElementById("markin").onclick = () => mark("in");
  document.getElementById("markout").onclick = () => mark("out");
  pick.onchange = () => load(pick.value, 0);
  for (const b of document.querySelectorAll("button.preview")) {
    b.onclick = (e) => {
      e.preventDefault();
      load(b.dataset.asset, parseFloat(b.dataset.in), parseFloat(b.dataset.out));
      window.scrollTo({ top: 0, behavior: "smooth" });
    };
  }
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === "i") mark("in");
    else if (k === "o") mark("out");
    else if (k === " ") { video.paused ? video.play() : video.pause(); }
    else if (k === "ArrowLeft") video.currentTime = Math.max(0, video.currentTime - 1);
    else if (k === "ArrowRight") video.currentTime += 1;
    else if (k === ",") video.currentTime = Math.max(0, video.currentTime - 1 / FPS);
    else if (k === ".") video.currentTime += 1 / FPS;
    else return;
    e.preventDefault();
  });
  const first = [...pick.options].find((o) => !o.disabled);
  if (first) load(first.value, 0);
})();
