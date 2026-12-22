/* The VR comfort settings (P8 V1): wall span, radius and text size, kept in localStorage - pure logic, so the
 * defaults, clamping, persistence and the settings panel's layout can be unit-tested. The panel itself is drawn by
 * ui.js; every option is a button whose id is "<row>:<value>". */
import { WALL, clamp } from "./layout.js";
import { clampDistance, DEFAULT_DISTANCE } from "../vr-logic.js";

export const SETTINGS_KEY = "atrihord.vr.settings";
export const SPANS = WALL.SPANS;                    // degrees
export const RADII = [1.5, 2, 2.5, 3];              // metres
export const TEXT_SIZES = [{ id: "S", scale: 1 }, { id: "M", scale: 1.2 }, { id: "L", scale: 1.4 }];

// hiRate: ask the XR runtime for its highest frame rate at session start (V2c); videoEveryFrame: flag the video texture
// for upload every XR frame instead of only when the browser reports a new video frame (V2c, default off).
// screenScale (V2d): the media screen's size in percent of today's size (100), range 50..150 (owner), steps of 5.
export const SCREEN_SCALE = { min: 50, max: 150, def: 100, step: 5, button: 10, presets: [50, 75, 100, 125, 150] };
export const clampScale = (p) => {
  const v = typeof p === "number" && Number.isFinite(p) ? p : SCREEN_SCALE.def;
  return Math.min(SCREEN_SCALE.max, Math.max(SCREEN_SCALE.min, Math.round(v / SCREEN_SCALE.step) * SCREEN_SCALE.step));
};
/* ---- the scenes: which backgrounds exist, their places and variants, and the Scenes picker's pages. Pure logic like the
 * rest of this file; the picker is drawn by ui.js (drawScenes) and wired in app.js, environments.js builds the scene.
 * (Kept in this file rather than a module of its own: app.js imports it statically, and a page whose asset allowlist
 * does not have a new module yet - the public share viewer between a client and a server deploy - would not start.)
 *
 *   background -> place -> variant
 *   background: Plain, Cinema, Station, Stars            (the picker's first page)
 *   place:      a viewing position inside a background   (second page; posture "upright" or "lying")
 *   variant:    what is outside, or the mood             (chips under the place cards)
 *
 * A viewer's choice is { env, place, variant }, kept with the other settings. Plain has no places: place and variant
 * are "". An unknown or removed id falls back to the first option of its level; an unknown background to Plain.
 * Every place/variant has a preview picture next to the scene files: previewName(). */
export const SCENES = [
  { id: "plain", label: "Plain", note: "Default", places: [] },
  { id: "cinema", label: "Cinema", places: [
    { id: "centre", label: "Centre seat", posture: "upright", variants: [{ id: "default", label: "Default" }] },
  ] },
  { id: "station", label: "Station", places: [
    { id: "hub", label: "Hub", posture: "upright", variants: [{ id: "default", label: "Default" }] },
    { id: "observation", label: "Observation room", posture: "upright", variants: [{ id: "day", label: "Earth by day" }] },
    { id: "bay", label: "Sleeping bay", posture: "lying", variants: [{ id: "default", label: "Default" }] },
    { id: "cinema", label: "Cinema hall", posture: "upright", variants: [{ id: "default", label: "Default" }] },
  ] },
  { id: "stars", label: "Stars", places: [
    { id: "field", label: "Open sky", posture: "upright", variants: [{ id: "default", label: "Default" }] },
  ] },
];
export const DEFAULT_SCENE = { env: "plain", place: "", variant: "" };

const byId = (list, id) => (Array.isArray(list) ? list.find((x) => x.id === id) : undefined);

// Anything -> a valid { env, place, variant } of the catalogue.
export function normalizeScene(raw, list = SCENES) {
  const r = raw && typeof raw === "object" ? raw : {};
  const env = byId(list, r.env);
  if (!env || !env.places.length) return { env: env ? env.id : DEFAULT_SCENE.env, place: "", variant: "" };
  const place = byId(env.places, r.place) || env.places[0];
  const variant = byId(place.variants, r.variant) || place.variants[0];
  return { env: env.id, place: place.id, variant: variant ? variant.id : "" };
}

