/* The screen that shows one item in front of the viewer: a converted side-by-side video or picture
 * ("sbs": two planes, the left eye's on layer 1 showing u 0..0.5, the right eye's on layer 2 showing
 * u 0.5..1) or the 2D original on the same screen ("mono": one plane on layer 0, both eyes see it).
 * Same distance (constant angular size), zoom, pan, seek and play/pause either way.
 *
 *   const s = createStereoScreen({ renderer, item, onStatus });   // item from itemDisplay()
 *   scene.add(s.group); await s.ready;                            // s.failed = text when it could not load
 *   s.mount();                                                    // after ready: size, place, texture window
 *   frame: const pass = s.update({ dt, hands });                  // handles toggle/seek/distance/zoom/grip,
 *                                                                 // returns the actions for the app: recenter, exit, next
 *   s.recenter(head, forward);                                    // -> pose { x, y, z, yaw } of the screen's frame
 *   s.dispose();
 * The controller mapping and the geometry are the pure functions of vr-logic.js (unit-tested). */
import * as THREE from "./vendor/three.module.min.js";
import {
  DEFAULT_DISTANCE, MIN_DISTANCE, MAX_DISTANCE, clampDistance, clampZoom, eyeAspect, screenSize, uvWindow, clampPan, panDelta, zoomPanAt,
  stageScale, depthShift,
  recenterPose, createController, seekTarget,
} from "./vr-logic.js";
import { monoAspect, monoUvWindow, VideoStats } from "./logic.js";
import { D } from "./host.js";
// Audio and subtitle tracks (globalThis.MediaTracks): the 2D player's, shared. A classic script; imported for its effect.
import "../../tracks-core.js";

// ?forceup=1 (experiment, see update()): read from the URL the page was loaded with (media.js rewrites the address).
const loadSearch = (() => {
  try {
    const nav = performance.getEntriesByType("navigation")[0];
    return ((nav && nav.name) ? new URL(nav.name).search : "") + location.search;
  } catch (e) { return ""; }
})();
const FORCE_UPLOAD = /[?&]forceup=1(&|$)/.test(loadSearch);
const NO_UPLOAD = /[?&]noup=1(&|$)/.test(loadSearch);
const PRE_UPLOAD = !/[?&]preup=0(&|$)/.test(loadSearch);
// The video texture is pulled from the render loop (an XR frame) instead of being driven by
// requestVideoFrameCallback. Any rVFC on the element (three.js' VideoTexture arms one for good, the HUD
// statistics another) makes Chromium pick video frames on the PAGE's compositor clock; the XR loop then samples
// them on its own clock and the two beat: repeats and skips in bursts (Steam Frame 2026-11-10: ~7 skipped
// frames/s at 120 fps, bursts every 7 s). Without rVFC every texture upload asks Chromium for the frame due now.
// ?rvfc=1 restores VideoTexture + rVFC for comparison.
const PULL_FRAMES = !/[?&]rvfc=1(&|$)/.test(loadSearch);

// A VideoTexture without its requestVideoFrameCallback. isVideoTexture must stay true: three.js then uploads with
// texImage2D (Chromium's GPU copy of the decoded frame) and decodes sRGB in the shader; a plain Texture gets
// texStorage2D + texSubImage2D, which Chromium can only do through a CPU readback (2026-11-10: black screen, 16 fps).
// update() is three.js' per-frame hook for video textures; the upload is flagged in update() below instead.
/* Short clips play from memory (owner 2026-12-20: a slow connection, loops should be near seamless). The clip streams
 * as usual; once it can play and is short (CLIP_MAX_S) its whole file is downloaded in the background - abandoned
 * when the server says it is larger than CLIP_MAX_BYTES - and at the next loop point the element switches to that
 * in-memory copy and loops from it without the network. Longer videos stream as before. The cap keeps a blob plus
 * the decoder's own buffers well inside the standalone headset's memory. c.clip: { abort, url, state }. */
export const CLIP_MAX_BYTES = 96 * 1024 * 1024, CLIP_MAX_S = 300;
function bufferShortClip(c, v, url) {
  if (typeof fetch !== "function" || typeof URL === "undefined" || !URL.createObjectURL || !url) return;
  const clip = { abort: null, url: null, state: "waiting", gone: false };
  c.clip = clip;
  const start = async () => {
    if (clip.gone) return;
    // Only a clip the screen loops: the watch site's episodes and a watch-together room switch looping off and
    // handle the end themselves.
    if (!v.loop) { clip.state = "no loop"; return; }
    if (!(v.duration > 0 && v.duration <= CLIP_MAX_S)) { clip.state = "long"; return; }
    clip.state = "loading";
    clip.abort = typeof AbortController === "function" ? new AbortController() : null;
    try {
      const res = await fetch(url, { credentials: "same-origin", signal: clip.abort ? clip.abort.signal : undefined });
      const len = Number(res.headers.get("content-length")) || 0;
      if (!res.ok || res.status === 206 || len > CLIP_MAX_BYTES) { clip.state = "large"; if (clip.abort) clip.abort.abort(); return; }
      const blob = await res.blob();
      if (clip.gone || !v.loop) return;
      if (blob.size > CLIP_MAX_BYTES) { clip.state = "large"; return; }
      clip.url = URL.createObjectURL(blob);
      clip.state = "ready";
      // Switch at the loop point: the element ends instead of looping, then starts again from memory.
      v.loop = false;
      v.addEventListener("ended", () => {
        if (clip.gone || !clip.url) return;
        v.src = clip.url;
        v.loop = true;
        clip.state = "memory";
        v.play().catch(() => {});
      }, { once: true });
    } catch (e) { if (!clip.gone) clip.state = "failed"; }
  };
  v.addEventListener("canplay", () => { setTimeout(start, 1500); }, { once: true });
}

function pulledVideoTexture(video) {
  const t = new THREE.Texture(video);
  t.isVideoTexture = true;
  t.update = () => {};
  t.minFilter = THREE.LinearFilter;
  t.magFilter = THREE.LinearFilter;
  t.generateMipmaps = false;
  return t;
}

