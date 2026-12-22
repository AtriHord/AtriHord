/* The watch page's VR button (watch.html #waVrBtn): starts the watch VR viewer (watch-app.js) where the page is -
 * #/show/<id>[/<season>], #/movie/<id>, #/play/<id>, #/shows, #/movies, else Home.
 * Shown when the browser can start an immersive session; ?vrpreview=1 shows it everywhere and opens the desktop preview.
 * The session type is decided before the click (requestSession needs the click's user gesture, nothing may be awaited
 * first): immersive-ar where the browser offers it, so the viewer can switch passthrough on and off; ?ar=0 forces VR. */
import { startWatchVr, sessionErrorText } from "./watch-app.js?v=20261205party";

const btn = document.getElementById("waVrBtn");
const qs = new URLSearchParams(location.search);
const previewMode = qs.get("vrpreview") === "1";
let arOk = false, running = false;

function startFromHash() {
  const parts = (location.hash || "").replace(/^#\/?/, "").split("?")[0].split("/").map(decodeURIComponent);
  if (parts[0] === "show" && parts[1]) return { view: "show", id: parts[1], season: parts[2] };
  if (parts[0] === "movie" && parts[1]) return { view: "movie", id: parts[1] };
  if (parts[0] === "play" && parts[1]) return { view: "play", id: parts[1] };
  if (parts[0] === "shows" || parts[0] === "movies") return { view: parts[0] };
  return { view: "home" };
}

function toast(text) {
  const t = document.getElementById("waToast");
  if (!t || !text) return;
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 5000);
}

async function begin() {
  if (running) return;
  running = true;
  btn.disabled = true;
  // The 2D player stops while VR plays (its progress was saved on pause).
  for (const v of document.querySelectorAll("video")) { try { v.pause(); } catch (e) { /* ignore */ } }
  try {
    const h = await startWatchVr(startFromHash(), { preview: previewMode, ar: arOk && qs.get("ar") !== "0", onStatus: toast });
    window.__watchVr = h;                 // tests and debugging
    const r = await h.ended;
    if (r && r.error) toast(r.error);
  } catch (e) {
    toast(e && e.message ? e.message : sessionErrorText(e));
  } finally {
    running = false;
    btn.disabled = false;
    window.__watchVr = null;
  }
}

if (btn) {
  btn.addEventListener("click", begin);
  if (previewMode) btn.hidden = false;
  if (navigator.xr && navigator.xr.isSessionSupported) {
    navigator.xr.isSessionSupported("immersive-vr").then((ok) => { if (ok) btn.hidden = false; }).catch(() => {});
    navigator.xr.isSessionSupported("immersive-ar").then((ok) => { arOk = !!ok; if (ok) btn.hidden = false; }).catch(() => {});
  }
}
