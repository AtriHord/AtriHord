/* The station background (Settings > Background > Station): the observation room of an orbital station. The viewer
 * stands in a dark eight-sided room; the media screen floats in the big central window, angled side windows left and
 * right look along the station's arms, a skylight above shows the Milky Way and the sun, Earth passes below.
 * Contract: see environments.js. Six draw calls:
 *   room      everything inside, one merged mesh, lighting baked per vertex (earthshine through the windows, sunlight
 *             through the skylight and the central window, the media screen, the lamps)
 *   gauges    the animated bars of the two displays on the rear corner walls
 *   exterior  the station's arms: trusses, solar wings, radiators, a module, a spacecraft keeping station; baked
 *   sky       the Milky-Way band (texture) and the sun, additive
 *   stars     twinkling points
 *   earth     the visible cap of the globe with clouds and the atmosphere's rim
 * Nothing that moves or blinks lies within about 100 degrees of straight ahead (a field of view of up to 150 degrees
 * plus head turning), except the slow drift of the Earth and the stars' twinkle: all lights are steady, the console
 * under the window is dark, the gauges are behind the viewer.
 * Sky, stars and Earth are drawn at infinity: their vertices are directions (the camera's position is ignored) and
 * land on the far plane, after the room, so only the pixels seen through the windows are shaded and nothing can clip.
 * Textures: station_sky.webp (ground band + Milky Way) and station_clouds.webp, both next to this file. */
import * as THREE from "../vendor/three.module.min.js";
import { rng, lin, pointLight, dirLight, createBuilder, bakedMaterial, starField } from "./env_common.js";

const V = (x, y, z) => new THREE.Vector3(x, y, z);
const DEG = Math.PI / 180;
const UP = V(0, 1, 0);

// ---- the room's plan (metres; the viewer at the origin facing -Z, floor y = 0)
const ZF = -2.2, XF = 2.35;            // front wall: z, half width
const ZS = -0.5, XS = 3.5;             // where the angled walls meet the side walls
const ZC = 1.5;                        // where the side walls end
const ZB = 3.0, XB = 1.6;              // back wall: z, half width
const HF = 2.9, CEIL = 3.3;            // roof height at the front wall / from ZS backwards (the skylight slope between)
const roofY = (z) => (z >= ZS ? CEIL : HF + ((z - ZF) / (ZS - ZF)) * (CEIL - HF));
const halfWidth = (z) => (z < ZS ? XF + ((z - ZF) / (ZS - ZF)) * (XS - XF) : z < ZC ? XS : XS + ((z - ZC) / (ZB - ZC)) * (XB - XS));

// ---- the sky
export const SUN = V(0.22, 0.86, -0.46).normalize();                       // seen through the skylight
const EARTH_RHO = 80 * DEG;                                          // angular radius of the globe
const EARTH_TILT = 5 * DEG;                                          // the globe's centre is tipped forward: horizon higher in front
const NADIR = V(0, -Math.cos(EARTH_TILT), -Math.sin(EARTH_TILT));
const GALAXY = V(-0.3, 0.8, -0.52).normalize();                      // the galactic centre, up left in the skylight
const SKY_R = 50;
const ATLAS_GROUND_ROWS = 352 / 512;                                 // station_sky.webp: the ground band on top, the Milky Way below
const GROUND_LAT = 12, GROUND_LON = (2 * GROUND_LAT * 1024) / 352;   // degrees the ground band covers (v, and one u period)
const CLOUD_DEG = 35;                                                // degrees one cloud tile covers

export const hash2 = (i, j) => {
  let n = (Math.imul(i | 0, 374761393) + Math.imul(j | 0, 668265263)) | 0;
  n = Math.imul(n ^ (n >>> 13), 1274126177);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
};

/* Shapes on top of a builder: every surface is given the direction it faces, so winding never matters. */
export function shapes(b) {
  const e1 = V(0, 0, 0), e2 = V(0, 0, 0), nn = V(0, 0, 0), mid = V(0, 0, 0);
  const q = [V(0, 0, 0), V(0, 0, 0), V(0, 0, 0), V(0, 0, 0)];
  const tone = new THREE.Color();
  const lookAt = (look, p) => {
    if (!look.tone) return look;
    tone.copy(lin(look.albedo)).multiplyScalar(look.tone(p));
    return { albedo: tone, emit: look.emit, emitChannel: look.emitChannel };
  };
  const S = {
    /* A flat quad A-B-C-D facing `facing`, split into cells of about `cell` metres so the baked light is smooth. */
    patch(A, B, C, D, look, facing, cell = 0.3) {
      e1.subVectors(B, A); e2.subVectors(D, A); nn.crossVectors(e1, e2);
      if (nn.dot(facing) < 0) { const t = B; B = D; D = t; }
      const nu = Math.max(1, Math.ceil(Math.max(A.distanceTo(B), D.distanceTo(C)) / cell));
      const nv = Math.max(1, Math.ceil(Math.max(A.distanceTo(D), B.distanceTo(C)) / cell));
      const at = (o, s, t) => o.set(0, 0, 0).addScaledVector(A, (1 - s) * (1 - t)).addScaledVector(B, s * (1 - t)).addScaledVector(C, s * t).addScaledVector(D, (1 - s) * t);
      for (let i = 0; i < nu; i += 1) for (let j = 0; j < nv; j += 1) {
        at(q[0], i / nu, j / nv); at(q[1], (i + 1) / nu, j / nv); at(q[2], (i + 1) / nu, (j + 1) / nv); at(q[3], i / nu, (j + 1) / nv);
        at(mid, (i + 0.5) / nu, (j + 0.5) / nv);
        b.quad(q[0], q[1], q[2], q[3], lookAt(look, mid));
      }
    },
    /* A box with its own axes (unit vectors ux, uy, uz) and half sizes; skip faces with "+x,-y". */
    obox(c, ux, uy, uz, hx, hy, hz, look, opts = {}) {
      const skip = opts.skip || "", cell = opts.cell || 0.3;
      const face = (id, n, hn, u, hu, v, hv) => {
        if (skip.includes(id)) return;
        const o = c.clone().addScaledVector(n, hn);
        const P = (s, t) => o.clone().addScaledVector(u, s * hu).addScaledVector(v, t * hv);
        S.patch(P(-1, -1), P(1, -1), P(1, 1), P(-1, 1), look, n, cell);
      };
      face("+x", ux, hx, uz, hz, uy, hy); face("-x", ux.clone().negate(), hx, uz, hz, uy, hy);
      face("+y", uy, hy, ux, hx, uz, hz); face("-y", uy.clone().negate(), hy, ux, hx, uz, hz);
      face("+z", uz, hz, ux, hx, uy, hy); face("-z", uz.clone().negate(), hz, ux, hx, uy, hy);
    },
    /* An axis-aligned box from its centre and full sizes. */
    box(x, y, z, w, h, d, look, opts) { S.obox(V(x, y, z), V(1, 0, 0), UP, V(0, 0, 1), w / 2, h / 2, d / 2, look, opts); },
    /* A bar from a to b, w wide and h high (h along `up`). */
    bar(a, b2, w, h, look, up = UP, opts = {}) {
      const ux = b2.clone().sub(a), len = ux.length(); ux.normalize();
      const ref = Math.abs(ux.dot(up)) > 0.95 ? V(1, 0, 0) : up;
      const uz = V(0, 0, 0).crossVectors(ux, ref).normalize(), uy = V(0, 0, 0).crossVectors(uz, ux).normalize();
      S.obox(a.clone().add(b2).multiplyScalar(0.5), ux, uy, uz, len / 2, h / 2, w / 2, look, { cell: opts.cell || 1e9, skip: opts.skip });
    },
    /* A cylinder or cone from p0 (radius r0) to p1 (r1). look.tint(i, j) -> scale per side i and segment j. */
    cyl(p0, p1, r0, r1, look, o = {}) {
      // round ones (12 sides and more) get twice the sides and smooth shading; fewer sides are meant as polygons
      const asked = o.sides || 12, round = asked >= 12, sides = round ? asked * 2 : asked;
      const segs = o.segs || 1, caps = o.caps == null ? "01" : o.caps, phase = o.phase || 0;
      const w = p1.clone().sub(p0).normalize();
      const u = V(0, 0, 0).crossVectors(Math.abs(w.y) > 0.9 ? V(1, 0, 0) : UP, w).normalize(), v = V(0, 0, 0).crossVectors(w, u);
      const P = (i, t) => {
        const a = phase + (i / sides) * Math.PI * 2, r = r0 + (r1 - r0) * t;
        return p0.clone().lerp(p1, t).addScaledVector(u, Math.cos(a) * r).addScaledVector(v, Math.sin(a) * r);
      };
      const albedo = lin(look.albedo);
      const N = (i) => { const a = phase + (i / sides) * Math.PI * 2; return V(0, 0, 0).addScaledVector(u, Math.cos(a)).addScaledVector(v, Math.sin(a)); };
      for (let j = 0; j < segs; j += 1) for (let i = 0; i < sides; i += 1) {
        const lk = look.tint ? { albedo: tone.copy(albedo).multiplyScalar(look.tint(round ? i >> 1 : i, j)), emit: look.emit, emitChannel: look.emitChannel } : look;
        const A = P(i, j / segs), B = P(i + 1, j / segs), C = P(i + 1, (j + 1) / segs), D = P(i, (j + 1) / segs);
        if (round) b.quadN(A, B, C, D, N(i), N(i + 1), N(i + 1), N(i), lk);
        else b.quad(A, B, C, D, lk);
      }
      const capLook = o.capLook || look;
      for (let i = 0; i < sides; i += 1) {
        if (caps.includes("0") && r0 > 0) b.tri(p0, P(i + 1, 0), P(i, 0), capLook);
        if (caps.includes("1") && r1 > 0) b.tri(p1, P(i, 1), P(i + 1, 1), capLook);
      }
    },
  };
  return S;
}

