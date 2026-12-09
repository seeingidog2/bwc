// Flag review: video player that seeks to each flag, confirm/reject, mute preview,
// transcript follow-along and manual regions. Text from the DB goes in via textContent only.
"use strict";
(() => {
  const data = JSON.parse(document.getElementById("data").textContent);
  const video = document.getElementById("video");
  const list = document.getElementById("flags");
  const segBox = document.getElementById("segments");
  const clock = document.getElementById("clock");
  const badge = document.getElementById("mutebadge");
  const mutePreview = document.getElementById("mutepreview");
  const stopAfter = document.getElementById("stopafter");
  const PRE = 1.5, POST = 1.0; // seconds of context around a flag when jumping to it

  let flags = data.flags;
  let filter = "suggested";
  let selected = null; // flag id
  let stopAt = null;
  let markIn = null, markOut = null;

  const fmt = (t) => {
    if (t == null || isNaN(t)) return "";
    const m = Math.floor(t / 60), s = t - m * 60;
    return `${m}:${s.toFixed(1).padStart(4, "0")}`;
  };
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const visible = () => flags.filter((f) => filter === "all" || f.status === filter);

  // --- flag list ---------------------------------------------------------------------------
  function render() {
    for (const st of ["suggested", "confirmed", "rejected"]) {
      document.getElementById("n-" + st).textContent = flags.filter((f) => f.status === st).length;
    }
    list.replaceChildren();
    const vis = visible();
    if (!vis.length) list.append(el("li", "none", filter === "suggested" ? "Nothing left to review." : "None."));
    for (const f of vis) {
      const li = el("li", `flag st-${f.status}${f.id === selected ? " sel" : ""}`);
      li.dataset.id = f.id;
      const head = el("div", "fhead");
      head.append(el("span", `chip k-${f.kind}`, f.kind.replace("_", " ")));
      head.append(el("button", "time", `${fmt(f.t0)}–${fmt(f.t1)}`));
      head.append(el("span", "sub", `F-${f.id} · ${f.detector}`));
      li.append(head);
      if (f.text) li.append(el("div", "ftext", f.text));
      if (f.context && f.context !== f.text) li.append(el("div", "fctx sub", f.context));
      const acts = el("div", "acts");
      const yes = el("button", "btn small ok", "confirm (c)");
      const no = el("button", "btn small", "reject (x)");
      yes.onclick = (e) => { e.stopPropagation(); decide(f.id, "confirmed"); };
      no.onclick = (e) => { e.stopPropagation(); decide(f.id, "rejected"); };
      acts.append(yes, no);
      if (f.status !== "suggested") acts.append(el("span", "sub", `${f.status} by ${f.reviewed_by || "?"}`));
      li.append(acts);
      li.onclick = () => select(f.id, true);
      list.append(li);
    }
  }

  function select(id, play) {
    selected = id;
    const f = flags.find((x) => x.id === id);
    render();
    const li = list.querySelector(`[data-id="${id}"]`);
    if (li) li.scrollIntoView({ block: "nearest" });
    if (f && video) {
      video.currentTime = Math.max(0, f.t0 - PRE);
      stopAt = stopAfter.checked ? f.t1 + POST : null;
      if (play) video.play();
    }
  }

  function step(dir) {
    const vis = visible();
    if (!vis.length) return;
    const i = vis.findIndex((f) => f.id === selected);
    const next = i < 0 ? (dir > 0 ? 0 : vis.length - 1) : Math.min(vis.length - 1, Math.max(0, i + dir));
    select(vis[next].id, true);
  }

  async function post(url, fields) {
    const body = new URLSearchParams(fields);
    const r = await fetch(url, { method: "POST", body, credentials: "same-origin" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || j.detail || r.statusText);
    return j;
  }

  async function decide(id, decision) {
    try {
      const upd = await post(`/flags/${id}/decide`, { decision });
      const vis = visible();
      const i = vis.findIndex((f) => f.id === id);
      flags = flags.map((f) => (f.id === id ? upd : f));
      // In "to review", move on to the next undecided flag automatically.
      const after = visible();
      if (filter === "suggested" && after.length) {
        select(after[Math.min(i, after.length - 1)].id, true);
      } else render();
    } catch (e) {
      alertBox(e.message);
    }
  }

  function alertBox(msg) {
    const box = el("div", "alert err", msg);
    list.before(box);
    setTimeout(() => box.remove(), 6000);
  }

  for (const b of document.querySelectorAll(".tabs button")) {
    b.onclick = () => {
      filter = b.dataset.filter;
      for (const o of document.querySelectorAll(".tabs button")) o.classList.toggle("on", o === b);
      render();
    };
  }

  // --- transcript --------------------------------------------------------------------------
  const segEls = data.segments.map((g) => {
    const row = el("div", "seg");
    row.append(el("button", "time", fmt(g.t0)));
    if (g.speaker) row.append(el("span", "spk", g.speaker.replace("SPEAKER_", "S")));
    row.append(el("span", "stext", g.text));
    row.onclick = () => { if (video) { video.currentTime = g.t0; stopAt = null; video.play(); } };
    segBox.append(row);
    return row;
  });
  if (!data.segments.length) segBox.append(el("p", "none", "No transcript yet."));

  // --- playback loop: clock, mute preview, transcript highlight, stop-after ----------------
  let lastSeg = -1;
  function tick() {
    if (video) {
      const t = video.currentTime;
      clock.textContent = fmt(t);
      const shown = flags.filter((f) => f.status === "confirmed" || f.status === "suggested");
      const inMute = mutePreview.checked && shown.find((f) => t >= f.t0 && t < f.t1 && f.kind !== "face");
      video.muted = !!inMute;
      badge.hidden = !inMute;
      if (inMute) badge.textContent = `MUTED · F-${inMute.id} ${inMute.status === "suggested" ? "(suggested)" : ""}`;
      if (stopAt != null && t >= stopAt && !video.paused) { video.pause(); stopAt = null; }
      let cur = -1;
      for (let i = 0; i < data.segments.length; i++) {
        if (data.segments[i].t0 <= t && t < data.segments[i].t1 + 0.3) { cur = i; break; }
      }
      if (cur !== lastSeg) {
        if (lastSeg >= 0) segEls[lastSeg].classList.remove("cur");
        if (cur >= 0) { segEls[cur].classList.add("cur"); segEls[cur].scrollIntoView({ block: "nearest" }); }
        lastSeg = cur;
      }
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);

  // --- manual regions ----------------------------------------------------------------------
  const rangeEl = document.getElementById("range");
  const addBtn = document.getElementById("addflag");
  function showRange() {
    rangeEl.textContent = markIn == null ? "no region" : `${fmt(markIn)} → ${markOut == null ? "?" : fmt(markOut)}`;
    addBtn.disabled = !(markIn != null && markOut != null && markOut > markIn);
  }
  document.getElementById("setin").onclick = () => { markIn = video.currentTime; if (markOut != null && markOut <= markIn) markOut = null; showRange(); };
  document.getElementById("setout").onclick = () => { markOut = video.currentTime; showRange(); };
  addBtn.onclick = async () => {
    try {
      const f = await post(`/assets/${data.asset}/flags`, {
        kind: document.getElementById("newkind").value, t0: markIn.toFixed(3), t1: markOut.toFixed(3),
      });
      flags = [...flags, f].sort((a, b) => a.t0 - b.t0);
      markIn = markOut = null;
      showRange();
      render();
    } catch (e) { alertBox(e.message); }
  };

  // --- keyboard ----------------------------------------------------------------------------
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === "j") step(1);
    else if (k === "k") step(-1);
    else if (k === "Enter" && selected != null) select(selected, true);
    else if (k === "c" && selected != null) decide(selected, "confirmed");
    else if (k === "x" && selected != null) decide(selected, "rejected");
    else if (k === "m") mutePreview.checked = !mutePreview.checked;
    else if (k === "i") document.getElementById("setin").click();
    else if (k === "o") document.getElementById("setout").click();
    else if (k === " " && video) { video.paused ? video.play() : video.pause(); }
    else if (k === "ArrowLeft" && video) video.currentTime = Math.max(0, video.currentTime - 2);
    else if (k === "ArrowRight" && video) video.currentTime += 2;
    else return;
    e.preventDefault();
  });

  render();
  // #t=12.3 (from the production page's speaker samples) seeks there instead of to a flag.
  const hashT = /^#t=(\d+(?:\.\d+)?)$/.exec(location.hash);
  if (hashT && video) {
    video.currentTime = parseFloat(hashT[1]);
  } else {
    const first = visible()[0];
    if (first) select(first.id, false);
  }
})();