export const sceneKey = (s) => `${s.env}/${s.place}/${s.variant}`;
export const sameScene = (a, b) => !!a && !!b && a.env === b.env && a.place === b.place && a.variant === b.variant;

// The preview picture of a scene, a file next to this module ("" for Plain, which is drawn as a black card).
export function previewName(scene, list = SCENES) {
  const s = normalizeScene(scene, list);
  return s.place ? `scene_${s.env}_${s.place}_${s.variant}.webp` : "";
}
// Every preview the catalogue needs: [{ env, place, variant, name }] (the preview page renders them).
export function allPreviews(list = SCENES) {
  const out = [];
  for (const e of list) for (const p of e.places) for (const v of p.variants) {
    out.push({ env: e.id, place: p.id, variant: v.id, name: `scene_${e.id}_${p.id}_${v.id}.webp` });
  }
  return out;
}

/* A click in the picker: "env:station" | "place:hub" | "variant:night" -> the new choice (unchanged for anything else).
 * Choosing the background that is already active keeps its place and variant; another one starts at its first place. */
export function chooseScene(cur, id, list = SCENES) {
  const c = normalizeScene(cur, list);
  const s = String(id), k = s.indexOf(":"), kind = s.slice(0, k), value = s.slice(k + 1);
  if (kind === "env") return value === c.env ? c : normalizeScene({ env: value }, list);
  if (kind === "place") return value === c.place ? c : normalizeScene({ env: c.env, place: value }, list);
  if (kind === "variant") return normalizeScene({ env: c.env, place: c.place, variant: value }, list);
  return c;
}

// Does a background need the second page (more than one place, or a place with more than one variant)?
export function hasPlacePage(envId, list = SCENES) {
  const env = byId(list, envId);
  return !!env && (env.places.length > 1 || env.places.some((p) => p.variants.length > 1));
}
// The page shown after a click: a background with a second page opens it, "back" returns to the first.
export function pageAfter(page, id, scene, list = SCENES) {
  const s = String(id);
  if (s === "back") return "env";
  if (s.startsWith("env:")) return hasPlacePage(normalizeScene(scene, list).env, list) ? "place" : "env";
  return page === "place" && hasPlacePage(normalizeScene(scene, list).env, list) ? "place" : "env";
}

/* What a page shows: { title, back, cards: [{ id, label, note, preview, on }], chips: [{ id, label, on }] }.
 * A background's card shows its current place (if it is the active background) or its first; a place's card likewise
 * for the variant. Chips are the variants of the active place, shown only when there is a choice. */
export function pickerModel(scene, page, list = SCENES) {
  const c = normalizeScene(scene, list);
  const env = byId(list, c.env);
  if (page === "place" && env && hasPlacePage(c.env, list)) {
    const place = byId(env.places, c.place);
    return {
      title: `Scenes  ›  ${env.label}`, back: true,
      cards: env.places.map((p) => ({
        id: `place:${p.id}`, label: p.label, note: p.posture === "lying" ? "lying" : "", on: p.id === c.place,
        preview: previewName({ env: env.id, place: p.id, variant: p.id === c.place ? c.variant : "" }, list),
      })),
      chips: place && place.variants.length > 1 ? place.variants.map((v) => ({ id: `variant:${v.id}`, label: v.label, on: v.id === c.variant })) : [],
    };
  }
  return {
    title: "Scenes", back: false,
    cards: list.map((e) => ({
      id: `env:${e.id}`, label: e.label, on: e.id === c.env,
      note: e.note || (e.places.length > 1 ? `${e.places.length} places` : (e.places.length === 1 && e.places[0].posture === "lying" ? "lying" : "")),
      preview: previewName(e.id === c.env ? c : { env: e.id }, list),
    })),
    chips: [],
  };
}