// The texture window every eye mesh shows. A video is always the full eye half (zoom 1, no pan);
// only a picture zooms and pans. Exported for the test.
export function applyEyeWindows(meshes, kind, zoom, pan) {
  const z = kind === "picture" ? zoom : 1;
  const pn = kind === "picture" ? pan : { x: 0, y: 0 };
  meshes.forEach((m, eye) => setMeshWindow(m, uvWindow(eye, z, pn)));
}

// A mesh with userData.uvBase (sbs: both eyes share ONE texture) takes its window in its own geometry's UVs;
// any other mesh in its texture's repeat/offset. A cloned texture per eye meant two uploads (two 4K colour
// conversions) of every video frame, which held 4K120 at about 70 fps on the Steam Frame. Exported for the test.
export function setMeshWindow(mesh, u) {
  const base = mesh.userData && mesh.userData.uvBase;
  const uv = base && mesh.geometry && mesh.geometry.attributes && mesh.geometry.attributes.uv;
  if (uv) {
    const key = `${u.offsetX},${u.offsetY},${u.repeatX},${u.repeatY}`;
    if (mesh.userData.uvKey === key) return;             // called every frame: re-send the buffer only on a change
    mesh.userData.uvKey = key;
    const a = uv.array;
    for (let i = 0; i < a.length; i += 2) {
      a[i] = u.offsetX + base[i] * u.repeatX;
      a[i + 1] = u.offsetY + base[i + 1] * u.repeatY;
    }
    uv.needsUpdate = true;
    return;
  }
  const t = mesh.material.map;
  t.repeat.set(u.repeatX, u.repeatY);
  t.offset.set(u.offsetX, u.offsetY);
}

// The same for a 2D screen: one mesh, the whole texture.
export function applyMonoWindow(mesh, kind, zoom, pan) {
  const z = kind === "picture" ? zoom : 1;
  const pn = kind === "picture" ? pan : { x: 0, y: 0 };
  const u = monoUvWindow(z, pn);
  const t = mesh.material.map;
  t.repeat.set(u.repeatX, u.repeatY);
  t.offset.set(u.offsetX, u.offsetY);
}

const MEDIA_TIMEOUT_MS = 20000;

// Animated pictures (GIF, animated WebP): three's TextureLoader uploads an <img> once, so only the first frame
// showed. Where the browser has ImageDecoder, such a file is decoded frame by frame into a canvas texture instead
// (decoded frames are already composited); tickAnimation() advances it. Exported for the test.
const ANIMATABLE_RE = /\.(gif|webp)(?:$|[?&#])/i;
export function looksAnimatable(url) {
  let u = String(url || "");
  try { u = decodeURIComponent(u); } catch (e) { /* keep the raw string */ }
  return ANIMATABLE_RE.test(u);
}
const MIN_FRAME_MS = 20;              // browsers show GIF delays of 0-10 ms as 100 ms
const DEFAULT_FRAME_MS = 100;
export function frameDelayMs(durationUs) {
  const ms = Number(durationUs) / 1000;
  if (!(ms > 0)) return DEFAULT_FRAME_MS;
  return ms < MIN_FRAME_MS ? DEFAULT_FRAME_MS : ms;
}

async function openAnimation(url) {
  if (typeof ImageDecoder === "undefined" || !looksAnimatable(url)) return null;
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const blob = await res.blob();
  const type = blob.type && blob.type.startsWith("image/") ? blob.type : (/\.webp/i.test(url) ? "image/webp" : "image/gif");
  if (ImageDecoder.isTypeSupported && !(await ImageDecoder.isTypeSupported(type))) return { blob };
  const decoder = new ImageDecoder({ data: await blob.arrayBuffer(), type });
  try {
    await decoder.tracks.ready;                      // selectedTrack is null before this
    await decoder.completed;
    const track = decoder.tracks.selectedTrack;
    if (!track || !track.animated || !(track.frameCount > 1)) { decoder.close(); return { blob }; }
    const first = await decoder.decode({ frameIndex: 0 });
    const frame = first.image;
    const canvas = document.createElement("canvas");
    canvas.width = frame.displayWidth; canvas.height = frame.displayHeight;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(frame, 0, 0);
    const delay = frameDelayMs(frame.duration);
    frame.close();
    return { anim: { decoder, canvas, ctx, count: track.frameCount, index: 0, due: 0, delay, pending: false, closed: false } };
  } catch (e) {
    decoder.close();
    throw e;
  }
}

// A turned 2D item (item.turn: degrees clockwise, from the library's `rotate`): the screen shows the upright picture,
// so its aspect is the decoded media's, swapped for a quarter turn, and the plane's UVs sample the raw texture
// turned. The UVs are rewritten in the geometry, so the texture's repeat/offset window (zoom, pan) still works in
// the upright picture. Exported for the test.
export function turnOf(deg) {
  const d = ((Math.round(Number(deg) / 90) * 90) % 360 + 360) % 360;
  return Number.isFinite(d) ? d : 0;
}
export function turnedMonoAspect(w, h, deg) {
  const a = monoAspect(w, h);
  return turnOf(deg) % 180 && w > 0 && h > 0 ? 1 / a : a;
}
// Displayed (u, v) -> raw texture (u, v) for a clockwise turn; `uv` is a flat [u, v, u, v, ...] array, changed in place.
export function turnUvArray(uv, deg) {
  const d = turnOf(deg);
  if (!d) return uv;
  for (let i = 0; i < uv.length; i += 2) {
    const u = uv[i], v = uv[i + 1];
    if (d === 90) { uv[i] = 1 - v; uv[i + 1] = u; }
    else if (d === 180) { uv[i] = 1 - u; uv[i + 1] = 1 - v; }
    else { uv[i] = v; uv[i + 1] = 1 - u; }
  }
  return uv;
}

/* Subtitles in VR: one plane over the picture, on layer 0 so both eyes see the same image - a separate mesh, so the
 * side-by-side split of the 3D picture never cuts it. It takes the picture's per-eye depth shift (it lies where the
 * picture converges) and sits SUB_LIFT of the distance nearer, so the text floats just in front of the picture
 * instead of fighting with what pops out of it. The canvas is the picture's shape; drawn only when the cues change. */
const SUB_PX = 1920;
const SUB_LIFT = 0.04;            // of the screen distance, nearer the viewer (3 m -> 12 cm)
const SUB_LIFT_MAX = 0.2;         // metres
const SUB_TEXT_SCALE = 1.1;       // a little larger than in 2D: a headset's pixels are coarser

function makeSubtitlePlane(c, aspect) {
  const canvas = document.createElement("canvas");
  canvas.width = SUB_PX;
  canvas.height = Math.max(2, Math.round(SUB_PX / (aspect > 0 ? aspect : 16 / 9)));
  const ctx = canvas.getContext("2d");
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthTest: false, depthWrite: false, toneMapped: false });
  const geo = new THREE.PlaneGeometry(1, 1);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.layers.set(0);
  mesh.renderOrder = 10;
  mesh.visible = false;
  mesh.name = "subtitles";
  // the picture's depth shift, as planeMesh does it (the eye is read from the camera's layers)
  mesh.onBeforeRender = (r, s, camera) => {
    const sh = c.shift, lm = camera.layers.mask;
    const sign = !sh.on ? 0 : ((lm & 4) && !(lm & 2) ? 1 : ((lm & 2) && !(lm & 4) ? -1 : 0));
    mesh.userData.shifted = sign;
    if (!sign) return;
    const e = mesh.matrixWorld.elements;
    e[12] += sign * sh.x; e[13] += sign * sh.y; e[14] += sign * sh.z;
  };
  mesh.onAfterRender = () => {
    const sign = mesh.userData.shifted;
    if (!sign) return;
    const sh = c.shift, e = mesh.matrixWorld.elements;
    e[12] -= sign * sh.x; e[13] -= sign * sh.y; e[14] -= sign * sh.z;
    mesh.userData.shifted = 0;
  };
  c.group.add(mesh);
  return {
    canvas, ctx, tex, mesh, aspect, key: null,
    dispose() { if (mesh.parent) mesh.parent.remove(mesh); geo.dispose(); mat.dispose(); tex.dispose(); },
  };
}