// ---------------------------------------------------------------- the room

/* The room is convex: its bounding planes (inward normals) serve the ambient occlusion and tell whether a point
 * sees the sun through one of the openings. */
function roomPlanes() {
  const plane = (n, p) => ({ n: n.normalize(), d: n.dot(p), open: null });
  const slopeLen = Math.hypot(ZS - ZF, CEIL - HF);
  const slopeDir = V(0, (CEIL - HF) / slopeLen, (ZS - ZF) / slopeLen);
  const P = {
    floor: plane(V(0, 1, 0), V(0, 0, 0)),
    ceil: plane(V(0, -1, 0), V(0, CEIL, 0)),
    slope: plane(V(0, -(ZS - ZF), CEIL - HF), V(0, HF, ZF)),
    front: plane(V(0, 0, 1), V(0, 0, ZF)),
    back: plane(V(0, 0, -1), V(0, 0, ZB)),
    left: plane(V(1, 0, 0), V(-XS, 0, 0)),
    right: plane(V(-1, 0, 0), V(XS, 0, 0)),
    angL: plane(V(ZS - ZF, 0, XS - XF), V(-XF, 0, ZF)),
    angR: plane(V(-(ZS - ZF), 0, XS - XF), V(XF, 0, ZF)),
    chamL: plane(V(ZB - ZC, 0, -(XS - XB)), V(-XS, 0, ZC)),
    chamR: plane(V(-(ZB - ZC), 0, -(XS - XB)), V(XS, 0, ZC)),
  };
  // openings: O centre on the inner face, u / v in the plane with u x v = the inward normal, half sizes
  const wallU = (pl) => V(pl.n.z, 0, -pl.n.x);
  P.front.open = { O: V(0, 1.625, ZF), u: V(1, 0, 0), v: UP.clone(), hw: 2.12, hh: 1.125 };
  const angLen = Math.hypot(XS - XF, ZS - ZF);
  for (const [pl, sx] of [[P.angL, -1], [P.angR, 1]]) {
    pl.open = { O: V(sx * (XF + XS) / 2, 1.5, (ZF + ZS) / 2), u: wallU(pl), v: UP.clone(), hw: angLen / 2 - 0.27, hh: 1.2 };
  }
  P.slope.open = { O: V(0, (HF + CEIL) / 2, (ZF + ZS) / 2), u: V(1, 0, 0), v: slopeDir, hw: 1.75, hh: slopeLen / 2 - 0.2 };
  P.slopeLen = slopeLen; P.slopeDir = slopeDir; P.angLen = angLen;
  P.list = [P.floor, P.ceil, P.slope, P.front, P.back, P.left, P.right, P.angL, P.angR, P.chamL, P.chamR];
  return P;
}