/* Layout in a width x height pixel canvas: the title strip on top (with Back at its right on the second page), the
 * cards in a centred grid (16:9 picture, a label strip under it), the variant chips in one line, Close at the bottom.
 * -> { cards: [{ id, label, note, preview, on, x, y, w, h, img: { x, y, w, h } }], buttons: [{ id, label, x, y, w, h, on }] }
 * buttons holds every hit rectangle (cards included), for hitButton. */
export function pickerLayout(model, width, height, { pad = 40 } = {}) {
  const titleH = Math.round(height * 0.15), closeH = Math.round(height * 0.11), chipH = model.chips.length ? Math.round(height * 0.085) : 0;
  const gap = 28, labelH = 62;
  const n = model.cards.length;
  const cols = n <= 3 ? Math.max(1, n) : (n === 4 ? 2 : (n <= 6 ? 3 : 4)), rows = Math.ceil(n / cols) || 1;
  const areaTop = titleH, areaH = height - titleH - closeH - pad * 1.5 - (chipH ? chipH + gap : 0);
  let cw = Math.min(400, (width - 2 * pad - gap * (cols - 1)) / cols);
  let ch = cw * 9 / 16 + labelH;
  const maxCh = (areaH - gap * (rows - 1)) / rows;
  if (ch > maxCh) { ch = maxCh; cw = (ch - labelH) * 16 / 9; }
  cw = Math.round(cw); ch = Math.round(ch);
  const y0 = Math.round(areaTop + (areaH - (rows * ch + (rows - 1) * gap)) / 2);
  const cards = model.cards.map((c, i) => {
    const r = Math.floor(i / cols), k = i % cols;
    const inRow = r === rows - 1 ? n - r * cols : cols;
    const x0 = Math.round((width - (inRow * cw + (inRow - 1) * gap)) / 2);
    const x = x0 + k * (cw + gap), y = y0 + r * (ch + gap);
    return Object.assign({}, c, { x, y, w: cw, h: ch, img: { x, y, w: cw, h: ch - labelH } });
  });
  const buttons = cards.map((c) => ({ id: c.id, label: c.label, x: c.x, y: c.y, w: c.w, h: c.h, on: c.on }));
  if (model.chips.length) {
    const m = model.chips.length, bw = Math.min(260, (width - 2 * pad - 18 * (m - 1)) / m);
    const x0 = (width - (m * bw + (m - 1) * 18)) / 2, y = height - pad - closeH - gap - chipH;
    model.chips.forEach((c, i) => buttons.push({ id: c.id, label: c.label, x: x0 + i * (bw + 18), y, w: bw, h: chipH, on: c.on, chip: true }));
  }
  if (model.back) {
    const bw = Math.round(width * 0.24), bh = Math.round(titleH * 0.56);
    buttons.push({ id: "back", label: "‹ Backgrounds", x: width - pad - bw, y: Math.round((titleH - bh) / 2), w: bw, h: bh, on: false });
  }
  const cwid = Math.round(width * 0.3);
  buttons.push({ id: "close", label: "Close", x: (width - cwid) / 2, y: height - pad - closeH, w: cwid, h: closeH, on: false });
  return { cards, buttons };
}

// env, place, variant: the scene around the viewer (the catalogue above, environments.js builds it), chosen in the
// Scenes picker and remembered with the other settings. A store from before the picker has only env: its place and
// variant become the background's first ones.
// screenMode: "world" = the screen stands where the place puts it and cannot be moved or resized (the default);
// "float" = a screen of its own that the viewer grabs, turns, moves and resizes. A place without a stage (Plain) has
// only the floating one.
export const SCREEN_MODES = ["world", "float"];
export const DEFAULTS = Object.assign({ span: 120, radius: 2, text: "S", hiRate: true, videoEveryFrame: false, screenScale: SCREEN_SCALE.def, screenMode: "world" }, DEFAULT_SCENE);

const nearest = (list, v, fallback) => {
  if (typeof v !== "number" || !Number.isFinite(v)) return fallback;
  return list.reduce((best, x) => (Math.abs(x - v) < Math.abs(best - v) ? x : best), list[0]);
};