// Once per frame: redraw the subtitle plane when what is on screen changed. Exported for the harness.
export function updateSubtitles(c, dist, renderer) {
  const s = c.tracks, v = c.video;
  if (!s || !v) return false;
  const MT = globalThis.MediaTracks;
  const cues = s.activeCues(v.currentTime);
  if (!cues.length && !c.subs) return false;
  if (c.subs && Math.abs(c.subs.aspect - c.aspect) > 1e-3) { c.subs.dispose(); c.subs = null; }
  if (!c.subs) c.subs = makeSubtitlePlane(c, c.aspect);
  const sp = c.subs;
  sp.mesh.position.z = Math.min(SUB_LIFT_MAX, SUB_LIFT * (dist > 0 ? dist : 2));
  const key = MT.cuesKey(cues);
  if (key === sp.key) return false;
  sp.key = key;
  MT.drawSubtitles(sp.ctx, sp.canvas.width, sp.canvas.height, cues, { scale: SUB_TEXT_SCALE });
  sp.tex.needsUpdate = true;
  sp.mesh.visible = cues.length > 0;
  if (renderer && renderer.initTexture && cues.length) renderer.initTexture(sp.tex);   // before the eye pass (see update)
  return true;
}

function makeContent(item, renderer) {
  const kind = item.kind === "picture" ? "picture" : "video";
  const mode = item.mode === "mono" ? "mono" : "sbs";
  const turn = mode === "mono" ? turnOf(item.turn) : 0;
  const c = { kind, mode, key: item.key, name: item.name || "", aspect: mode === "mono" ? monoAspect(item.eyeW, item.eyeH) : eyeAspect(item.eyeW, item.eyeH), meshes: [], video: null, tex: null, textures: [], failed: null, requested: item.url, uploaded: [] };
  const geo = new THREE.PlaneGeometry(1, 1);
  if (turn) { turnUvArray(geo.attributes.uv.array, turn); geo.attributes.uv.needsUpdate = true; }
  const mats = [];
  const eyeGeos = [];
  c.metaAspect = item.eyeW > 0 && item.eyeH > 0;      // else taken from the decoded media
  c.shift = { on: false, x: 0, y: 0, z: 0, metres: 0 };  // Depth: the right eye's offset of the panel, world space
  c.group = new THREE.Group();
  c.dispose = () => {
    if (c.tracks) { c.tracks.dispose(); c.tracks = null; }
    if (c.subs) { c.subs.dispose(); c.subs = null; }
    if (c.stats) { c.stats.dispose(); c.stats = null; }
    if (c.video) { c.video.pause(); c.video.removeAttribute("src"); c.video.load(); }
    if (c.clip) { c.clip.gone = true; if (c.clip.abort) c.clip.abort.abort(); if (c.clip.url) URL.revokeObjectURL(c.clip.url); c.clip = null; }
    if (c.anim && !c.anim.closed) { c.anim.closed = true; try { c.anim.decoder.close(); } catch (e) { /* already closed */ } }
    for (const t of c.textures) t.dispose();
    c.tex && c.tex.dispose();
    geo.dispose();
    eyeGeos.forEach((g) => g.dispose());
    mats.forEach((m) => m.dispose());
    if (c.group.parent) c.group.parent.remove(c.group);
  };

  const planeMesh = (tex, layer) => {
    // sbs: both eyes share the one texture (one upload per video frame); each eye mesh has its own geometry and
    // shows its half through its UVs (setMeshWindow). mono: one mesh, the texture's repeat/offset.
    const t = tex;
    t.needsUpdate = true;
    // V2c: the texture that is really uploaded, counted once however many meshes show it.
    if (kind === "video" && c.stats && !c.uploaded.includes(t)) { t.onUpdate = c.stats.onTex; c.stats.texN += 1; c.uploaded.push(t); }
    const m = new THREE.MeshBasicMaterial({ map: t, toneMapped: false });
    mats.push(m);
    let g = geo;
    if (layer !== 0) {
      g = geo.clone();
      eyeGeos.push(g);
    }
    const mesh = new THREE.Mesh(g, m);
    if (layer !== 0) mesh.userData.uvBase = Float32Array.from(g.attributes.uv.array);
    mesh.layers.set(layer);          // three.js: layer 1 = left eye, layer 2 = right eye in XR; 0 = both
    // Depth: while c.shift (a world vector, the right eye's offset) is not zero, the mesh is drawn moved by it for the
    // right eye and by its opposite for the left. three calls these once per eye camera; the eye is read from the
    // camera's layers (left: 1 on, 2 off; right: 2 on, 1 off). The desktop preview's one camera counts as the left eye.
    mesh.onBeforeRender = (r, s, camera) => {
      const sh = c.shift, lm = camera.layers.mask;
      const sign = !sh.on ? 0 : ((lm & 4) && !(lm & 2) ? 1 : ((lm & 2) && !(lm & 4) ? -1 : 0));
      mesh.userData.shifted = sign;
      if (!sign) return;
      const e = mesh.matrixWorld.elements;
      e[12] += sign * sh.x; e[13] += sign * sh.y; e[14] += sign * sh.z;
    };
    mesh.onAfterRender = () => {
      const sign = mesh.userData.shifted;
      if (!sign) return;
      const sh = c.shift, e = mesh.matrixWorld.elements;
      e[12] -= sign * sh.x; e[13] -= sign * sh.y; e[14] -= sign * sh.z;
      mesh.userData.shifted = 0;
    };
    c.group.add(mesh);
    return mesh;
  };
  const meshesFor = (tex) => (mode === "mono" ? [planeMesh(tex, 0)] : [planeMesh(tex, 1), planeMesh(tex, 2)]);

  c.ready = new Promise((resolve) => {
    if (kind === "video") {
      const v = document.createElement("video");
      v.loop = true;
      v.muted = false;               // the page's click is the user gesture
      v.playsInline = true;
      v.crossOrigin = "anonymous";
      v.preload = "auto";
      v.src = item.url;
      c.video = v;
      c.stats = new VideoStats(v, { fps: item.fps, sourceFps: item.sourceFps, interpolated: item.interpolated, codec: item.codec }, typeof navigator !== "undefined" ? navigator : null, { rvfc: !PULL_FRAMES });
      c.tex = PULL_FRAMES ? pulledVideoTexture(v) : new THREE.VideoTexture(v);
      c.tex.colorSpace = THREE.SRGBColorSpace;
      c.meshes = meshesFor(c.tex);
      // The tracks are the 2D original's (a 3D copy keeps the picture only; the server streams the chosen audio
      // track of the original and reads its subtitles). onTracks: the app's dock and panel follow the choices.
      const MT = globalThis.MediaTracks;
      if (item.srcPath && MT && typeof MT.attach === "function") {
        c.tracks = MT.attach(v, { root: item.srcRoot || "", path: item.srcPath, alwaysStream: mode === "sbs" && !item.native, onChange: (s) => {
          if (c.subs) c.subs.key = null;
          if (typeof c.onTracks === "function") c.onTracks(s);
        } });
      }
      bufferShortClip(c, v, item.url);
      v.addEventListener("loadedmetadata", () => {
        // Sound only: the browser dropped a video track it cannot decode.
        if (!v.videoWidth) c.failed = mode === "mono" ? "This browser cannot decode this video." : "This browser cannot decode the 3D video (HEVC).";
        if (!c.metaAspect) c.aspect = mode === "mono" ? turnedMonoAspect(v.videoWidth, v.videoHeight, turn) : eyeAspect(0, 0, v.videoWidth, v.videoHeight);
        resolve();
      }, { once: true });
      v.addEventListener("error", () => {
        c.failed = mode === "mono" ? "The video could not be loaded or decoded." : "The 3D video could not be loaded or decoded.";
        resolve();
      }, { once: true });
    } else {
      const fail = () => {
        c.failed = mode === "mono" ? "The picture could not be loaded." : "The 3D picture could not be loaded.";
        resolve();
      };
      const still = (url, revoke) => {
        new THREE.TextureLoader().load(url, (tex) => {
          if (revoke) URL.revokeObjectURL(url);
          tex.colorSpace = THREE.SRGBColorSpace;
          tex.anisotropy = renderer.capabilities.getMaxAnisotropy();
          c.tex = tex;
          if (!c.metaAspect && tex.image) c.aspect = mode === "mono" ? turnedMonoAspect(tex.image.width, tex.image.height, turn) : eyeAspect(0, 0, tex.image.width, tex.image.height);
          c.meshes = meshesFor(tex);
          resolve();
        }, undefined, () => { if (revoke) URL.revokeObjectURL(url); fail(); });
      };
      openAnimation(item.url).then((r) => {
        if (r && r.anim) {
          const a = r.anim;
          const tex = new THREE.CanvasTexture(a.canvas);
          tex.colorSpace = THREE.SRGBColorSpace;
          tex.anisotropy = renderer.capabilities.getMaxAnisotropy();
          c.tex = tex;
          c.anim = a;
          if (!c.metaAspect) c.aspect = mode === "mono" ? turnedMonoAspect(a.canvas.width, a.canvas.height, turn) : eyeAspect(0, 0, a.canvas.width, a.canvas.height);
          c.meshes = meshesFor(tex);
          D("animated picture", a.count, "frames");
          resolve();
        } else if (r && r.blob) still(URL.createObjectURL(r.blob), true);   // fetched already, not animated
        else still(item.url, false);
      }, (e) => { D("animation decode failed", String(e && e.message || e)); still(item.url, false); });
    }
  });
  return c;
}