function buildRoom(P) {
  const tmp = V(0, 0, 0);
  // ambient occlusion: a surface darkens towards every other wall, floor and ceiling it meets
  const ao = (p, n) => {
    let f = 1;
    for (const pl of P.list) {
      const dist = pl.n.dot(p) - pl.d;
      if (n.dot(pl.n) > 0.7 || dist > 0.7 || dist < -0.4) continue;
      const s = Math.max(0, dist) / 0.7;                            // just outside (reveals, floor under a wall): as at the wall
      f *= 0.5 + 0.5 * s * (2 - s);
    }
    return Math.max(0.3, f);
  };
  // the sun reaches a point if the ray towards it leaves the room through an opening; a few rays give a soft edge
  const sunRays = [SUN];
  for (const [dx, dz] of [[0.05, 0], [-0.05, 0], [0, 0.05], [0, -0.05]]) sunRays.push(SUN.clone().add(V(dx, 0, dz)).normalize());
  const through = (p, s, n) => {
    let best = Infinity, hit = null;
    for (const pl of P.list) {
      const dist = pl.n.dot(p) - pl.d;
      if (dist < -0.01) return n.y > 0.5 ? 0 : 1;                   // outside: the reveals see the sun, the floor under a wall does not
      const ns = pl.n.dot(s);
      if (ns >= -1e-6) continue;
      const t = dist / -ns;
      if (t < best) { best = t; hit = pl; }
    }
    if (!hit || !hit.open) return 0;
    const o = hit.open;
    tmp.copy(p).addScaledVector(s, best).sub(o.O);
    return Math.abs(tmp.dot(o.u)) < o.hw && Math.abs(tmp.dot(o.v)) < o.hh ? 1 : 0;
  };
  const sunVis = (p, n) => { let k = 0; for (const s of sunRays) k += through(p, s, n); return k / sunRays.length; };

  const lights = [];
  const sun = dirLight(SUN.x, SUN.y, SUN.z, 0xfff1dc, 3.2);
  sun.vis = sunVis;
  lights.push(sun);
  // earthshine: the bright globe below the windows, as point lights just outside each opening
  const EARTH = 0xa3c0ff;
  for (const x of [-1.3, 0, 1.3]) lights.push(pointLight(x, 0.5, ZF - 0.7, EARTH, 0.55, 2.6));
  for (const sx of [-1, 1]) {
    const o = P[sx < 0 ? "angL" : "angR"];
    for (const s of [-0.45, 0.45]) {
      const c = o.open.O.clone().addScaledVector(o.open.u, s).addScaledVector(o.n, -0.7);
      lights.push(pointLight(c.x, 0.5, c.z, EARTH, 0.5, 2.4));
    }
  }
  // the media screen
  for (const x of [-0.9, 0, 0.9]) for (const y of [1.0, 1.8]) lights.push(pointLight(x, y, -1.45, 0xdfe6ff, 0.42, 2.0, "screen"));
  // lamps: two ceiling strips, the console's glow, the light over the hatch
  for (const x of [-1.5, 1.5]) for (const z of [-0.1, 1.1]) lights.push(pointLight(x, CEIL - 0.25, z, 0xffdfba, 0.3, 1.7, "lamp"));
  lights.push(pointLight(0, 0.85, -1.75, 0x66c8ff, 0.22, 0.7, "base"));
  lights.push(pointLight(0, 2.55, ZB - 0.45, 0xffc890, 0.5, 1.1, "lamp"));

  const b = createBuilder(lights, 0x030405, { ao });
  const S = shapes(b);

  const WALL = { albedo: 0x2d2f33, tone: (p) => (p.y < 0.32 ? 0.6 : p.y < 1.0 ? 0.85 : 1) * (0.9 + 0.2 * hash2(Math.floor((p.x * 0.8 + p.z * 1.3) / 0.62), Math.floor(p.y / 1.1))) };
  const FRAME = { albedo: 0x191b1f }, REVEAL = { albedo: 0x101114 }, TRIM = { albedo: 0x23262b };
  const METAL = { albedo: 0x5d6168 }, DARK = { albedo: 0x121316 }, CAB = { albedo: 0x2a2d33 }, PAD = { albedo: 0x38383a };

  // floor and ceiling: a world-aligned grid, cells that reach past the walls stay hidden behind them
  const FL = 0.2;
  const floorLook = { albedo: 0x24272c };
  const tile = new THREE.Color();
  for (let iz = Math.floor(ZF / FL); iz < Math.ceil(ZB / FL); iz += 1) {
    const z0 = iz * FL, z1 = z0 + FL, hwid = Math.max(halfWidth(Math.max(ZF, z0)), halfWidth(Math.min(ZB, z1)));
    const nx = Math.ceil(hwid / FL);
    for (let ix = -nx; ix < nx; ix += 1) {
      const x0 = ix * FL;
      // deck plates of 0.6 m, a lighter walkway down the middle
      const k = (0.86 + 0.2 * hash2(Math.floor(ix / 3), Math.floor(iz / 3))) * (Math.abs(x0 + FL / 2) < 0.9 ? 1.18 : 1);
      tile.copy(lin(floorLook.albedo)).multiplyScalar(k);
      b.quad(V(x0, 0, z1), V(x0 + FL, 0, z1), V(x0 + FL, 0, z0), V(x0, 0, z0), { albedo: tile });
      if (z1 > ZS) {
        tile.copy(lin(0x2b2e34)).multiplyScalar(0.9 + 0.15 * hash2(Math.floor(ix / 4) + 40, Math.floor(iz / 4)));
        b.quad(V(x0, CEIL, z0), V(x0 + FL, CEIL, z0), V(x0 + FL, CEIL, z1), V(x0, CEIL, z1), { albedo: tile });
      }
    }
  }
  // a ring of light on the floor around the viewer, so the floor is never lost
  for (let s = 0; s < 40; s += 1) {
    const a0 = (s / 40) * Math.PI * 2, a1 = ((s + 1) / 40) * Math.PI * 2;
    const p = (r, a) => V(Math.cos(a) * r, 0.004, Math.sin(a) * r);
    b.quad(p(1.1, a0), p(1.1, a1), p(1.135, a1), p(1.135, a0), { albedo: 0x000000, emit: 0x1b4f70, emitChannel: "lamp" });
  }

  /* A wall between two plan corners, up to the roof, with an optional opening. */
  const wall = (pl, xa, za, xb, zb) => {
    const u = V(pl.n.z, 0, -pl.n.x);
    let A = V(xa, 0, za), B = V(xb, 0, zb);
    if (B.clone().sub(A).dot(u) < 0) { const t = A; A = B; B = t; }
    const len = A.distanceTo(B);
    const Q = (s, y) => A.clone().addScaledVector(u, s).setY(y);
    const top = (s) => roofY(A.z + u.z * s);
    const o = pl.open;
    if (!o) { S.patch(Q(0, 0), Q(len, 0), Q(len, top(len)), Q(0, top(0)), WALL, pl.n); return; }
    const sc = o.O.clone().sub(A).dot(u), s0 = sc - o.hw, s1 = sc + o.hw, y0 = o.O.y - o.hh, y1 = o.O.y + o.hh;
    S.patch(Q(0, 0), Q(s0, 0), Q(s0, top(s0)), Q(0, top(0)), WALL, pl.n);
    S.patch(Q(s1, 0), Q(len, 0), Q(len, top(len)), Q(s1, top(s1)), WALL, pl.n);
    S.patch(Q(s0, 0), Q(s1, 0), Q(s1, y0), Q(s0, y0), WALL, pl.n);
    S.patch(Q(s0, y1), Q(s1, y1), Q(s1, top(s1)), Q(s0, top(s0)), WALL, pl.n);
  };
  wall(P.front, -XF, ZF, XF, ZF);
  wall(P.angL, -XF, ZF, -XS, ZS); wall(P.angR, XF, ZF, XS, ZS);
  wall(P.left, -XS, ZS, -XS, ZC); wall(P.right, XS, ZS, XS, ZC);
  wall(P.chamL, -XS, ZC, -XB, ZB); wall(P.chamR, XS, ZC, XB, ZB);
  wall(P.back, -XB, ZB, XB, ZB);

  // the skylight slope: four pieces around its opening
  {
    const o = P.slope.open, n = P.slope.n, sd = P.slopeDir, L = P.slopeLen;
    const R = (x, t) => V(x, HF, ZF).addScaledVector(sd, t);
    const t0 = L / 2 - o.hh, t1 = L / 2 + o.hh, wAt = (t) => halfWidth(ZF + sd.z * t);
    const look = { albedo: 0x2b2e34 };
    S.patch(R(-wAt(0), 0), R(wAt(0), 0), R(wAt(t0), t0), R(-wAt(t0), t0), look, n);
    S.patch(R(-wAt(t1), t1), R(wAt(t1), t1), R(wAt(L), L), R(-wAt(L), L), look, n);
    for (const sx of [-1, 1]) S.patch(R(sx * o.hw, t0), R(sx * wAt(t0), t0), R(sx * wAt(t1), t1), R(sx * o.hw, t1), look, n);
  }

  /* The frame of an opening: a proud face around it, cut corners, and the reveal through the hull's thickness. */
  const frame = (pl, fw, o2 = {}) => {
    const o = pl.open, n = pl.n, g = o2.g == null ? 0.17 : o2.g, proud = o2.proud == null ? 0.07 : o2.proud, deep = o2.deep == null ? 0.3 : o2.deep;
    const [fl, fr, fb, ft] = fw, hw = o.hw, hh = o.hh;
    const L = (st, d) => o.O.clone().addScaledVector(o.u, st[0]).addScaledVector(o.v, st[1]).addScaledVector(n, d);
    const inner = [[-hw + g, -hh], [hw - g, -hh], [hw, -hh + g], [hw, hh - g], [hw - g, hh], [-hw + g, hh], [-hw, hh - g], [-hw, -hh + g]];
    const outer = [[-hw + g, -hh - fb], [hw - g, -hh - fb], [hw + fr, -hh + g], [hw + fr, hh - g], [hw - g, hh + ft], [-hw + g, hh + ft], [-hw - fl, hh - g], [-hw - fl, -hh + g]];
    for (let k = 0; k < 8; k += 1) {
      const i0 = inner[k], i1 = inner[(k + 1) % 8], o0 = outer[k], o1 = outer[(k + 1) % 8];
      const out = o.u.clone().multiplyScalar(i0[0] + i1[0]).addScaledVector(o.v, i0[1] + i1[1]).normalize();
      S.patch(L(i0, proud), L(i1, proud), L(o1, proud), L(o0, proud), FRAME, n, 0.25);
      S.patch(L(i0, proud), L(i1, proud), L(i1, -deep), L(i0, -deep), REVEAL, out.clone().negate(), 0.25);
      S.patch(L(o0, proud), L(o1, proud), L(o1, 0), L(o0, 0), TRIM, out, 0.5);
    }
  };
  frame(P.front, [0.2, 0.2, 0.2, 0.13]);
  frame(P.angL, [0.2, 0.2, 0.2, 0.13]); frame(P.angR, [0.2, 0.2, 0.2, 0.13]);
  frame(P.slope, [0.18, 0.18, 0.16, 0.16], { g: 0.14, deep: 0.26 });

  // columns in the eight corners and beams where the roof changes
  const corners = [[XF, ZF], [XS, ZS], [XS, ZC], [XB, ZB]];
  for (const [cx, cz] of corners) for (const sx of [-1, 1]) {
    S.cyl(V(sx * cx * 0.985, 0, cz * 0.985), V(sx * cx * 0.985, roofY(cz), cz * 0.985), 0.11, 0.11, TRIM, { sides: 6, segs: 8, caps: "" });
  }
  S.box(0, CEIL - 0.06, ZS, 2 * XS, 0.12, 0.16, TRIM, { skip: "+y" });
  S.box(0, CEIL - 0.06, ZC, 2 * XS, 0.12, 0.16, TRIM, { skip: "+y" });

  // ceiling light strips
  for (const x of [-1.5, 1.5]) {
    S.box(x, CEIL - 0.025, 0.5, 0.2, 0.05, 1.5, DARK, { skip: "+y,-y", cell: 1e9 });
    b.quad(V(x - 0.1, CEIL - 0.05, -0.25), V(x + 0.1, CEIL - 0.05, -0.25), V(x + 0.1, CEIL - 0.05, 1.25), V(x - 0.1, CEIL - 0.05, 1.25), { albedo: 0x000000, emit: 0x8a6f52, emitChannel: "lamp" });
  }

  /* Animated gauges: bars whose free edge moves, all in one small mesh driven by a time uniform. They sit on the rear
   * corner walls only: nothing that moves or asks for attention may lie within about 100 degrees of straight ahead
   * (a field of view of up to 150 degrees plus some head turning). A, D: the ends of the fixed edge, G: the vector to
   * the moving edge at full length, lo: the shortest it gets (0..1). */
  const gPos = [], gGrow = [], gAnim = [], gTint = [], ZERO = V(0, 0, 0);
  const gauge = (A, D, G, lo, speed, phase, hex, k) => {
    const c = lin(hex).multiplyScalar(k);
    for (const [q2, g] of [[A, ZERO], [A, G], [D, G], [A, ZERO], [D, G], [D, ZERO]]) {
      gPos.push(q2.x, q2.y, q2.z); gGrow.push(g.x, g.y, g.z); gAnim.push(lo, speed, phase); gTint.push(c.r, c.g, c.b);
    }
  };

  // the console under the central window: a cabinet and a desk sloping towards the viewer
  {
    const zb = ZF + 0.07, zf = ZF + 0.56, yb = 0.5, yf = 0.4, hwid = 1.55;
    S.box(0, 0.19, (zb + ZF + 0.4) / 2, 2 * hwid - 0.1, 0.38, ZF + 0.4 - zb, CAB, { skip: "-y,-z" });
    const dir = V(0, yf - yb, zf - zb), len = dir.length(); dir.normalize();
    const nrm = V(0, dir.z, -dir.y);                               // up and slightly towards the viewer
    const c = V(0, (yb + yf) / 2, (zb + zf) / 2).addScaledVector(nrm, -0.03);
    S.obox(c, V(1, 0, 0), nrm, dir, hwid, 0.03, len / 2, { albedo: 0x23262b }, { skip: "-z" });
    const top = V(0, (yb + yf) / 2, (zb + zf) / 2), ux = V(1, 0, 0), uv = dir.clone().negate();
    // dark glass panels (switched off) and a row of keys: nothing lit or moving in the viewing direction
    for (const [x, hw] of [[-0.95, 0.38], [0, 0.42], [0.95, 0.38]]) {
      const P2 = (s2, t) => top.clone().addScaledVector(ux, x + s2).addScaledVector(uv, t + 0.03).addScaledVector(nrm, 0.004);
      S.patch(P2(-hw, -0.14), P2(hw, -0.14), P2(hw, 0.14), P2(-hw, 0.14), { albedo: 0x08090b }, nrm, 0.3);
    }
    for (let i = -14; i <= 14; i += 1) {
      S.obox(top.clone().addScaledVector(ux, i * 0.1).addScaledVector(dir, 0.19).addScaledVector(nrm, 0.006), ux, nrm, dir, 0.036, 0.006, 0.022, { albedo: i % 5 === 0 ? 0x5a4a38 : 0x3a3e46 }, { skip: "-y", cell: 1e9 });
    }
    // a thin line of light along the desk's front edge
    S.patch(V(-hwid, yf - 0.062, zf + 0.002), V(hwid, yf - 0.062, zf + 0.002), V(hwid, yf - 0.05, zf + 0.002), V(-hwid, yf - 0.05, zf + 0.002), { albedo: 0x000000, emit: 0x1d5a80, emitChannel: "lamp" }, V(0, 0, 1), 1e9);
  }

  // handrails in front of the side windows
  for (const pl of [P.angL, P.angR]) {
    const o = pl.open, at = (s, y, d) => o.O.clone().addScaledVector(o.u, s).addScaledVector(pl.n, d).setY(y);
    const hw = o.hw + 0.05;
    S.bar(at(-hw, 1.02, 0.24), at(hw, 1.02, 0.24), 0.045, 0.045, METAL, UP, { cell: 0.3 });
    for (const s of [-hw, hw]) {
      S.bar(at(s, 1.02, 0.262), at(s, 1.02, 0.07), 0.045, 0.045, METAL, UP, { skip: "+x,-x" });
      S.bar(at(s, 0.998, 0.24), at(s, 0.62, 0.07), 0.035, 0.035, METAL, V(1, 0, 0));
    }
  }

  // side walls: a low cabinet, lockers under the ceiling, a vent panel and a grab rail between
  for (const sx of [-1, 1]) {
    const n = V(-sx, 0, 0), zm = (ZS + ZC) / 2;
    S.box(sx * (XS - 0.2), 0.42, zm, 0.4, 0.84, 1.7, CAB, { skip: "-y," + (sx > 0 ? "+x" : "-x") });
    S.box(sx * (XS - 0.17), 2.72, zm, 0.34, 0.8, 1.7, CAB, { skip: (sx > 0 ? "+x" : "-x") });
    for (const z of [zm - 0.43, zm + 0.43]) S.box(sx * (XS - 0.345), 2.72, z, 0.012, 0.66, 0.74, { albedo: 0x3a3e46 }, { skip: (sx > 0 ? "+x" : "-x"), cell: 1e9 });
    // a vent panel with slats
    S.box(sx * (XS - 0.012), 1.62, zm, 0.024, 0.56, 1.1, { albedo: 0x1b1d21 }, { skip: (sx > 0 ? "+x" : "-x") });
    for (let k = 0; k < 6; k += 1) S.box(sx * (XS - 0.035), 1.4 + k * 0.088, zm, 0.022, 0.03, 1.0, { albedo: 0x34373d }, { skip: (sx > 0 ? "+x" : "-x"), cell: 0.5 });
    S.bar(V(sx * (XS - 0.12), 1.12, zm - 0.7), V(sx * (XS - 0.12), 1.12, zm + 0.7), 0.04, 0.04, METAL, UP, { cell: 0.3 });
    for (const z of [zm - 0.7, zm + 0.7]) S.bar(V(sx * (XS - 0.12), 1.12, z), V(sx * XS, 1.12, z), 0.04, 0.04, METAL, UP);
    // a guide light along the cabinet's foot
    S.patch(V(sx * (XS - 0.402), 0.03, zm - 0.8), V(sx * (XS - 0.402), 0.03, zm + 0.8), V(sx * (XS - 0.402), 0.045, zm + 0.8), V(sx * (XS - 0.402), 0.045, zm - 0.8), { albedo: 0x000000, emit: 0x1d5a80, emitChannel: "lamp" }, n, 1e9);
  }

  // the rear corner walls: padded panels above and below a display with the animated gauges
  for (const pl of [P.chamL, P.chamR]) {
    const u = V(pl.n.z, 0, -pl.n.x), sx = pl === P.chamL ? -1 : 1, n = pl.n;
    const c = V(sx * (XS + XB) / 2, 0, (ZC + ZB) / 2);
    for (let i = -1; i <= 1; i += 1) for (const j of [0, 3]) {
      const o = c.clone().addScaledVector(u, i * 0.66).setY(0.5 + j * 0.66).addScaledVector(n, 0.025);
      S.obox(o, u, UP, n, 0.3, 0.3, 0.025, { albedo: PAD.albedo, tone: () => 0.85 + 0.25 * hash2(i + 7 * sx, j) }, { skip: "-z", cell: 0.3 });
    }
    const O = c.clone().setY(1.49), hw = 0.92, hh = 0.5;
    S.obox(O.clone().addScaledVector(n, 0.03), u, UP, n, hw + 0.07, hh + 0.07, 0.03, DARK, { skip: "-z", cell: 0.4 });
    const at = (s2, t, d = 0.068) => O.clone().addScaledVector(u, s2).addScaledVector(UP, t).addScaledVector(n, d);
    S.patch(at(-hw, -hh, 0.062), at(hw, -hh, 0.062), at(hw, hh, 0.062), at(-hw, hh, 0.062), { albedo: 0x000000, emit: 0x03060a }, n, 1e9);
    const r = rng(sx > 0 ? 41 : 43), colA = sx > 0 ? 0x49c2ff : 0x6fe0c0, colB = sx > 0 ? 0xffb060 : 0x49c2ff;
    // left half: slow level bars; right half: a column graph with a wave running through it
    for (let i = 0; i < 8; i += 1) {
      const t = 0.37 - i * 0.105;
      gauge(at(-0.84, t - 0.03), at(-0.84, t + 0.03), u.clone().multiplyScalar(0.74), 0.15 + 0.3 * r(), 0.2 + 0.45 * r(), r() * 6.28, colA, 0.3 + 0.4 * r());
      S.patch(at(-0.84, t - 0.045, 0.066), at(-0.1, t - 0.045, 0.066), at(-0.1, t - 0.041, 0.066), at(-0.84, t - 0.041, 0.066), { albedo: 0x000000, emit: 0x0c1c26 }, n, 1e9);
    }
    for (let i = 0; i < 22; i += 1) {
      const s0 = 0.04 + i * 0.037;
      gauge(at(s0, -0.4), at(s0 + 0.026, -0.4), UP.clone().multiplyScalar(0.52), 0.1, 0.7, i * 0.42, colB, 0.5);
    }
    for (let i = 0; i < 4; i += 1) gauge(at(0.04 + i * 0.21, 0.26), at(0.04 + i * 0.21, 0.4), u.clone().multiplyScalar(0.17), 0.25, 0.15 + 0.2 * r(), r() * 6.28, colA, 0.22);
  }

  // the hatch in the back wall
  {
    const y = 1.2, z = ZB;
    S.cyl(V(0, y, z), V(0, y, z - 0.14), 1.02, 1.02, TRIM, { sides: 8, phase: Math.PI / 8, caps: "1", segs: 1 });
    S.cyl(V(0, y, z - 0.14), V(0, y, z - 0.19), 0.8, 0.8, { albedo: 0x3a3e46 }, { sides: 8, phase: Math.PI / 8, caps: "1" });
    S.cyl(V(0, y + 0.2, z - 0.19), V(0, y + 0.2, z - 0.2), 0.2, 0.2, DARK, { sides: 12, caps: "1", capLook: { albedo: 0x000000, emit: 0xc08a50, emitChannel: "lamp" } });
    S.bar(V(-0.45, y - 0.3, z - 0.23), V(0.45, y - 0.3, z - 0.23), 0.04, 0.04, METAL);
    for (const x of [-0.45, 0.45]) S.bar(V(x, y - 0.3, z - 0.23), V(x, y - 0.3, z - 0.19), 0.04, 0.04, METAL);
    S.box(0, 2.5, z - 0.03, 0.9, 0.1, 0.06, DARK, { skip: "+z", cell: 1e9 });
    b.quad(V(0.42, 2.46, z - 0.061), V(-0.42, 2.46, z - 0.061), V(-0.42, 2.54, z - 0.061), V(0.42, 2.54, z - 0.061), { albedo: 0x000000, emit: 0xa07848, emitChannel: "lamp" });
    for (const [x, hex] of [[-1.2, 0x30d070], [-1.3, 0x30d070], [1.2, 0xd09030]]) {
      S.box(x, 1.5, z - 0.008, 0.04, 0.04, 0.016, { albedo: 0x000000, emit: hex }, { skip: "+z", cell: 1e9 });
    }
  }

  const mat = bakedMaterial();
  mat.uniforms.uScreen.value = 0.9;
  const mesh = new THREE.Mesh(b.geometry(), mat);
  mesh.frustumCulled = false;

  const gg = new THREE.BufferGeometry();
  gg.setAttribute("position", new THREE.Float32BufferAttribute(gPos, 3));
  gg.setAttribute("grow", new THREE.Float32BufferAttribute(gGrow, 3));
  gg.setAttribute("anim", new THREE.Float32BufferAttribute(gAnim, 3));
  gg.setAttribute("tint", new THREE.Float32BufferAttribute(gTint, 3));
  const gmat = new THREE.ShaderMaterial({
    uniforms: { uTime: { value: 0 } },
    vertexShader: `
      attribute vec3 grow; attribute vec3 anim; attribute vec3 tint;
      uniform float uTime;
      varying vec3 vC;
      void main() {
        float a = uTime * anim.y + anim.z;
        float f = anim.x + (1.0 - anim.x) * (0.5 + 0.3 * sin(a) + 0.2 * sin(a * 2.3 + anim.z * 1.7));
        vC = tint;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position + grow * f, 1.0);
      }`,
    fragmentShader: `
      varying vec3 vC;
      void main() {
        gl_FragColor = vec4(vC, 1.0);
        #include <colorspace_fragment>
      }`,
    side: THREE.DoubleSide,
  });
  const gauges = new THREE.Mesh(gg, gmat);
  gauges.frustumCulled = false;
  return { mesh, mat, gauges, gmat, triangles: b.triangles + gPos.length / 9 };
}