export function normalizeSettings(raw) {
  const r = raw && typeof raw === "object" ? raw : {};
  const text = TEXT_SIZES.some((t) => t.id === r.text) ? r.text : DEFAULTS.text;
  return {
    span: nearest(SPANS, Number(r.span), DEFAULTS.span), radius: nearest(RADII, Number(r.radius), DEFAULTS.radius), text,
    hiRate: typeof r.hiRate === "boolean" ? r.hiRate : DEFAULTS.hiRate,
    videoEveryFrame: typeof r.videoEveryFrame === "boolean" ? r.videoEveryFrame : DEFAULTS.videoEveryFrame,
    screenScale: clampScale(r.screenScale),
    screenMode: SCREEN_MODES.includes(r.screenMode) ? r.screenMode : DEFAULTS.screenMode,
    ...normalizeScene(r),
  };
}

export const textScale = (s) => (TEXT_SIZES.find((t) => t.id === s.text) || TEXT_SIZES[0]).scale;

export function loadSettings(storage) {
  try { return normalizeSettings(JSON.parse(storage.getItem(SETTINGS_KEY) || "null")); } catch (e) { return normalizeSettings(null); }
}

export function saveSettings(storage, s) {
  try { storage.setItem(SETTINGS_KEY, JSON.stringify(normalizeSettings(s))); return true; } catch (e) { return false; }
}

// The rows of the panel: label plus the options (value ids are strings).
export function settingsRows(s) {
  return [
    { id: "span", label: "Wall span", options: SPANS.map((v) => ({ id: String(v), label: `${v}°`, on: s.span === v })) },
    { id: "radius", label: "Wall distance", options: RADII.map((v) => ({ id: String(v), label: `${v} m`, on: s.radius === v })) },
    { id: "text", label: "Text size", options: TEXT_SIZES.map((t) => ({ id: t.id, label: t.id, on: s.text === t.id })) },
    { id: "screen", label: "Screen size", options: SCREEN_SCALE.presets.map((v) => ({ id: String(v), label: `${v}%`, on: s.screenScale === v })) },
    { id: "hirate", label: "Highest refresh rate", options: [{ id: "on", label: "On", on: !!s.hiRate }, { id: "off", label: "Off", on: !s.hiRate }] },
    { id: "vframe", label: "Video every XR frame", options: [{ id: "on", label: "On", on: !!s.videoEveryFrame }, { id: "off", label: "Off", on: !s.videoEveryFrame }] },
  ];
}

/* Layout of the panel in a width x height pixel canvas: a title strip, one line per row (label on the left, the
 * option buttons to the right) and a Close button at the bottom. -> [{ id, label, x, y, w, h, on }] where id is
 * "span:120" or "close". */
export function settingsLayout(rows, width, height, { pad = 40 } = {}) {
  const out = [];
  const top = Math.round(height * 0.2);
  const closeH = Math.round(height * 0.14);
  const rowH = Math.round((height - top - closeH - pad * 1.5) / Math.max(1, rows.length));
  const labelW = Math.round(width * 0.3);
  rows.forEach((row, i) => {
    const y = top + i * rowH;
    const n = row.options.length;
    const gap = 18;
    const bw = Math.min(210, (width - 2 * pad - labelW - gap * (n - 1)) / n);
    const bh = Math.round(rowH * 0.7);
    row.options.forEach((o, k) => out.push({ id: `${row.id}:${o.id}`, label: o.label, x: pad + labelW + k * (bw + gap), y: y + (rowH - bh) / 2, w: bw, h: bh, on: o.on }));
  });
  const cw = Math.round(width * 0.3);
  out.push({ id: "close", label: "Close", x: (width - cw) / 2, y: height - pad - closeH, w: cw, h: closeH, on: false });
  return out;
}