const RVFC_STALL_MS = 300;

// Advance an animated picture: once the current frame's delay has run out, decode the next one (async, one at a
// time) into the canvas and flag every texture over it for upload. A slow decode delays the frame, it never skips.
function tickAnimation(c) {
  const a = c.anim;
  if (!a || a.closed || a.pending) return;
  const now = performance.now();
  if (!a.due) { a.due = now + a.delay; return; }
  if (now < a.due) return;
  a.pending = true;
  const next = (a.index + 1) % a.count;
  a.decoder.decode({ frameIndex: next }).then((r) => {
    const f = r.image;
    if (!a.closed) {
      a.ctx.clearRect(0, 0, a.canvas.width, a.canvas.height);
      a.ctx.drawImage(f, 0, 0, a.canvas.width, a.canvas.height);
      a.index = next;
      a.delay = frameDelayMs(f.duration);
      const t = performance.now();
      a.due = Math.max(a.due + a.delay, t);          // keep the GIF's own pace, but never queue a burst after a stall
      if (c.tex) c.tex.needsUpdate = true;
      for (const tx of c.textures) tx.needsUpdate = true;
    }
    f.close();
    a.pending = false;
  }, (e) => {
    a.pending = false;
    a.closed = true;                                 // keep the frame on show, stop trying
    try { a.decoder.close(); } catch (e2) { /* already closed */ }
    D("animation frame failed", String(e && e.message || e));
  });
}