// ---------------------------------------------------------------- outside: the station's arms

function exteriorBuilder() {
  const lights = [dirLight(SUN.x, SUN.y, SUN.z, 0xfff6ea, 1.5), dirLight(NADIR.x, NADIR.y, NADIR.z, 0x7ea6ff, 0.42)];
  const b = createBuilder(lights, 0x05070b);
  return { b, S: shapes(b) };
}

const HULL = 0xc3c6cb, HULL_DARK = 0x6d7178, FOIL = 0xb08a3a, CELL = 0x17275c;

/* The Hub's plan, shared by its inside (env_station_places.js buildHub) and the station's hull (buildExterior): a
 * regular eight-sided room. The viewer stands at the origin, 4.8 m behind the front side; side i has its outward
 * normal turned i * 45 degrees from -Z (clockwise seen from above). The four straight sides (0 front, 2 right, 4 back,
 * 6 left) are windows, the four diagonal ones doorways into corridors: 3 back right to the Dorms, 5 back left to the
 * Cinema, 1 and 7 forward right and left to capped stubs for later modules (owner's sketch 2026-11-11).
 * side(i) -> { n: outward normal, u: along the wall, c: the wall's middle at floor level } */
export const HUB = (() => {
  const A = 13, ZW = -4.8, C = V(0, 0, ZW + A);              // apothem, the front window's plane, the centre
  const side = (i) => {
    const th = (i * Math.PI) / 4, n = V(Math.sin(th), 0, -Math.cos(th)), u = V(Math.cos(th), 0, Math.sin(th));
    return { n, u, c: C.clone().addScaledVector(n, A) };
  };
  return {
    A, ZW, C, side, HW: A * Math.tan(Math.PI / 8), H: 8.4, YLOW: -0.9,
    doors: { stubR: 1, dorms: 3, cinema: 5, stubL: 7 }, DW: 1.0, DH: 2.3,      // doorways: half width, height
    corridor: { dorms: 8, cinema: 8, stub: 5 },                                // lengths from the Hub's wall
    DORM: { len: 12, hw: 6, y0: -0.5, y1: 7.5 },
  };
})();