// "span:150" -> a new settings object (unchanged for an unknown id).
export function applyChoice(s, id) {
  const [row, value] = String(id).split(":");
  const next = Object.assign({}, s);
  if (row === "span") next.span = nearest(SPANS, Number(value), s.span);
  else if (row === "radius") next.radius = nearest(RADII, Number(value), s.radius);
  else if (row === "text" && TEXT_SIZES.some((t) => t.id === value)) next.text = value;
  else if (row === "screen") next.screenScale = clampScale(Number(value));
  else if (row === "hirate" && (value === "on" || value === "off")) next.hiRate = value === "on";
  else if (row === "vframe" && (value === "on" || value === "off")) next.videoEveryFrame = value === "on";
  return normalizeSettings(next);
}

export { clamp };

/* ---- the screen-size slider (V2d): pure layout and mapping, drawn by ui.js, one row under the dock.
 * scaleSliderLayout(w, h) -> { label, minus, plus, track } rectangles in panel pixels. */
export function scaleSliderLayout(w, h) {
  const pad = Math.round(h * 0.18), bh = h - 2 * pad, bw = Math.round(h * 0.9), labelW = Math.round(w * 0.2), gap = Math.round(h * 0.2);
  const label = { x: pad, y: pad, w: labelW, h: bh };
  const minus = { id: "minus", x: label.x + labelW + gap, y: pad, w: bw, h: bh };
  const plus = { id: "plus", x: w - pad - bw, y: pad, w: bw, h: bh };
  const x0 = minus.x + bw + gap;
  const track = { id: "track", x: x0, y: 0, w: plus.x - gap - x0, h };
  return { label, minus, plus, track, buttons: [minus, plus, track] };
}
// Position along the track (0..1, may be outside while dragging) <-> percent.
export const scaleFromFraction = (f) => clampScale(SCREEN_SCALE.min + Math.min(1, Math.max(0, Number.isFinite(f) ? f : 0)) * (SCREEN_SCALE.max - SCREEN_SCALE.min));
export const fractionFromScale = (p) => (clampScale(p) - SCREEN_SCALE.min) / (SCREEN_SCALE.max - SCREEN_SCALE.min);
export const stepScale = (p, dir) => clampScale(clampScale(p) + (dir < 0 ? -1 : 1) * SCREEN_SCALE.button);
export const scaleLabel = (p) => `Size ${clampScale(p)} %`;

/* ---- Depth: the distance the picture converges at, set apart from where its panel is (vr-logic.js depthShift). "off" is
 * Unmodified: no shift, the panel's real distance - always offered. Chosen per place in the row under the size slider;
 * a place's stage may suggest a default, the viewer's own choice wins. metres 0 = unmodified. */
export const DEPTHS = [
  { id: "off", label: "Unmodified", metres: 0 }, { id: "3", label: "3 m", metres: 3 }, { id: "5", label: "5 m", metres: 5 },
  { id: "8", label: "8 m", metres: 8 }, { id: "15", label: "15 m", metres: 15 }, { id: "far", label: "Far", metres: 60 },
];
export const depthId = (v) => (DEPTHS.some((d) => d.id === v) ? v : "off");
export const depthMetres = (id) => (DEPTHS.find((d) => d.id === id) || DEPTHS[0]).metres;
export const DEPTH_HELP = "Depth: the picture converges as if that far away. Its size and how it shifts when you move your head stay; strong values can tire the eyes.";
// The row: a label, then one button per option. -> { label: {x, y, w, h}, buttons: [{ id: "depth:5", label, x, y, w, h, on }] }
export function depthRowLayout(w, h, active) {
  const pad = Math.round(h * 0.16), bh = h - 2 * pad, labelW = Math.round(w * 0.12), gap = Math.round(h * 0.14);
  const x0 = pad + labelW + gap, n = DEPTHS.length;
  const total = w - pad - x0 - gap * (n - 1), unit = total / (n + 0.6);          // Unmodified is the widest label
  let x = x0;
  const buttons = DEPTHS.map((d, i) => {
    const bw = i === 0 ? unit * 1.6 : unit;
    const b = { id: `depth:${d.id}`, label: d.label, x, y: pad, w: bw, h: bh, on: d.id === depthId(active) };
    x += bw + gap;
    return b;
  });
  return { label: { x: pad, y: pad, w: labelW, h: bh }, buttons };
}

