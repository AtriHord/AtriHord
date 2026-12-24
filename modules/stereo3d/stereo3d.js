"use strict";

/* The 2D -> 3D conversion, as the browser sees it (backend: this module's
 * server/, routes /api/media/3d/*). Shared by the media page (context menu,
 * preview button, select mode) and the settings page (settings-3d.js), so the
 * wording of a status and the rule for what can be converted live in one place.
 *
 * window.Stereo3d is also how a page - the VR viewer's included - knows that
 * this module is there: without it none of them asks /api/media/3d/* anything.
 *
 * Converting is admin-only on the server; the pages only decide whether to
 * SHOW the controls, the server decides whether a request is allowed. */

(function () {
  // The same extension sets as stereo_names.py (VIDEO_EXTS / PICTURE_EXTS): audio,
  // animated GIFs and folders are not offered at all rather than refused later.
  const VIDEO_EXTS = [".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"];
  const PICTURE_EXTS = [".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp"];

  function kindOf(path) {
    const name = String(path || "");
    const dot = name.lastIndexOf(".");
    const ext = dot < 0 ? "" : name.slice(dot).toLowerCase();
    if (VIDEO_EXTS.includes(ext)) return "video";
    if (PICTURE_EXTS.includes(ext)) return "picture";
    return null;
  }

  // A file entry from a grid / search / preview ({path, type, isFolder}).
  function canConvert(item) {
    return !!item && !item.isFolder && kindOf(item.path) !== null;
  }

  // What the worker (or this app, around it) is doing, in words.
  const PHASES = {
    uploading: "sending to the worker",
    submitted: "waiting for the GPU",
    uploaded: "waiting for the GPU",
    waiting_gpu: "waiting for the GPU",
    probing: "reading the source",
    interpolating: "smoothing motion",
    converting: "converting",
    joining: "finishing",
    holding: "paused for a manual request",
    held: "paused for a manual request",
    downloading: "fetching the result",
  };

  function phaseText(phase) {
    return PHASES[phase] || (phase ? String(phase) : "working");
  }

  function etaText(seconds) {
    const s = Number(seconds);
    if (!Number.isFinite(s) || s <= 0) return "";
    if (s < 90) return "under a minute left";
    if (s < 5400) return `about ${Math.round(s / 60)} min left`;
    return `about ${(s / 3600).toFixed(1)} h left`;
  }

  // 0-100, or null when the job has not reported frame counts (pictures, or
  // a video still being read).
  function percentOf(progress) {
    const p = progress || {};
    const total = Number(p.frames_total);
    const done = Number(p.frames_done);
    if (!(total > 0) || !Number.isFinite(done)) return null;
    return Math.max(0, Math.min(100, Math.floor((100 * done) / total)));
  }

  // "converting 42 %, about 5 min left" - for a running item (a status or a
  // queue row: both carry worker_state / state and progress).
  function progressText(item) {
    const phase = phaseText(item.phase || item.worker_state || item.state);
    const pct = percentOf(item.progress);
    const eta = etaText(item.eta_s != null ? item.eta_s : (item.progress || {}).eta_s);
    return [phase + (pct === null ? "" : ` ${pct} %`), eta].filter(Boolean).join(", ");
  }

  // One line for GET /api/media/3d/status.
  function statusText(st) {
    if (!st) return "";
    switch (st.state) {
      case "queued": {
        if (st.gpu_off) return `Queued for 3D, waiting: ${st.gpu_off}`;
        const pos = st.position ? ` (no. ${st.position})` : "";
        const retry = st.retry_in_s ? `, retrying in ${st.retry_in_s} s` : "";
        return `Queued for 3D${pos}${retry}`;
      }
      case "converting":
        return `3D: ${progressText(st)}`;
      case "held":
        return "3D: paused for a manual request";
      case "failed":
        return `3D failed${st.error ? `: ${st.error}` : ""}`;
      case "done":
        return "3D ready";
      default:
        return "";
    }
  }

  const isActive = (st) => !!st && ["queued", "converting", "held"].includes(st.state);

  async function readJson(res) {
    try { return await res.json(); } catch (e) { return null; }
  }

  async function fetchStatus(root, path) {
    const q = new URLSearchParams({ root: root || "", path });
    const res = await fetch(`/api/media/3d/status?${q}`);
    if (!res.ok) throw new Error(((await readJson(res)) || {}).error || `HTTP ${res.status}`);
    return res.json();
  }

  // items: [{root, path}] in the order they should run. One POST.
  async function requestConversion(items) {
    const res = await fetch("/api/media/3d/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: items.map((i) => ({ root: i.root || "", path: i.path })) }),
    });
    const data = await readJson(res);
    if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
    return data || { results: [], counts: {} };
  }

  // "3 queued, 1 already waiting, 2 skipped (file not found)".
  function summaryText(data) {
    const c = (data && data.counts) || {};
    const parts = [];
    const add = (n, text) => { if (n) parts.push(`${n} ${text}`); };
    add(c.queued, "queued");
    add(c.promoted, "moved to the front");
    add(c.retry, "retried");
    add(c.duplicate, "already waiting");
    add(c.cached, "already converted");
    if (c.skipped) {
      const why = ((data.results || []).find((r) => r.status === "skipped") || {}).reason;
      parts.push(`${c.skipped} skipped${why ? ` (${why})` : ""}`);
    }
    return parts.length ? parts.join(", ") : "Nothing to convert";
  }


  // View in VR is window.AtriVr of the VR module (vr-launch.js).

  window.Stereo3d = {
    kindOf, canConvert, phaseText, etaText, percentOf, progressText, statusText, isActive,
    fetchStatus, requestConversion, summaryText,
  };
})();