function buildExterior(skip = []) {
  const { b, S } = exteriorBuilder();
  const hullTint = (seed) => (i, j) => 0.76 + 0.32 * hash2((i >> 1) + seed, j + seed * 3);
  const SIDES = 24;
  /* A pressurised module: a panelled tube with ribs, cable trays, equipment boxes and end cones. */
  const module = (p0, p1, r, seed, o = {}) => {
    const len = p0.distanceTo(p1), dir = p1.clone().sub(p0).normalize(), segs = Math.max(4, Math.round(len / 0.7));
    const ru = V(0, 0, 0).crossVectors(UP, dir).normalize(), rv = V(0, 0, 0).crossVectors(dir, ru);
    const radial = (a) => ru.clone().multiplyScalar(Math.cos(a)).addScaledVector(rv, Math.sin(a));
    S.cyl(p0, p1, r, r, { albedo: o.albedo || HULL, tint: hullTint(seed) }, { sides: SIDES, segs, caps: "" });
    for (let k = 0; k <= segs; k += 4) {
      const c = p0.clone().addScaledVector(dir, (k / segs) * len);
      S.cyl(c.clone().addScaledVector(dir, -0.09), c.clone().addScaledVector(dir, 0.09), r * 1.045, r * 1.045, { albedo: HULL_DARK }, { sides: SIDES });
    }
    for (const a of [0.5, 2.3, 4.4]) {                              // cable trays along the hull
      const o2 = radial(a).multiplyScalar(r * 1.03);
      S.bar(p0.clone().add(o2), p1.clone().add(o2), 0.16, 0.07, { albedo: 0x8a8d93 }, radial(a));
    }
    const rr = rng(seed + 100);
    for (let k = 0; k < Math.round(len * 1.2); k += 1) {             // equipment boxes and dark ports
      const a = rr() * Math.PI * 2, t = 0.06 + 0.88 * rr(), w = 0.18 + 0.3 * rr(), l = 0.2 + 0.5 * rr(), port = rr() < 0.35;
      const out = radial(a), c = p0.clone().addScaledVector(dir, t * len).addScaledVector(out, r * 0.985 + (port ? 0.02 : 0.09));
      const tan = V(0, 0, 0).crossVectors(dir, out);
      S.obox(c, dir, out, tan, port ? 0.2 : l / 2, port ? 0.02 : 0.09, port ? 0.2 : w / 2, { albedo: port ? 0x15181d : [0xa9acb1, FOIL, 0x7d8087][k % 3] }, { skip: "-y", cell: 1e9 });
    }
    for (const [p, s] of [[p0, -1], [p1, 1]]) {
      if (s < 0 && o.open0) continue;
      const tip = p.clone().addScaledVector(dir, s * r * 0.55);
      S.cyl(p, tip, r, r * 0.55, { albedo: o.albedo || HULL, tint: hullTint(seed + 5) }, { sides: SIDES, segs: 3, caps: "" });
      S.cyl(tip, tip.clone().addScaledVector(dir, s * 0.35), r * 0.5, r * 0.5, { albedo: HULL_DARK }, { sides: SIDES, caps: s > 0 ? "1" : "0" });
      S.cyl(tip.clone().addScaledVector(dir, s * 0.35), tip.clone().addScaledVector(dir, s * 0.5), r * 0.36, r * 0.36, { albedo: 0x2a2d33 }, { sides: 16, caps: s > 0 ? "1" : "0" });
    }
  };
  /* A solar wing: a thin panel from `root` along `along`, `wide` across: blankets of 5 x 4 cells with dark hinge lines
   * between them, on a boom with cross battens. */
  const wing = (root, along, across, len, wide, seed) => {
    const nrm = V(0, 0, 0).crossVectors(along, across).normalize(), CW = 0.38;
    const c = root.clone().addScaledVector(along, len / 2), d = V(0, 0, 0);
    const look = { albedo: CELL, tone: (p) => {
      d.subVectors(p, root);
      const ia = Math.floor(d.dot(along) / CW), iw = Math.floor((d.dot(across) + wide / 2) / CW);
      if (ia % 6 === 5 || iw % 5 === 4) return 0.3;
      return (0.72 + 0.4 * hash2(Math.floor(ia / 6) + seed, Math.floor(iw / 5))) * (0.93 + 0.14 * hash2(ia + seed, iw));
    } };
    S.obox(c, along, nrm, across, len / 2, 0.025, wide / 2, look, { cell: CW });
    S.bar(root.clone().addScaledVector(along, -1.2), root.clone().addScaledVector(along, len), 0.14, 0.14, { albedo: HULL_DARK }, nrm);
    for (let k = 0; k <= 4; k += 1) {                                // cross battens
      const q2 = root.clone().addScaledVector(along, Math.min((k / 4) * len, len - 0.03)).addScaledVector(nrm, -0.05);
      S.bar(q2.clone().addScaledVector(across, -wide / 2), q2.clone().addScaledVector(across, wide / 2), 0.06, 0.05, { albedo: 0x8a8d93 }, nrm);
    }
  };
  const light = (p, hex, channel, s = 0.16) => S.obox(p, V(1, 0, 0), UP, V(0, 0, 1), s, s, s, { albedo: 0x000000, emit: hex, emitChannel: channel }, { cell: 1e9 });
  const dish = (base, dir, r) => {
    const tip = base.clone().addScaledVector(dir, r * 0.45);
    S.cyl(base, tip, r * 0.12, r, { albedo: 0xd8dadd, tint: (i, j) => 0.82 + 0.06 * j + 0.1 * hash2(i >> 1, j) }, { sides: 20, segs: 3, caps: "0" });
    S.bar(base, base.clone().addScaledVector(dir, r * 0.7), 0.05, 0.05, { albedo: HULL_DARK }, V(1, 0, 0));
    S.obox(base.clone().addScaledVector(dir, r * 0.7), V(1, 0, 0), UP, V(0, 0, 1), 0.09, 0.09, 0.09, { albedo: 0x9a9da3 }, { cell: 1e9 });
    S.bar(base.clone().addScaledVector(dir, -0.9), base, 0.1, 0.1, { albedo: HULL_DARK }, V(1, 0, 0));
  };
  /* A visiting spacecraft keeping station: built around `at`, nose turned by `yaw` from -Z. It does not move. */
  const ship = (at, yaw) => {
    const T = (x, y, z) => V(x, y, z).applyAxisAngle(UP, yaw).add(at), D = (x, y, z) => V(x, y, z).applyAxisAngle(UP, yaw);
    S.cyl(T(0, 0, 2.2), T(0, 0, -1.2), 1.25, 1.25, { albedo: HULL, tint: hullTint(60) }, { sides: 20, segs: 5, caps: "0" });
    S.cyl(T(0, 0, -1.2), T(0, 0, -3.0), 1.25, 0.55, { albedo: 0xdadcdf, tint: hullTint(61) }, { sides: 20, segs: 3, caps: "1" });
    S.cyl(T(0, 0, 2.2), T(0, 0, 3.0), 1.0, 0.7, { albedo: HULL_DARK }, { sides: 20, caps: "1" });
    S.cyl(T(0, 0, 0.4), T(0, 0, 0.7), 1.3, 1.3, { albedo: HULL_DARK }, { sides: 20 });
    for (const s of [-1, 1]) wing(T(s * 1.3, 0, 1.2), D(s, 0, 0), D(0, 0, 1), 4.6, 1.9, 70 + s);
  };
  /* ---- the station (master layout, owner's sketch 2026-11-11). Station coordinates = the Hub's own: origin at the
   * Hub viewer's feet, -Z the Hub's front window, +Y up. Everything is joined, and every join is a doorway one could
   * walk through (the Hub's side of each is in env_station_places.js buildHub; the plan is HUB above):
   *   core     the Hub's eight-sided block; the Dome hangs under it
   *   pod      the Command lookout on the roof's forward edge (reached from the Hub's hatch by a passage on the roof), the solar mast standing on it
   *   dorms    back right (side 3): a corridor to the crew quarters, berths on the outer roof edge
   *   cinema   back left (side 5): a corridor to the windowless hall, which lies lengthways away from the Hub
   *   stub     forward right and left (sides 1, 7): capped corridors for later modules
   * The four straight sides are the Hub's windows; nothing stands in front of them. Later modules go on the stubs, and
   * above or below the core. Every place draws all of it but its own module (skip). */
  const HUBY0 = -1.2, HUBY1 = 8.7, WALL = 0.2;                                   // the Hub's hull: bottom, top, wall thickness
  const CW = 1.5, CY0 = -0.35, CY1 = 2.75;                                       // a corridor's half width, bottom, top
  const lit = (hex = 0x57452c) => ({ albedo: 0x000000, emit: hex, emitChannel: "lamp" });
  const panelTone = (seed, w = 2.4, h = 2.2) => (p) => 0.8 + 0.3 * hash2(Math.floor((p.x * 0.7 + p.z * 0.7 + 200) / w) + seed, Math.floor((p.y + 50) / h));
  // a lit window: a glowing pane just proud of a wall, centred at c, spanned by u and v
  const pane = (c, u, v, hu, hv, n, hex) => {
    const P = (a, b2) => c.clone().addScaledVector(u, a * hu).addScaledVector(v, b2 * hv).addScaledVector(n, 0.04);
    S.patch(P(-1, -1), P(1, -1), P(1, 1), P(-1, 1), lit(hex), n, 1e9);
  };
  const boxAt = (x0, x1, y0, y1, z0, z1, look, cell = 1.2, skipFaces = "") => S.box((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2, x1 - x0, y1 - y0, z1 - z0, look, { cell, skip: skipFaces });
  // a box on a side of the Hub: from t0 to t1 metres outside the side's wall, half width hw across, y0..y1
  const boxOn = (s, t0, t1, hw, y0, y1, look, cell = 1.2, skipFaces = "") => {
    const c = s.c.clone().addScaledVector(s.n, (t0 + t1) / 2).setY((y0 + y1) / 2);
    S.obox(c, s.n, UP, s.u, (t1 - t0) / 2, (y1 - y0) / 2, hw, look, { cell, skip: skipFaces });
  };
  // a corridor's hull on a side of the Hub: a square tube with ribs, its ends open (they meet the modules' walls)
  const corridor = (s, len, seed) => {
    boxOn(s, WALL, len, CW, CY0, CY1, { albedo: HULL, tone: panelTone(seed, 1.3, 1.6) }, 0.8, "+x,-x");
    const n = Math.max(2, Math.round(len / 2));
    for (let k = 1; k <= n; k += 1) {
      const t = WALL + ((len - WALL) * k) / n - 0.08;
      boxOn(s, t - 0.08, t + 0.08, CW + 0.1, CY0 - 0.1, CY1 + 0.1, { albedo: HULL_DARK }, 1e9, "+x,-x");
    }
  };
  const has = (k) => !skip.includes(k);
  const side = HUB.side, C = HUB.C, RO = (HUB.A + WALL) / Math.cos(Math.PI / 8);
  if (has("core")) {
    S.cyl(V(C.x, HUBY0, C.z), V(C.x, HUBY1, C.z), RO, RO, { albedo: HULL, tint: (i, j) => 0.8 + 0.3 * hash2(i + 3, j) }, { sides: 8, segs: 4, phase: Math.PI / 8 });
    for (const i of [0, 2, 4, 6]) {                                              // the windows
      const s = side(i), c = s.c.clone().addScaledVector(s.n, WALL);
      if (i === 0) pane(c.setY(3.0), s.u, UP, 5.2, 3.8, s.n, 0x6a5a40);
      else pane(c.setY(3.6), s.u, UP, 3.5, 2.8, s.n);
    }
  }
  if (has("core") || has("dome")) {
    // the Dome under the Hub: a dark glass bowl with ribs, looking down at the Earth
    const glass = { albedo: 0x1c2a3a, tint: (i) => (i % 3 === 0 ? 2.6 : 1) };
    S.cyl(V(C.x, HUBY0, C.z), V(C.x, HUBY0 - 3.0, C.z), 10.5, 8.2, glass, { sides: 24, segs: 2, caps: "" });
    S.cyl(V(C.x, HUBY0 - 3.0, C.z), V(C.x, HUBY0 - 4.8, C.z), 8.2, 3.4, glass, { sides: 24, segs: 2, caps: "1" });
  }
  // the Command lookout on the roof's forward edge (flush with the front window), standing on a plinth; the solar mast stands on its roof
  const POD = { x: 3.8, y0: 9.4, y1: 13.2, z0: -5.0, z1: 0.6 }, PZ = -2.2;    // on the forward edge: nothing of the Hub in its view
  if (has("pod")) {
    boxAt(-POD.x, POD.x, POD.y0, POD.y1, POD.z0, POD.z1, { albedo: HULL, tone: panelTone(5, 1.6, 1.3) }, 0.8);
    pane(V(0, 11.3, POD.z0), V(1, 0, 0), UP, 2.1, 1.1, V(0, 0, -1), 0x40506a);
  }
  boxAt(-POD.x - 0.3, POD.x + 0.3, HUBY1 - 0.1, POD.y0 - 0.05, POD.z0, POD.z1 + 0.3, { albedo: HULL_DARK }, 1e9, "-y");      // its plinth on the Hub's roof
  // the way in from the Hub: the head of the stair over the hatch in the middle of the roof (env_station_places.js HATCH),
  // and a passage along the roof to the lookout's back wall. Both are behind the lookout, out of its view.
  boxAt(-2.2, 2.85, HUBY1 - 0.1, 11.9, C.z - 0.9, C.z + 0.9, { albedo: HULL, tone: panelTone(7, 1.4, 1.2) }, 0.8, "-y");
  boxAt(-1.2, 1.2, HUBY1 - 0.1, 11.8, POD.z1, C.z - 0.9, { albedo: HULL, tone: panelTone(8, 1.4, 1.2) }, 0.8, "-y,+z,-z");
  if (has("mast")) {
    const foot = V(0, POD.y1, PZ), top = V(0, 27, PZ);
    S.cyl(foot, foot.clone().setY(POD.y1 + 0.5), 1.1, 0.5, { albedo: HULL_DARK }, { sides: 16, caps: "" });
    S.bar(foot, top, 0.5, 0.5, { albedo: 0x9a9da3 }, V(1, 0, 0));
    for (const sx of [-1, 1]) S.bar(V(sx * 3.2, POD.y1, PZ), V(0, 20, PZ), 0.16, 0.16, { albedo: 0x9a9da3 }, V(0, 0, 1));   // stays
    const across = V(1, 0, 0), b0 = top.clone().addScaledVector(across, -19), b1 = top.clone().addScaledVector(across, 19);
    S.bar(b0, b1, 0.45, 0.45, { albedo: 0x9a9da3 });
    const face = SUN.clone().setY(0).normalize(), wide = V(0, 0, 0).crossVectors(face, UP).normalize();
    for (const t of [-16, -9, 9, 16]) for (const s of [-1, 1]) wing(top.clone().addScaledVector(across, t).addScaledVector(UP, s * 1.4), UP.clone().multiplyScalar(s), wide, 9.5, 3.8, 40 + t + s);
    for (const t of [-3, 3]) S.obox(top.clone().addScaledVector(across, t).setY(20), V(0, 0, 1), across, UP, 0.9, 0.04, 3.2, { albedo: 0xe2e4e6, tone: (p) => (Math.floor(p.y / 0.4) % 4 === 3 ? 0.6 : 0.9) }, { cell: 0.4 });
    light(b0, 0xff3020, "lamp"); light(b1, 0x30ff50, "lamp");
    dish(V(-2.6, POD.y1, PZ - 1.7), V(-0.3, 0.8, -0.5).normalize(), 1.2);
  }
  // the Dorms, back right: corridor, the crew quarters with rows of small lit windows, berths on the outer roof edge
  const sd = side(HUB.doors.dorms), LD = HUB.corridor.dorms;
  corridor(sd, LD, 37);
  if (has("dorms")) {
    const D = HUB.DORM;
    boxOn(sd, LD, LD + D.len, D.hw, D.y0, D.y1, { albedo: HULL, tone: panelTone(13, 2.0, 2.0) }, 1.0);
    for (const sw of [-1, 1]) for (const y of [1.6, 4.8]) for (let k = -2; k <= 2; k += 1) {
      pane(sd.c.clone().addScaledVector(sd.n, LD + D.len / 2 + k * 2.1).addScaledVector(sd.u, sw * D.hw).setY(y), sd.n, UP, 0.5, 0.35, sd.u.clone().multiplyScalar(sw));
    }
    const up = UP.clone().multiplyScalar(Math.cos(0.61)).addScaledVector(sd.n, -Math.sin(0.61)), out = sd.n.clone().multiplyScalar(Math.cos(0.61)).addScaledVector(UP, Math.sin(0.61));
    for (let k = -1; k <= 1; k += 1) S.obox(sd.c.clone().addScaledVector(sd.n, LD + D.len - 0.4).addScaledVector(sd.u, k * 3.6).setY(D.y1 - 0.4), sd.u, up, out, 1.4, 0.9, 1.3, { albedo: HULL_DARK }, { cell: 1e9 });
  }
  if (has("cinema")) {                                              // back left: corridor and the windowless hall, lengthways
    const sc = side(HUB.doors.cinema), LC = HUB.corridor.cinema;
    corridor(sc, LC, 31);
    boxOn(sc, LC, LC + 39, 11.2, -2.2, 10.2, { albedo: 0xa9acb1, tone: panelTone(9, 3.2, 3.0) }, 1.6);
    for (const t of [7.5, 19.5, 31.5]) boxOn(sc, LC + t - 2.2, LC + t + 2.2, 8, 10.2, 10.9, { albedo: HULL_DARK }, 1e9);
  }
  if (has("stub")) {                                                // forward right and left: corridors ending in capped docking rings
    for (const i of [HUB.doors.stubR, HUB.doors.stubL]) {
      const s = side(i), L = HUB.corridor.stub, end = s.c.clone().addScaledVector(s.n, L).setY(1.2);
      corridor(s, L, 21 + i);
      boxOn(s, L, L + 0.4, CW + 0.25, CY0 - 0.25, CY1 + 0.25, { albedo: HULL_DARK }, 1e9);
      S.cyl(end.clone().addScaledVector(s.n, 0.4), end.clone().addScaledVector(s.n, 0.8), 1.1, 0.9, { albedo: 0x2a2d33 }, { sides: 16, caps: "1" });
      light(end.clone().addScaledVector(s.n, 0.5).setY(CY1 + 0.45), 0xff3020, "lamp", 0.1);
    }
  }
  if (has("ship")) ship(V(-30, -4, -12), -1.2);                     // a spacecraft keeping station off the left side
  return { geometry: b.geometry(), triangles: b.triangles };
}

// ---------------------------------------------------------------- the sky, at infinity

const SKY_VERTEX_TAIL = `
        vec3 d = mat3(viewMatrix) * (mat3(modelMatrix) * position);
        gl_Position = projectionMatrix * vec4(d, 1.0);
        gl_Position.z = gl_Position.w;`;

function buildSky(texture) {
  const pos = [], uv = [], col = [], idx = [];
  // the Milky Way: a band around the great circle through GALAXY
  const T = V(1, 0.22, -0.24); T.addScaledVector(GALAXY, -T.dot(GALAXY)).normalize();
  const pole = V(0, 0, 0).crossVectors(GALAXY, T);
  const NU = 72, NV = 6, HALF = 28 * DEG, v0 = 0.006, v1 = 1 - ATLAS_GROUND_ROWS - 0.006;
  for (let i = 0; i <= NU; i += 1) for (let j = 0; j <= NV; j += 1) {
    const lon = (i / NU - 0.5) * Math.PI * 2, lat = (j / NV - 0.5) * 2 * HALF;
    const d = GALAXY.clone().multiplyScalar(Math.cos(lon) * Math.cos(lat)).addScaledVector(T, Math.sin(lon) * Math.cos(lat)).addScaledVector(pole, Math.sin(lat));
    pos.push(d.x * SKY_R, d.y * SKY_R, d.z * SKY_R); uv.push(i / NU, v0 + (j / NV) * (v1 - v0)); col.push(0.3, 0.31, 0.34, 1);
  }
  for (let i = 0; i < NU; i += 1) for (let j = 0; j < NV; j += 1) {
    const a = i * (NV + 1) + j, c = a + NV + 1;
    idx.push(a, c, a + 1, a + 1, c, c + 1);
  }
  // the sun: a white disc inside a falling glow, and six thin rays
  const sx = V(0, 0, 0).crossVectors(SUN, UP).normalize(), sy = V(0, 0, 0).crossVectors(sx, SUN);
  const at = (r, a) => {
    const t = Math.tan(r * DEG), d = SUN.clone().addScaledVector(sx, Math.cos(a) * t).addScaledVector(sy, Math.sin(a) * t).normalize();
    return [d.x * SKY_R, d.y * SKY_R, d.z * SKY_R];
  };
  const rings = [[0, 1.6], [0.55, 1.6], [0.8, 0.5], [1.6, 0.17], [3.4, 0.06], [7, 0.018], [12, 0]], SEG = 28;
  const base = pos.length / 3;
  for (const [r, k] of rings) for (let s = 0; s < SEG; s += 1) {
    pos.push(...at(r, (s / SEG) * Math.PI * 2)); uv.push(0, 0); col.push(k, k * 0.96, k * 0.88, 0);
  }
  for (let r = 0; r + 1 < rings.length; r += 1) for (let s = 0; s < SEG; s += 1) {
    const a = base + r * SEG + s, b2 = base + r * SEG + ((s + 1) % SEG), c = a + SEG, d = b2 + SEG;
    idx.push(a, c, b2, b2, c, d);
  }
  for (let k = 0; k < 6; k += 1) {
    const a = (k / 6) * Math.PI * 2 + 0.3, len = k % 2 ? 6 : 10, n0 = pos.length / 3;
    pos.push(...at(0.45, a - Math.PI / 2), ...at(0.45, a + Math.PI / 2), ...at(len, a));
    uv.push(0, 0, 0, 0, 0, 0); col.push(0.2, 0.19, 0.18, 0, 0.2, 0.19, 0.18, 0, 0, 0, 0, 0);
    idx.push(n0, n0 + 1, n0 + 2);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.setAttribute("tint", new THREE.Float32BufferAttribute(col, 4));
  g.setIndex(idx);
  const mat = new THREE.ShaderMaterial({
    uniforms: { uMap: { value: texture } },
    vertexShader: `
      attribute vec4 tint;
      varying vec2 vUv; varying vec4 vT;
      void main() {
        vUv = uv; vT = tint;${SKY_VERTEX_TAIL}
      }`,
    fragmentShader: `
      uniform sampler2D uMap;
      varying vec2 vUv; varying vec4 vT;
      void main() {
        vec3 m = texture2D(uMap, vUv).rgb;
        gl_FragColor = vec4(vT.rgb * mix(vec3(1.0), m * m * 3.0, vT.a), 1.0);
        #include <colorspace_fragment>
      }`,
    side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false,
  });
  const mesh = new THREE.Mesh(g, mat);
  mesh.frustumCulled = false; mesh.renderOrder = 10;
  return { mesh, mat, triangles: idx.length / 3 };
}

function buildStars() {
  const sf = starField(17, 3000, SKY_R, 0);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(sf.pos, 3));
  g.setAttribute("size", new THREE.Float32BufferAttribute(sf.size, 1));
  g.setAttribute("phase", new THREE.Float32BufferAttribute(sf.phase, 1));
  g.setAttribute("tint", new THREE.Float32BufferAttribute(sf.tint, 3));
  const mat = new THREE.ShaderMaterial({
    uniforms: { uTime: { value: 0 } },
    vertexShader: `
      attribute float size; attribute float phase; attribute vec3 tint;
      uniform float uTime;
      varying vec3 vC;
      void main() {
        vC = tint * (0.78 + 0.22 * sin(uTime * (0.5 + fract(phase * 7.13) * 1.5) + phase * 6.2831));
        gl_PointSize = size;${SKY_VERTEX_TAIL}
      }`,
    fragmentShader: `
      varying vec3 vC;
      void main() {
        float a = 1.0 - smoothstep(0.15, 0.5, length(gl_PointCoord - 0.5));
        gl_FragColor = vec4(vC * a, 1.0);
        #include <colorspace_fragment>
      }`,
    blending: THREE.AdditiveBlending, depthWrite: false,
  });
  const pts = new THREE.Points(g, mat);
  pts.frustumCulled = false; pts.renderOrder = 11;
  return { pts, mat };
}

/* The globe as the cap of directions it covers, seen from just above it. Each vertex carries where its ray meets the
 * surface (degrees along and across the flight path), so the ground texture scrolls by a uniform; the last rings are
 * the atmosphere's rim, fading out. */
function buildEarth(sky, clouds) {
  const k = 1 / Math.sin(EARTH_RHO);                                // distance to the globe's centre, in globe radii
  const fwd = V(0, 0, -1); fwd.addScaledVector(NADIR, -fwd.dot(NADIR)).normalize();
  const right = V(0, 0, 0).crossVectors(fwd, NADIR).normalize();    // x: across the path
  const RINGS = 44, SEG = 96, RIM = [0.35, 1.0];
  const pos = [], ll = [], shade = [], idx = [];
  const ring = (theta, lam, light, haze, alpha) => {
    for (let s = 0; s <= SEG; s += 1) {
      const phi = (s / SEG) * Math.PI * 2, cp = Math.cos(phi), sp = Math.sin(phi);
      const d = NADIR.clone().multiplyScalar(Math.cos(theta)).addScaledVector(fwd, Math.sin(theta) * cp).addScaledVector(right, Math.sin(theta) * sp);
      pos.push(d.x * SKY_R, d.y * SKY_R, d.z * SKY_R);
      // the surface point, in the frame (fwd, right, up = -NADIR)
      const nx = Math.sin(lam) * cp, ny = Math.sin(lam) * sp, nz = Math.cos(lam);
      ll.push(Math.atan2(nx, nz) / DEG, Math.asin(ny) / DEG);
      const nl = light == null ? Math.max(0, fwd.dot(SUN) * nx + right.dot(SUN) * ny - NADIR.dot(SUN) * nz) : light;
      shade.push(0.2 + 0.8 * nl, haze, alpha);
    }
  };
  for (let i = 0; i <= RINGS; i += 1) {
    const f = i / RINGS, theta = EARTH_RHO * (1 - (1 - f) * (1 - f));     // rings crowd towards the limb
    const lam = Math.asin(Math.min(1, k * Math.sin(theta))) - theta;
    const mu = Math.cos(Math.min(Math.PI / 2, theta + lam));
    ring(theta, lam, null, 0.02 + 0.98 * Math.pow(1 - mu, 9), 1);
  }
  const lamMax = Math.PI / 2 - EARTH_RHO;
  for (const r of RIM) ring(EARTH_RHO + r * DEG, lamMax, 1, 1, 1 - r / RIM[RIM.length - 1] * 0.999 - (r < RIM[RIM.length - 1] ? 0.25 : 0.001));
  const rows = RINGS + 1 + RIM.length;
  for (let i = 0; i + 1 < rows; i += 1) for (let s = 0; s < SEG; s += 1) {
    const a = i * (SEG + 1) + s, c = a + SEG + 1;
    idx.push(a, c, a + 1, a + 1, c, c + 1);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("ll", new THREE.Float32BufferAttribute(ll, 2));
  g.setAttribute("shade", new THREE.Float32BufferAttribute(shade, 3));
  g.setIndex(idx);
  const gTop = 1 - 0.008, gBot = 1 - ATLAS_GROUND_ROWS + 0.008;
  const mat = new THREE.ShaderMaterial({
    uniforms: { uSky: { value: sky }, uCloud: { value: clouds }, uShift: { value: new THREE.Vector2() }, uReady: { value: 0 } },
    vertexShader: `
      attribute vec2 ll; attribute vec3 shade;
      uniform vec2 uShift;
      varying vec2 vG; varying vec2 vC; varying vec3 vS;
      void main() {
        vG = vec2(ll.x / ${GROUND_LON.toFixed(4)} + uShift.x, mix(${gBot.toFixed(5)}, ${gTop.toFixed(5)}, clamp(ll.y / ${(2 * GROUND_LAT).toFixed(1)} + 0.5, 0.0, 1.0)));
        vC = vec2(ll.x + uShift.y, ll.y) / ${CLOUD_DEG.toFixed(1)};
        vS = shade;${SKY_VERTEX_TAIL}
      }`,
    fragmentShader: `
      uniform sampler2D uSky; uniform sampler2D uCloud; uniform float uReady;
      varying vec2 vG; varying vec2 vC; varying vec3 vS;
      void main() {
        vec3 g = mix(vec3(0.02, 0.07, 0.17), texture2D(uSky, vG).rgb, uReady);
        float c1 = texture2D(uCloud, vC).r;
        float c2 = texture2D(uCloud, vC * 5.0 + vec2(0.37, 0.11)).r;
        float cl = smoothstep(0.60, 0.86, c1 + (c2 - 0.5) * 0.34) * uReady;
        g *= 0.72 + 0.56 * c2;
        vec3 col = mix(g, vec3(0.88), cl) * vS.x;
        col = mix(col, vec3(0.36, 0.60, 1.0), vS.y);
        gl_FragColor = vec4(col * vS.z * vS.z, vS.z);
        #include <colorspace_fragment>
      }`,
    side: THREE.DoubleSide, depthWrite: false,
    blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
  });
  const mesh = new THREE.Mesh(g, mat);
  mesh.frustumCulled = false; mesh.renderOrder = 12;
  return { mesh, mat, triangles: idx.length / 3 };
}

// ---------------------------------------------------------------- entry

/* What lies outside every place of the station: the station itself in station coordinates (buildExterior; skip = the
 * parts not to draw, usually the place's own module), the sky, the stars and the Earth, the last three at infinity.
 * pos, quat: where the place's own origin and axes are in station coordinates; everything outside is moved the other
 * way, so the same station is seen from every place. -> { objects, triangles, update(t), dispose() } */
export function buildOutside({ skip = [], pos = null, quat = null } = {}) {
  const ext = buildExterior(skip);
  const extMat = bakedMaterial();
  const exterior = new THREE.Mesh(ext.geometry, extMat);
  exterior.frustumCulled = false;
  const loader = new THREE.TextureLoader();
  let live = true;
  const texture = (name, repeatT, onLoad) => {
    const t = loader.load(new URL(`./${name}`, import.meta.url).href, onLoad);
    t.colorSpace = THREE.SRGBColorSpace;
    t.wrapS = THREE.RepeatWrapping; t.wrapT = repeatT ? THREE.RepeatWrapping : THREE.ClampToEdgeWrapping;
    t.anisotropy = 4;
    return t;
  };
  let loaded = 0;
  const ready = () => { loaded += 1; if (live && loaded === 2) earth.mat.uniforms.uReady.value = 1; };
  const skyTex = texture("station_sky.webp", false, ready), cloudTex = texture("station_clouds.webp", true, ready);
  const sky = buildSky(skyTex), stars = buildStars(), earth = buildEarth(skyTex, cloudTex);

  const all = [exterior, sky.mesh, stars.pts, earth.mesh];
  if (quat || pos) {
    const inv = quat ? quat.clone().invert() : new THREE.Quaternion();
    for (const o of all) o.quaternion.copy(inv);                    // the sky's shaders take the rotation, not the position
    if (pos) exterior.position.copy(pos).negate().applyQuaternion(inv);
  }
  const DRIFT = 0.03;                                               // degrees of ground per second
  return {
    objects: all,
    triangles: ext.triangles + sky.triangles + earth.triangles,
    update(t) {
      stars.mat.uniforms.uTime.value = t;
      earth.mat.uniforms.uShift.value.set((t * DRIFT / GROUND_LON) % 1, (t * DRIFT * 1.25) % CLOUD_DEG);
    },
    dispose() {
      live = false;
      for (const o of [exterior, sky.mesh, stars.pts, earth.mesh]) o.geometry.dispose();
      for (const m of [extMat, sky.mat, stars.mat, earth.mat]) m.dispose();
      skyTex.dispose(); cloudTex.dispose();
    },
  };
}

export function buildStation() {
  const planes = roomPlanes();
  const room = buildRoom(planes);
  const out = buildOutside({ skip: ["pod"], pos: V(0, 9.4, -2.7) });   // the Command lookout on the Hub's roof
  const group = new THREE.Group();
  group.add(room.mesh, room.gauges, ...out.objects);
  return {
    group, background: 0x000000,
    // the media lies flush on the front window's frame (z = ZF, opening 4.24 x 2.25 m, frame face 0.07 m proud) and fills
    // the opening exactly: 2 mm in front of the frame's face
    stage: {
      distance: -ZF - 0.072, centre: { x: 0, y: 1.625, z: ZF + 0.072 },
      maxAngle: { w: (2 * Math.atan(2.12 / (-ZF - 0.072)) * 180) / Math.PI, h: (2 * Math.atan(1.125 / (-ZF - 0.072)) * 180) / Math.PI },
      depth: "off",
    },
    posture: "upright",
    triangles: room.triangles + out.triangles,
    update(t) {
      // the lights are steady on purpose: only the gauges behind the viewer, the stars and the Earth move
      room.gmat.uniforms.uTime.value = t;
      out.update(t);
    },
    dispose() {
      for (const o of [room.mesh, room.gauges]) o.geometry.dispose();
      for (const m of [room.mat, room.gmat]) m.dispose();
      out.dispose();
    },
  };
}