/* A place's stage (environments.js returns it with the scene), made safe: where the media screen stands in that place.
 *   distance, minDistance, maxDistance  metres from the viewer; the stick stays inside, the screen starts at distance
 *   centre { x, y, z }                  the point the picture is centred on, in the scene's frame (floor y = 0, -z ahead)
 *   maxAngle { w, h }                   degrees: the picture's size as the place shows it first (in-world size 1)
 *   frame { x0, x1, y0, y1 }            optional, in the scene's frame, in the stage's plane: the whole window or wall
 *                                       the picture may grow into (the stick sizes an in-world screen, worldSizeMax)
 *   depth                               the suggested DEPTHS id
 * -> null for no stage (the plain room's behaviour). */
export function normalizeStage(raw) {
  const r = raw && typeof raw === "object" ? raw : null;
  const num = (v) => typeof v === "number" && Number.isFinite(v);
  if (!r || !num(r.distance) || !(r.distance > 0)) return null;
  const lo = num(r.minDistance) && r.minDistance > 0 ? Math.min(r.minDistance, r.distance) : Math.min(0.8, r.distance);
  const hi = num(r.maxDistance) ? Math.max(r.maxDistance, r.distance) : r.distance;
  const c = r.centre && typeof r.centre === "object" ? r.centre : {};
  const a = r.maxAngle && typeof r.maxAngle === "object" ? r.maxAngle : {};
  const f = r.frame && typeof r.frame === "object" ? r.frame : null;
  const tan = (deg) => (num(deg) && deg > 0 && deg < 179 ? Math.tan((deg * Math.PI) / 360) : Infinity);
  return {
    distance: r.distance, minDistance: lo, maxDistance: hi,
    centre: num(c.x) && num(c.y) && num(c.z) && c.z < 0 ? { x: c.x, y: c.y, z: c.z } : null,
    tanW: tan(a.w), tanH: tan(a.h), depth: depthId(r.depth),
    frame: f && num(f.x0) && num(f.x1) && num(f.y0) && num(f.y1) && f.x1 > f.x0 && f.y1 > f.y0 ? { x0: f.x0, x1: f.x1, y0: f.y0, y1: f.y1 } : null,
  };
}
/* The in-world screen's size (owner 2026-11-11): a factor on the stage's own picture, 1 = as the place shows it first.
 * The stick makes it smaller down to WORLD_SIZE_MIN and larger until the picture box covers the stage's whole frame. */
export const WORLD_SIZE_MIN = 0.3;
export function worldSizeMax(stage) {
  const f = stage && stage.frame;
  if (!f || !Number.isFinite(stage.tanW) || !Number.isFinite(stage.tanH)) return 1;
  const d = stage.distance;
  return Math.max(1, (f.x1 - f.x0) / 2 / d / stage.tanW, (f.y1 - f.y0) / 2 / d / stage.tanH);
}
export function clampWorldSize(stage, v) {
  return Math.min(worldSizeMax(stage), Math.max(WORLD_SIZE_MIN, typeof v === "number" && Number.isFinite(v) ? v : 1));
}
/* The picture box (half sizes as tangents) of an in-world screen of that size: the stage's own box scaled, held inside the frame. */
export function worldBox(stage, size) {
  const s = clampWorldSize(stage, size), f = stage.frame, d = stage.distance;
  return { tanW: Math.min(stage.tanW * s, f ? (f.x1 - f.x0) / 2 / d : Infinity), tanH: Math.min(stage.tanH * s, f ? (f.y1 - f.y0) / 2 / d : Infinity) };
}
/* Where a picture of w x h metres is centred: on the stage's centre, pushed just far enough to stay inside the frame. */
export function worldCentre(stage, w, h) {
  const c = stage.centre || { x: 0, y: 0, z: -stage.distance }, f = stage.frame;
  if (!f) return c;
  const fit = (v, lo, hi, size) => (size >= hi - lo ? (lo + hi) / 2 : Math.min(hi - size / 2, Math.max(lo + size / 2, v)));
  return { x: fit(c.x, f.x0, f.x1, w), y: fit(c.y, f.y0, f.y1, h), z: c.z };
}
// The direction from an eye eyeY above the scene's floor to the stage's centre: { yaw, pitch } in radians (0, 0 = ahead).
export function stageAim(stage, eyeY) {
  const c = stage && stage.centre;
  if (!c) return { yaw: 0, pitch: 0 };
  const ey = typeof eyeY === "number" && Number.isFinite(eyeY) ? eyeY : 1.25;
  return { yaw: Math.atan2(-c.x, -c.z), pitch: Math.atan2(c.y - ey, Math.hypot(c.x, c.z)) };
}