export function createStereoScreen({ renderer, item, onStatus, dist = DEFAULT_DISTANCE }) {
  const status = typeof onStatus === "function" ? onStatus : () => {};
  const content = makeContent(item, renderer);
  const group = new THREE.Group();            // positioned at the head on recenter, rotated by yaw (and the X-held tilt)
  group.rotation.order = "YXZ";              // pitch about the yawed frame's own horizontal axis
  const aim = new THREE.Group();              // turned towards the stage's centre (a place's window or screen); ahead without one
  aim.rotation.order = "YXZ";
  aim.add(content.group);
  group.add(aim);
  // The place's stage: the distance range, the largest picture (tangents of the half angles) and the direction.
  const stage = { lo: MIN_DISTANCE, hi: MAX_DISTANCE, tanW: Infinity, tanH: Infinity, locked: false, fill: false };
  /* Floating: a screen of the viewer's own. Its place is the direction it is in (aim), its distance, its own rotation
   * against facing the viewer (content.group's quaternion) and a size factor. Held by a grip while that hand's ray is
   * on it, it follows the hand rigidly - position and rotation, its physical size unchanged - like a picked-up object. */
  const fl = { on: false, size: 1, grab: null };
  const gq = new THREE.Quaternion(), gq2 = new THREE.Quaternion(), gp = new THREE.Vector3(), gp2 = new THREE.Vector3();
  let move = null;                            // { from, to, t, dur, lo, hi } while the screen glides to another distance
  // A glide into another place's range starts outside it: the range is the union of both until the glide ends.
  const endMove = () => {
    if (!move) return;
    stage.lo = move.lo; stage.hi = move.hi;
    input.setRange(stage.lo, stage.hi);
    move = null;
  };
  let depthK = -1, depthTarget = 0, depthEase = false;   // 1 / the distance the picture converges at; target metres (0 = unmodified); easing to it
  const eyeA = new THREE.Vector3(), eyeB = new THREE.Vector3();
  const input = createController({ dist });
  let everyFrame = false;
  let scale = 1;                              // V2d: the slider's size factor, composes with the distance (and the picture zoom, a texture window)
  const state = { pan: { x: 0, y: 0 }, yaw: 0, grips: new Map(), mounted: false, disposed: false, zoomShown: 1, rvfcShown: 0, rvfcAt: 0, rvfcTime: -1 };
  const inv = new THREE.Quaternion();
  const tmp = new THREE.Vector3();
  const invWorld = new THREE.Matrix4();
  const rayO = new THREE.Vector3();
  const rayP = new THREE.Vector3();
  // Where a hand's ray meets the screen, in screen fractions from its centre (-0.5..0.5, +y up), or null when the
  // ray points away from it or along it. content.group is a 1x1 plane scaled to the screen, so its local frame is
  // exactly those fractions. Off the screen the point is clamped to its edge.
  const pointAt = (hand, clampToEdge = true) => {
    if (!hand || !hand.origin || !hand.dir) return null;
    content.group.updateWorldMatrix(true, false);
    invWorld.copy(content.group.matrixWorld).invert();
    rayO.copy(hand.origin).applyMatrix4(invWorld);
    rayP.copy(hand.origin).add(hand.dir).applyMatrix4(invWorld);
    const dz = rayP.z - rayO.z;
    if (!(Math.abs(dz) > 1e-9)) return null;
    const t = -rayO.z / dz;
    if (!(t > 0)) return null;
    const x = rayO.x + (rayP.x - rayO.x) * t;
    const y = rayO.y + (rayP.y - rayO.y) * t;
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    if (!clampToEdge) return Math.abs(x) <= 0.5 && Math.abs(y) <= 0.5 ? { x, y } : null;
    return { x: Math.min(0.5, Math.max(-0.5, x)), y: Math.min(0.5, Math.max(-0.5, y)) };
  };

  const usedScale = () => stageScale(scale, content.aspect, stage.tanW, stage.tanH, stage.fill) * (fl.on ? fl.size : 1);
  // Grab: remember the screen's pose in the hand's frame; each frame put it back there and read direction, distance
  // and own rotation off the result. The distance stays inside the range; the size factor keeps the physical size.
  const startGrab = (hand) => {
    if (!hand || !hand.quat) return false;
    endMove();
    content.group.updateWorldMatrix(true, false);
    content.group.getWorldPosition(gp);
    content.group.getWorldQuaternion(gq);
    gq2.copy(hand.quat).invert();
    fl.grab = { id: hand.id, pos: gp.clone().sub(hand.origin).applyQuaternion(gq2), quat: gq2.clone().multiply(gq) };
    return true;
  };
  const followGrab = (hand) => {
    const g = fl.grab;
    gp.copy(g.pos).applyQuaternion(hand.quat).add(hand.origin);          // the screen's centre, world
    gq.copy(hand.quat).multiply(g.quat);                                  // its orientation, world
    group.updateWorldMatrix(true, false);
    group.getWorldQuaternion(gq2).invert();
    gp2.setFromMatrixPosition(group.matrixWorld);
    gp.sub(gp2).applyQuaternion(gq2);                                     // in the recentred frame
    const d = gp.length();
    if (!(d > 1e-3)) return;
    const nd = clampDistance(d, stage.lo, stage.hi);
    aim.rotation.set(Math.asin(Math.max(-1, Math.min(1, gp.y / d))), Math.atan2(-gp.x, -gp.z), 0);
    aim.updateWorldMatrix(true, false);
    aim.getWorldQuaternion(gq2).invert();
    content.group.quaternion.copy(gq2.multiply(gq));
    fl.size = Math.max(0.1, Math.min(10, fl.size * input.dist / nd));
    input.dist = nd;
    placeScreen();
  };
  const placeScreen = () => {
    const { w, h } = screenSize(content.aspect, input.dist, stage.lo, stage.hi);
    const k = usedScale();
    content.group.scale.set(w * k, h * k, 1);
    content.group.position.set(0, 0, -clampDistance(input.dist, stage.lo, stage.hi));
  };
  // Depth, once per frame: the eyes' distance from the XR cameras (63 mm without a session), the eased convergence
  // distance, and from them the offset of the panel per eye along its own horizontal axis.
  const updateDepth = (dt) => {
    const dPhys = clampDistance(input.dist, stage.lo, stage.hi);
    const want = depthTarget > 0 ? 1 / depthTarget : 1 / dPhys;
    const sh = content.shift;
    if (depthTarget <= 0 && !depthEase) { depthK = want; sh.on = false; sh.metres = 0; return; }
    depthK = depthK < 0 ? want : depthK + (want - depthK) * Math.min(1, (dt > 0 ? dt : 0) * 8);
    if (Math.abs(depthK - want) < 1e-5) { depthK = want; depthEase = false; }
    let ipd = 0.063;
    const xr = renderer.xr;
    if (xr && xr.isPresenting) {
      const cams = xr.getCamera().cameras;
      if (cams && cams.length >= 2) {
        eyeA.setFromMatrixPosition(cams[0].matrixWorld); eyeB.setFromMatrixPosition(cams[1].matrixWorld);
        const d = eyeA.distanceTo(eyeB);
        if (d > 0.04 && d < 0.09) ipd = d;
      }
    }
    const m = depthShift(ipd, dPhys, 1 / depthK);
    content.group.updateWorldMatrix(true, false);
    const e = content.group.matrixWorld.elements, len = Math.hypot(e[0], e[1], e[2]) || 1;
    sh.x = (e[0] / len) * m; sh.y = (e[1] / len) * m; sh.z = (e[2] / len) * m;
    sh.metres = m; sh.on = Math.abs(m) > 1e-6;
  };
  const applyUv = () => {
    if (content.kind === "picture") state.pan = clampPan(state.pan, input.zoom);
    state.zoomShown = clampZoom(input.zoom);
    if (content.mode === "mono") applyMonoWindow(content.meshes[0], content.kind, input.zoom, state.pan);
    else applyEyeWindows(content.meshes, content.kind, input.zoom, state.pan);
  };

  // The audio track is decided once the track list arrives (tracks-core attach). Started before that, the video
  // plays its own sound for a moment, then the follower mutes it and waits for the server's stream of the chosen
  // track: sound, a gap, sound again. So playing waits for the choice (at most 3 s) and, when the sound comes from
  // the server, for that stream to be playable (at most 4 s more); the follower then starts it with the picture.
  const audioDecided = async () => {
    const t = content.tracks;
    if (!t || !t.ready) return;
    await Promise.race([t.ready, new Promise((r) => setTimeout(r, 3000))]);
    const f = t.follower;
    if (!f || !f.external || f.ready) return;
    const until = performance.now() + 4000;
    await new Promise((res) => {
      const check = () => (state.disposed || f.ready || !f.external || performance.now() > until ? res() : setTimeout(check, 50));
      check();
    });
  };
  const play = async () => {
    if (content.kind !== "video" || !content.video) return;
    await audioDecided();
    if (state.disposed || !content.video) return;
    try { await content.video.play(); }
    catch (e) {
      // Autoplay with sound refused: start muted rather than not at all.
      content.video.muted = true;
      try { await content.video.play(); status("Playing without sound (the browser blocked audio)."); } catch (e2) { /* shown as paused */ }
    }
  };

  const screen = {
    group, content, input,
    transport: null,                          // (action) -> true when it was handled elsewhere (a watch-together room)
    get kind() { return content.kind; },
    get mode() { return content.mode; },
    get key() { return content.key; },
    get aspect() { return content.aspect; },
    get failed() { return content.failed; },
    get mounted() { return state.mounted; },
    get zoom() { return clampZoom(input.zoom); },
    get dist() { return input.dist; },
    // Where the screen is heading (the end of a glide), else where it is.
    get distTarget() { return move ? move.to : input.dist; },
    get scale() { return scale; },
    get usedScale() { return usedScale(); },
    // A place's stage: { minDistance, maxDistance, tanW, tanH } (null = the plain room) and the direction { yaw, pitch }
    // of its centre. The distance is pulled into the range; the size slider is capped at the largest picture.
    // dist: where the screen goes in that place, at once (seconds 0, or not on show yet) or as a glide from where it is.
    // st.locked: the stick does not move the screen; st.fill: the picture is as large as the place allows.
    setStage(st, dir, dist, seconds = 0) {
      const lo = st ? st.minDistance : MIN_DISTANCE, hi = st ? st.maxDistance : MAX_DISTANCE;
      stage.locked = !!(st && st.locked); stage.fill = !!(st && st.fill);
      const from = input.dist, to = clampDistance(dist === undefined ? (move ? move.to : from) : dist, lo, hi);
      stage.tanW = st ? st.tanW : Infinity; stage.tanH = st ? st.tanH : Infinity;
      aim.rotation.set(dir ? dir.pitch || 0 : 0, dir ? dir.yaw || 0 : 0, 0);
      move = null;
      if (seconds > 0 && state.mounted && !state.disposed && Math.abs(to - from) > 1e-3) {
        stage.lo = Math.min(lo, from); stage.hi = Math.max(hi, from);
        input.setRange(stage.lo, stage.hi);
        move = { from, to, t: 0, dur: seconds, lo, hi };
      } else {
        stage.lo = lo; stage.hi = hi;
        input.setRange(lo, hi);
        input.dist = to;
      }
      if (state.mounted && !state.disposed) placeScreen();
    },
    setAim(dir) { aim.rotation.set(dir ? dir.pitch || 0 : 0, dir ? dir.yaw || 0 : 0, 0); },
    // Floating on/off. pose = { yaw, pitch, rot: [x, y, z, w], size } (settings.js normalizeFloat) puts it where the
    // viewer left it; without one it faces the viewer straight ahead. Off: the stage's direction is set by setStage.
    setFloating(on, pose) {
      fl.on = !!on; fl.grab = null;
      if (fl.on && pose) {
        aim.rotation.set(pose.pitch, pose.yaw, 0);
        content.group.quaternion.set(pose.rot[0], pose.rot[1], pose.rot[2], pose.rot[3]).normalize();
        fl.size = pose.size > 0 ? pose.size : 1;
      } else {
        if (fl.on) aim.rotation.set(0, 0, 0);
        content.group.quaternion.identity();
        fl.size = 1;
      }
      if (state.mounted && !state.disposed) placeScreen();
    },
    get floating() { return fl.on; },
    get grabbing() { return !!fl.grab; },
    get floatPose() {
      const q = content.group.quaternion;
      return fl.on ? { yaw: aim.rotation.y, pitch: aim.rotation.x, rot: [q.x, q.y, q.z, q.w], size: fl.size } : null;
    },
    // Recenter in floating mode: straight ahead again, facing the viewer (distance and size stay).
    resetFloat() {
      if (!fl.on) return;
      fl.grab = null;
      aim.rotation.set(0, 0, 0);
      content.group.quaternion.identity();
      if (state.mounted && !state.disposed) placeScreen();
    },
    // The distance, at once (seconds 0) or as a glide; the stick takes over at any time.
    setDist(d, seconds = 0) {
      const to = clampDistance(d, stage.lo, stage.hi);
      endMove();
      if (seconds > 0 && state.mounted && Math.abs(to - input.dist) > 1e-3) move = { from: input.dist, to, t: 0, dur: seconds, lo: stage.lo, hi: stage.hi };
      else { input.dist = to; if (state.mounted && !state.disposed) placeScreen(); }
    },
    // Depth: the distance in metres the picture converges at; 0 = unmodified (the panel's own distance). Eased.
    setDepth(metres) {
      const m = Number.isFinite(metres) && metres > 0 ? metres : 0;
      if (m !== depthTarget) { depthTarget = m; depthEase = true; }
    },
    get depth() { return depthTarget; },
    // The offset of the panel per eye in metres right now (+ = apart; tests, diagnostics).
    get depthShift() { return content.shift.on ? content.shift.metres : 0; },
    // The screen's current size in metres (tests, diagnostics).
    get size() { return { w: content.group.scale.x, h: content.group.scale.y }; },
    // V2d: uniform size factor (aspect and centre unchanged); the live distance and the picture zoom/pan are untouched.
    setScale(f) {
      scale = Number.isFinite(f) && f > 0 ? f : 1;
      if (state.mounted && !state.disposed) placeScreen();
    },
    get yaw() { return state.yaw; },
    ready: content.ready,
    // The file this screen asked the server for (tests, diagnostics).
    get requestedUrl() { return content.requested; },
    mount() {
      if (state.mounted || content.failed || state.disposed) return;
      state.mounted = true;
      placeScreen();
      applyUv();
      play();
    },
    play,
    // Recenter: the screen in front of the head, level with it, facing it. Returns the pose (the app
    // moves its own furniture - dock, HUD - to the same frame).
    recenter(head, forward) {
      const pose = recenterPose(head, forward, input.dist, state.yaw);
      state.yaw = pose.yaw;
      group.position.set(pose.x, pose.y, pose.z);
      group.rotation.set(0, pose.yaw, 0);
      return pose;
    },
    setPose(pose) {
      state.yaw = pose.yaw;
      group.position.set(pose.x, pose.y, pose.z);
      group.rotation.set(pose.pitch || 0, pose.yaw, pose.roll || 0);
    },
    /* One frame: hands = [{ id, axes, buttons, origin, dir }]. Returns the actions the app has to
     * handle itself ({type: "recenter" | "exit" | "next"}). */
    // V2c: flag the video texture for upload on every frame update() runs (an XR frame) while the video plays, instead
    // of only when three.js' own requestVideoFrameCallback fires. Default off.
    setEveryFrame(on) { everyFrame = !!on; },
    update({ dt, hands, suppressToggle = false }) {
      if (content.anim && state.mounted) tickAnimation(content);
      if (content.tracks && state.mounted) updateSubtitles(content, clampDistance(input.dist, stage.lo, stage.hi), renderer);
      const v = content.video;
      if (v && !v.paused && v.readyState >= 2) {
        // requestVideoFrameCallback follows the PAGE's rendering, which can stop for the whole session (SteamVR on a
        // PC, the browser window not on show): the sound plays and the screen stays black. When it has been quiet
        // for a while, upload from here, once per new video time.
        const now = performance.now();
        const shown = content.stats ? content.stats.presented : 0;
        if (shown !== state.rvfcShown || !state.rvfcAt) { state.rvfcShown = shown; state.rvfcAt = now; }
        const stalled = now - state.rvfcAt > RVFC_STALL_MS && v.currentTime !== state.rvfcTime;
        if (everyFrame || stalled) {
          state.rvfcTime = v.currentTime;
          const up = content.uploaded;
          for (let i = 0; i < up.length; i += 1) up[i].needsUpdate = true;
        }
      } else if (state.rvfcAt) state.rvfcAt = 0;
      // PULL_FRAMES: upload every frame the video plays (each upload makes Chromium pick the frame due now), and once
      // after a seek or the first data while paused.
      if (PULL_FRAMES && v && v.readyState >= 2 && (!v.paused || v.currentTime !== content.pullTime)) {
        content.pullTime = v.currentTime;
        const up = content.uploaded;
        for (let i = 0; i < up.length; i += 1) up[i].needsUpdate = true;
      }
      // GPU-cost experiment ?forceup=1: re-upload the (paused) video texture every frame. Chromium caches the
      // converted frame, so only the copy into the WebGL texture runs - splits the conversion from the copy.
      if (FORCE_UPLOAD && v && v.paused) {
        const up = content.uploaded;
        for (let i = 0; i < up.length; i += 1) up[i].needsUpdate = true;
      }
      // GPU-cost experiment ?noup=1: after the first upload, freeze the texture's version so three.js never uploads
      // again - the video keeps playing and decoding, nothing is converted. Splits the decoder from the conversion.
      if (NO_UPLOAD && content.stats && content.stats.texCount > 0) {
        const up = content.uploaded;
        for (let i = 0; i < up.length; i += 1) {
          if (!up[i].__frozen) { up[i].__frozen = true; const ver = up[i].version; Object.defineProperty(up[i], "version", { get: () => ver, set: () => {}, configurable: true }); }
        }
      }
      // Upload a new video frame here, before renderer.render() opens the eye-buffer render pass. Left to three.js
      // the upload happens mid-render (when the screen's material is bound): the copy cannot run inside that pass, so
      // the GPU stored and reloaded the whole 4096x2160 colour+depth buffer every frame (Steam Frame, Turnip trace
      // 2026-11-10: a 3.2 ms + a 1.9 ms pass instead of one). initTexture uploads only when the version changed.
      // ?preup=0 turns it off for comparison.
      if (PRE_UPLOAD && v && renderer.initTexture) {
        const up = content.uploaded;
        for (let i = 0; i < up.length; i += 1) renderer.initTexture(up[i]);
      }
      const pass = [];
      if (!state.mounted) return pass;
      if (move) {
        move.t += dt > 0 ? dt : 0;
        const k = Math.min(1, move.t / move.dur), e = k * k * (3 - 2 * k);
        input.dist = move.from + (move.to - move.from) * e;
        if (k >= 1) { input.dist = move.to; endMove(); }
        placeScreen();
      }
      updateDepth(dt);
      for (const a of input.update({ dt, kind: content.kind, hands, lockDistance: stage.locked || !!fl.grab })) {
        switch (a.type) {
          case "toggle":
            if (!content.video || suppressToggle) break;
            // screen.transport: a watch-together room takes the control as a command (party-vr.js) and returns true.
            if (screen.transport && screen.transport({ type: "toggle" })) break;
            if (content.video.paused) play(); else content.video.pause();
            break;
          case "seek": {
            if (!content.video) break;
            const to = seekTarget(content.video.currentTime, a.seconds, content.video.duration);
            if (!(screen.transport && screen.transport({ type: "seek", pos: to }))) content.video.currentTime = to;
            break;
          }
          case "distance": endMove(); placeScreen(); break;
          case "zoom": {
            // Zoom toward where that hand points (user, 2026-10-18), not toward the middle of the picture.
            const at = content.kind === "picture" ? pointAt(hands.find((x) => x.id === a.id)) : null;
            if (at) state.pan = zoomPanAt(state.pan, state.zoomShown, a.zoom, at);
            applyUv();
            break;
          }
          case "grip": {
            // A zoomed picture: the grip pans it (as before). Otherwise, floating: the grip picks the screen up when
            // that hand's ray is on it. In-world and not zoomed: nothing.
            const h = hands.find((x) => x.id === a.id);
            if (!a.down) {
              state.grips.delete(a.id);
              if (fl.grab && fl.grab.id === a.id) fl.grab = null;
            } else if (h && content.kind === "picture" && clampZoom(input.zoom) > 1) state.grips.set(a.id, h.origin.clone());
            else if (h && fl.on && !fl.grab && pointAt(h, false)) startGrab(h);
            break;
          }
          default: pass.push(a); break;
        }
      }
      if (fl.grab) {
        const gh = hands.find((x) => x.id === fl.grab.id);
        if (gh && gh.quat) followGrab(gh); else fl.grab = null;
      }
      // Picture pan: while a grip is held the image follows that hand.
      if (content.kind === "picture" && state.grips.size) {
        aim.updateWorldMatrix(true, false);
        aim.getWorldQuaternion(inv).invert();
        for (const h of hands) {
          const prev = state.grips.get(h.id);
          if (!prev) continue;
          tmp.copy(h.origin).sub(prev).applyQuaternion(inv);
          state.grips.set(h.id, h.origin.clone());
          const { w, h: sh } = screenSize(content.aspect, input.dist, stage.lo, stage.hi);
          const pd = panDelta(tmp.x, tmp.y, w * usedScale(), sh * usedScale(), input.zoom);
          state.pan = clampPan({ x: state.pan.x + pd.x, y: state.pan.y + pd.y }, input.zoom);
          applyUv();
        }
      }
      return pass;
    },
    // Rays against the screen are not needed (the trigger acts anywhere); the video element for tests/HUD.
    get video() { return content.video; },
    // The audio and subtitle tracks session (js/tracks-core.js attach), null for a picture. onTracks(session) is
    // called whenever the tracks load or a choice changes.
    get tracks() { return content.tracks || null; },
    set onTracks(fn) { content.onTracks = fn; },
    // V2b: frame counting for the HUD (null for a picture).
    get videoStats() { return content.stats || null; },
    dispose() {
      if (state.disposed) return;
      state.disposed = true;
      content.dispose();
      if (group.parent) group.parent.remove(group);
    },
  };
  D("screen created", content.mode, content.kind);
  return screen;
}

export { MEDIA_TIMEOUT_MS };
