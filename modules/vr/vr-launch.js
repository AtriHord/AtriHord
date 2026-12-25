"use strict";

/* View in VR, as the flat pages see it: whether this browser can, and the start of the VR app (app.js next to this
 * file, WebXR). Part of the VR module; a page that gets this script (its module slot) offers VR, a page without it
 * does not. Sets window.AtriVr. */
(function () {
  // where this script came from: the VR app is fetched from the same folder (signed in: /js/modules/vr/, a share
  // page: /api/public/assets/js/modules/vr/)
  const HERE = document.currentScript && document.currentScript.src ? document.currentScript.src : "/js/modules/vr/vr-launch.js";
  const APP_URL = new URL("app.js", HERE).href;

  // What VR can show: the same pictures and videos the 2D -> 3D conversion takes (stereo3d.js canConvert), so the
  // VR button is offered for the same items as before.
  const VIDEO_EXTS = [".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"];
  const PICTURE_EXTS = [".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp"];
  function canShow(item) {
    if (!item || item.isFolder) return false;
    const name = String(item.path || "");
    const dot = name.lastIndexOf(".");
    const ext = dot < 0 ? "" : name.slice(dot).toLowerCase();
    return VIDEO_EXTS.includes(ext) || PICTURE_EXTS.includes(ext);
  }

  // ---- View in VR (app.js, WebXR) --------------------------------------
  // Any signed-in user may use it: the file routes check root visibility, not the role.
  // The VR app (app.js and what it imports, the vendored three.js included) is only fetched when a
  // VR-capable browser shows an item or the main view, so the flat pages never pay for it.
  const VR_HELP = "View in VR. Trigger: play/pause. Stick left/right: seek 10 s (picture: zoom). "
    + "Stick up/down: screen distance. Grip + move (picture): pan. A/X: recenter. Stick press: next converted item. B/Y: exit VR.";
  const VR_HINT = "VR needs Chrome on the PC with SteamVR running and chrome://flags #webxr-runtime set to OpenXR.";

  // Availability changes while the page is open (SteamVR started late, headset asleep,
  // runtime reconnect), so the answer is cached only briefly and re-asked on events.
  const VR_CACHE_MS = 10000;
  const VR_FORCE_MIN_MS = 1000;      // forced re-checks (hover spam) are coalesced to one per second
  let vrSupportPromise = null;
  let vrSupportAt = 0;
  async function vrProbe() {
    try { return !!(navigator.xr && await navigator.xr.isSessionSupported("immersive-vr")); } catch (e) { return false; }
  }
  function vrSupported(force) {
    const now = Date.now();
    const age = now - vrSupportAt;
    if (!vrSupportPromise || age > VR_CACHE_MS || (force && age > VR_FORCE_MIN_MS)) {
      vrSupportAt = now;
      vrSupportPromise = vrProbe();
    }
    return vrSupportPromise;
  }
  function vrInvalidate() { vrSupportAt = 0; }

  // cb(supported) after every re-check triggered by navigator.xr "devicechange", window
  // focus or the tab becoming visible. Returns an unsubscribe function.
  function watchVr(cb) {
    const run = () => { vrInvalidate(); vrSupported(true).then(cb).catch(() => {}); };
    const onVis = () => { if (document.visibilityState === "visible") run(); };
    let xr = null;
    try { xr = navigator.xr; if (xr && xr.addEventListener) xr.addEventListener("devicechange", run); } catch (e) { xr = null; }
    window.addEventListener("focus", run);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      try { if (xr && xr.removeEventListener) xr.removeEventListener("devicechange", run); } catch (e) { /* gone */ }
      window.removeEventListener("focus", run);
      document.removeEventListener("visibilitychange", onVis);
    };
  }

  let vrModule = null, vrModuleUrl = null;
  function loadVrApp(moduleUrl = APP_URL) {
    if (!vrModule || vrModuleUrl !== moduleUrl) {
      vrModuleUrl = moduleUrl;
      vrModule = import(moduleUrl).catch((e) => { if (vrModuleUrl === moduleUrl) vrModule = null; throw e; });
    }
    return vrModule;
  }

  // st = a /api/media/3d/status answer with state "done".
  function vrItemOf(st) {
    return { url: st.sbs_url, kind: st.kind, eyeW: st.eye_w, eyeH: st.eye_h, key: st.key };
  }

  // The context the VR app starts from (logic.js normalizeContext): what the flat page shows now.
  //   { view: "item"|"wall"|"home", item?: {root, path, name, kind, url, key, status?},
  //     source?: {kind, root, path, query, filters, sort: {key, dir}, offset, ...} }
  // lastVrContext is the one passed to the latest startVr (what the harness reads).
  let lastVrContext = null;

  // Resolves with the app's handle once the headset session runs; rejects with a readable Error.
  // Call it from the click handler. opts.onStatus(text) gets short messages while it runs.
  async function startVr(context, opts) {
    lastVrContext = context;
    const mod = await loadVrApp(opts && opts.moduleUrl);
    return mod.startVr(context, opts || {});
  }

  window.AtriVr = {
    VR_HELP, VR_HINT, canShow, vrSupported, vrInvalidate, watchVr, loadVrApp, vrItemOf, startVr,
    get lastVrContext() { return lastVrContext; },
  };
})();