/* ---- the screen's front-back position (V2d): its distance from the viewer, kept in localStorage under a versioned key so the
 * next item - in the next session, after the browser was closed - opens at the same effective size (slider percent x
 * distance size). The picture zoom is deliberately NOT stored (per item / session as before), nor left-right/up-down.
 * Clamped on load; anything corrupt falls back to the default. */
export const VIEW_KEY = "atrihord.vr.view.v1";
/* Per place (key "<background>/<place>", or "plain"): places[key] = { depth?, float?, size? }. depth is the id of a DEPTHS
 * option; float is where the viewer put the floating screen there (normalizeFloat). The floating screen's distance is
 * the top-level dist in every place; an in-world screen stands at its stage's distance and stores nothing. (dist per
 * place is still read from older stores and ignored.) */
// A floating screen's place relative to the recentred frame: the direction it is in (yaw, pitch, radians), its own
// rotation against facing the viewer (a quaternion [x, y, z, w]) and a size factor. -> null for anything unusable.
export function normalizeFloat(raw) {
  const r = raw && typeof raw === "object" ? raw : null;
  const num = (v) => typeof v === "number" && Number.isFinite(v);
  if (!r || !num(r.yaw) || !num(r.pitch) || !Array.isArray(r.rot) || r.rot.length !== 4 || !r.rot.every(num)) return null;
  const len = Math.hypot(r.rot[0], r.rot[1], r.rot[2], r.rot[3]);
  if (!(len > 1e-6)) return null;
  return {
    yaw: Math.max(-Math.PI, Math.min(Math.PI, r.yaw)), pitch: Math.max(-1.5, Math.min(1.5, r.pitch)),
    rot: r.rot.map((v) => v / len), size: num(r.size) ? Math.max(0.1, Math.min(10, r.size)) : 1,
  };
}
export function normalizeView(raw) {
  const r = raw && typeof raw === "object" ? raw : {};
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : NaN);
  const places = {};
  const src = r.places && typeof r.places === "object" ? r.places : {};
  for (const key of Object.keys(src).slice(0, 64)) {
    const p = src[key];
    if (key.length > 80 || !p || typeof p !== "object") continue;
    const o = {};
    if (!Number.isNaN(num(p.dist)) && p.dist > 0 && p.dist <= 100) o.dist = p.dist;
    if (DEPTHS.some((d) => d.id === p.depth)) o.depth = p.depth;
    const f = normalizeFloat(p.float);
    if (f) o.float = f;
    if (!Number.isNaN(num(p.size)) && p.size > 0 && p.size <= 20) o.size = p.size;      // the in-world screen's size factor
    if (o.dist !== undefined || o.depth !== undefined || o.float || o.size !== undefined) places[key] = o;
  }
  return { dist: clampDistance(Number.isNaN(num(r.dist)) ? DEFAULT_DISTANCE : num(r.dist)), places };
}
export function loadView(storage) {
  try { const raw = JSON.parse(storage.getItem(VIEW_KEY) || "null"); return raw && raw.v === 1 ? normalizeView(raw) : normalizeView(null); } catch (e) { return normalizeView(null); }
}
export function saveView(storage, v) {
  try { storage.setItem(VIEW_KEY, JSON.stringify(Object.assign({ v: 1 }, normalizeView(v)))); return true; } catch (e) { return false; }
}
