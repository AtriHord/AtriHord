/* Further places of the station background (Scenes > Station): the Hub, a two-storey atrium with a window wall, and the
 * Sleeping bay, a padded bunk looking out through an observation blister. Contract: see environments.js.
 * Both are one merged mesh with baked vertex light (env_common.js createBuilder) plus what lies outside
 * (env_station.js buildOutside: the arms, sky, stars, Earth). Lights are steady; nothing moves in front of the viewer
 * but the Earth's slow drift and the stars' twinkle.
 * The viewer's eye is at the height of the stage's centre after a recenter (app.js placeEnv), so the sight lines to the
 * media are known here: nothing may stand between the eye and the media's largest picture. */
import * as THREE from "../vendor/three.module.min.js";
import { rng, pointLight, dirLight, createBuilder, bakedMaterial } from "./env_common.js";
import { shapes, hash2, SUN, buildOutside, HUB } from "./env_station.js";

const V = (x, y, z) => new THREE.Vector3(x, y, z);
const UP = V(0, 1, 0), X = V(1, 0, 0), Z = V(0, 0, 1);
const deg = (halfSize, dist) => (2 * Math.atan(halfSize / dist) * 180) / Math.PI;

/* A rectangle of a plane (origin O, unit axes u, v, facing n) between (u0, v0) and (u1, v1). */
const rectOn = (S, O, u, v, n, u0, u1, v0, v1, look, cell) => {
  if (u1 - u0 < 1e-6 || v1 - v0 < 1e-6) return;
  const P = (s, t) => O.clone().addScaledVector(u, s).addScaledVector(v, t);
  S.patch(P(u0, v0), P(u1, v0), P(u1, v1), P(u0, v1), look, n, cell);
};
/* The same with rectangular holes [u0, u1, v0, v1] cut out (the holes must not overlap). */
const wallOn = (S, O, u, v, n, u0, u1, v0, v1, holes, look, cell) => {
  const us = [u0, u1], vs = [v0, v1];
  for (const h of holes) { us.push(h[0], h[1]); vs.push(h[2], h[3]); }
  us.sort((a, b) => a - b); vs.sort((a, b) => a - b);
  for (let i = 0; i + 1 < us.length; i += 1) for (let j = 0; j + 1 < vs.length; j += 1) {
    const cu = (us[i] + us[i + 1]) / 2, cv = (vs[j] + vs[j + 1]) / 2;
    if (holes.some((h) => cu > h[0] && cu < h[1] && cv > h[2] && cv < h[3])) continue;
    rectOn(S, O, u, v, n, us[i], us[i + 1], vs[j], vs[j + 1], look, cell);
  }
};
/* Leaves: small quads scattered in an ellipsoid (or on a wall, with a flat ellipsoid); random tilt gives the shading. */
const foliage = (b, rand, c, rx, ry, rz, count, size = 0.16) => {
  const GREENS = [0x2f6a2c, 0x3d8436, 0x4f9a3f, 0x2a5a30, 0x6aa84a, 0x356f3f];
  const a = V(0, 0, 0), u = V(0, 0, 0), w = V(0, 0, 0);
  for (let i = 0; i < count; i += 1) {
    do { a.set(rand() * 2 - 1, rand() * 2 - 1, rand() * 2 - 1); } while (a.lengthSq() > 1);
    const p = V(c.x + a.x * rx, c.y + a.y * ry, c.z + a.z * rz);
    u.set(rand() - 0.5, rand() - 0.5, rand() - 0.5).normalize();
    w.set(rand() - 0.5, rand() * 0.6 + 0.2, rand() - 0.5).cross(u).normalize();
    const s = size * (0.6 + rand() * 0.8), l = s * (1.2 + rand());
    const look = { albedo: GREENS[Math.floor(rand() * GREENS.length)] };
    b.quad(p.clone().addScaledVector(u, -s / 2), p.clone().addScaledVector(u, s / 2), p.clone().addScaledVector(u, s / 2).addScaledVector(w, l), p.clone().addScaledVector(u, -s / 2).addScaledVector(w, l), look);
  }
};

const place = (mesh, mat, out, extra) => {
  const group = new THREE.Group();
  group.add(mesh, ...out.objects);
  return Object.assign({
    group, background: 0x000000,
    update(t) { out.update(t); },
    dispose() { mesh.geometry.dispose(); mat.dispose(); out.dispose(); },
  }, extra);
};

// ---------------------------------------------------------------- the Hub

export function buildHub() {
  const { A, ZW, C, HW, H, YLOW, DW, DH } = HUB;
  const ZSTEP = -2.9;                                 // the floor steps down before the front window: the window's lower edge is below floor level, and the step must not hide it from the viewer's eye
  const EYE = 1.6;
  const WIN = { hw: 5.2, y0: -0.8, y1: 6.8 };         // the front window's opening
  const PANE = { hw: 4.1, y0: -0.75, y1: 3.95 };      // its central pane (between mullion centre lines): the media lies in it
  const SIDES = [0, 1, 2, 3, 4, 5, 6, 7].map(HUB.side);
  const GY = 3.6, GT = 0.25, GW = 2.6;                // the gallery: floor height (the side windows' middle mullion), thickness, width
  const LY = 6.0, LAND = { hw: 3.0, z0: C.z - 1.6, z1: C.z + 1.6 };   // the upper landing under the Command room
  const MEZZ = { hw: 4.3, z0: C.z + 3.3 };            // the back gallery reaches inwards as a deck (room for a bar and the like)
  const CMD = 9.4;                                    // the Command room's floor (env_station.js POD.y0)
  const HATCH = { x0: -1.95, x1: 2.6, z0: C.z - 0.65, z1: C.z + 0.65 };   // the stair's opening in the ceiling (on the ceiling's grid lines)

  const ao = (p, n) => {
    let f = 1;
    const near = (dist, facing) => {
      if (facing > 0.7 || dist > 1.2 || dist < -1) return;
      const s = Math.max(0, dist) / 1.2;
      f *= 0.55 + 0.45 * s * (2 - s);
    };
    for (const s of SIDES) near(A - ((p.x - C.x) * s.n.x + (p.z - C.z) * s.n.z), -(n.x * s.n.x + n.z * s.n.z));
    near(p.y - (p.z < ZSTEP ? YLOW : 0), n.y); near(H - p.y, -n.y);
    if (p.y < GY - GT + 0.01) {                       // under the gallery
      let best = -1, dm = -1e9;
      SIDES.forEach((s, i) => { const d = (p.x - C.x) * s.n.x + (p.z - C.z) * s.n.z; if (d > dm) { dm = d; best = i; } });
      if ((best >= 2 && best <= 6 && dm > A - GW) || (Math.abs(p.x) < MEZZ.hw && p.z > MEZZ.z0 && p.z < C.z + A)) f *= 0.72;
    }
    return Math.max(0.3, f);
  };
  const lights = [];
  for (const x of [-3.4, 0, 3.4]) lights.push(pointLight(x, -0.5, ZW - 1.5, 0xa3c0ff, 1.1, 6));                 // earthshine through the front window
  for (const x of [-2.7, 0, 2.7]) for (const y of [0.6, 2.6]) lights.push(pointLight(x, y, ZW + 0.5, 0xdfe6ff, 0.5, 4.5, "screen"));
  for (const [x, z] of [[-6, 2], [6, 2], [-6, 13], [6, 13], [0, 8], [0, 18]]) lights.push(pointLight(x, H - 0.8, z, 0xffc48a, 1.3, 6, "lamp"));
  // inside the four corridors
  const HALLS = [[HUB.doors.stubR, HUB.corridor.stub, 0xb07020], [HUB.doors.dorms, HUB.corridor.dorms, 0x2a9a50], [HUB.doors.cinema, HUB.corridor.cinema, 0x2a9a50], [HUB.doors.stubL, HUB.corridor.stub, 0xb07020]];
  for (const [i, len] of HALLS) {
    const s = SIDES[i];
    for (const t of [1.8, len - 2]) lights.push(pointLight(s.c.x + s.n.x * t, 2.0, s.c.z + s.n.z * t, 0xffd3a0, 0.7, 2.2, "lamp"));
  }

  // under the gallery (one per side, two by the back window), over the landing, in the hatch
  for (let i = 2; i <= 6; i += 1) for (const t of i === 4 ? [-3, 3] : [0]) {
    const s = SIDES[i];
    lights.push(pointLight(s.c.x - s.n.x * 1.3 + s.u.x * t, GY - GT - 0.3, s.c.z - s.n.z * 1.3 + s.u.z * t, 0xffc48a, 0.6, 2.6, "lamp"));
  }
  lights.push(pointLight(0.6, CMD - 0.5, C.z, 0xffc890, 0.9, 2.5, "lamp"));
  for (const x of [-2.2, 2.2]) lights.push(pointLight(x, GY - GT - 0.3, MEZZ.z0 + 2.6, 0xffc48a, 0.6, 2.6, "lamp"));       // under the deck
  for (let k = 0; k < 3; k += 1) {                    // lamps in the planter, shining up into the leaves
    const th = (k * 2 * Math.PI) / 3 + 0.5;
    lights.push(pointLight(C.x + 1.1 * Math.sin(th), 1.5, C.z + 1.1 * Math.cos(th), 0xffc070, 0.8, 2.4, "lamp"));
  }
  // the bar on the deck (lamps on the counter), the lounge corner under the deck (a lamp over each table)
  const BAR = { x0: -2.2, x1: 3.6, z: MEZZ.z0 + 1.4 }, BOOTHS = [[-2.4, MEZZ.z0 + 4.0], [2.4, MEZZ.z0 + 4.0]], SOFA = { z: C.z + A - 0.75 };
  for (const x of [-1.2, 0.7, 2.6]) lights.push(pointLight(x, GY + 1.45, BAR.z, 0xffb060, 0.5, 1.6, "lamp"));
  for (const [x, z] of BOOTHS) lights.push(pointLight(x, 1.75, z, 0xffb060, 0.7, 1.8, "lamp"));
  lights.push(pointLight(0, 1.6, SOFA.z - 1.2, 0xffb060, 0.6, 1.8, "lamp"));
  // the window niches under the side galleries (a lamp on each table), the sofa group at the front (lamps behind the eye line)
  const NICHES = [];
  for (const i of [2, 6]) for (const t of [-1.9, 1.9]) { const sd = SIDES[i]; NICHES.push({ s: sd, p: sd.c.clone().addScaledVector(sd.n, -1.6).addScaledVector(sd.u, t) }); }
  for (const { s: sd, p } of NICHES) lights.push(pointLight(p.x + sd.n.x * 0.45, 0.85, p.z + sd.n.z * 0.45, 0xffb060, 0.45, 1.3, "lamp"));
  for (const sx of [-1, 1]) lights.push(pointLight(sx * 4.15, 0.95, 0.35, 0xffb060, 0.45, 1.4, "lamp"));
  const b = createBuilder(lights, 0x05060a, { ao });
  const S = shapes(b);
  const panel = (sc, w = 1.2, h = 1.4) => (p) => 0.88 + 0.2 * hash2(Math.floor((p.x + p.z) / w) + sc, Math.floor(p.y / h));
  const WALL = { albedo: 0x5a5e66, tone: panel(3) };
  const DECK = { albedo: 0x4a4d54, tone: (p) => 0.86 + 0.2 * hash2(Math.floor(p.x / 0.9), Math.floor(p.z / 0.9)) };
  const CEILING = { albedo: 0x494c53, tone: panel(17, 1.5, 1.5) };
  const FRAME = { albedo: 0x1c1e22 }, TRIM = { albedo: 0x2a2d33 };
  const glow = (hex, channel = "lamp") => ({ albedo: 0x000000, emit: hex, emitChannel: channel });

  // ---- floor and ceiling: a grid of cells, each cut to the eight sides
  const CELL = 0.65, R0 = Math.ceil(A / Math.cos(Math.PI / 8) / CELL) + 1, tint = new THREE.Color();
  const clip = (poly) => {                                           // [x, z] corners -> the part inside the room
    for (const s of SIDES) {
      const d = (q) => A - ((q[0] - C.x) * s.n.x + (q[1] - C.z) * s.n.z), next = [];
      poly.forEach((q, k) => {
        const r = poly[(k + 1) % poly.length], dq = d(q), dr = d(r);
        if (dq >= 0) next.push(q);
        if ((dq > 0 && dr < 0) || (dq < 0 && dr > 0)) next.push([q[0] + ((r[0] - q[0]) * dq) / (dq - dr), q[1] + ((r[1] - q[1]) * dq) / (dq - dr)]);
      });
      poly = next;
      if (poly.length < 3) return [];
    }
    return poly;
  };
  const flat = (poly, y, look, m) => {
    const lk = { albedo: tint.copy(new THREE.Color(look.albedo)).multiplyScalar(look.tone(m)) };
    for (let k = 1; k + 1 < poly.length; k += 1) {
      const P = [poly[0], poly[k], poly[k + 1]].map((q) => V(q[0], y, q[1]));
      if (y > 1) b.tri(P[0], P[1], P[2], lk); else b.tri(P[0], P[2], P[1], lk);
    }
  };
  for (let ix = -R0; ix < R0; ix += 1) for (let iz = -R0; iz < R0; iz += 1) {
    const x0 = C.x + ix * CELL, z0 = C.z + iz * CELL, x1 = x0 + CELL, z1 = z0 + CELL;
    const poly = clip([[x0, z0], [x1, z0], [x1, z1], [x0, z1]]);
    if (!poly.length) continue;
    const y = (z0 + z1) / 2 < ZSTEP ? YLOW : 0, m = V((x0 + x1) / 2, y, (z0 + z1) / 2);
    flat(poly, y, DECK, m);
    if (!(m.x > HATCH.x0 && m.x < HATCH.x1 && m.z > HATCH.z0 && m.z < HATCH.z1)) flat(poly, H, CEILING, m);
  }
  const stepZ = Math.round((ZSTEP - C.z) / CELL) * CELL + C.z;        // the step's face, on the grid line the cells change height at
  rectOn(S, V(0, 0, stepZ), X, UP, Z.clone().negate(), -HW - 2, HW + 2, YLOW, 0, TRIM, 0.5);
  S.bar(V(-HW - 1.4, 0.012, stepZ + 0.05), V(HW + 1.4, 0.012, stepZ + 0.05), 0.05, 0.012, glow(0x15435e));

  // ---- the eight walls: windows on the straight sides, doorways on the diagonal ones
  SIDES.forEach((s, i) => {
    const inward = s.n.clone().negate();
    let holes;
    if (i === 0) holes = [[-WIN.hw, WIN.hw, WIN.y0, WIN.y1]];
    else if (i % 2 === 0) holes = [[-3.5, 3.5, 0.8, 6.4]];
    else holes = [[-DW, DW, 0, DH]];
    wallOn(S, s.c, s.u, UP, inward, -HW, HW, YLOW, H, holes, WALL, 0.7);
    const at = (a, y) => s.c.clone().addScaledVector(s.u, a).setY(y);
    const mull = (p, q, w = 0.12) => S.bar(p, q, 0.12, w, FRAME, s.n);          // 0.06 m proud of the glass plane, both sides
    if (i === 0) {
      for (const x of [-WIN.hw, -PANE.hw, PANE.hw, WIN.hw]) mull(at(x, WIN.y0), at(x, WIN.y1));
      for (const x of [-1.37, 1.37]) mull(at(x, PANE.y1), at(x, WIN.y1), 0.08);
      for (const y of [WIN.y0 + 0.05, PANE.y1, WIN.y1]) mull(at(-WIN.hw, y), at(WIN.hw, y));
    } else if (i % 2 === 0) {
      for (const x of [-3.5, 0, 3.5]) mull(at(x, 0.8), at(x, 6.4));
      for (const y of [0.8, 3.6, 6.4]) mull(at(-3.5, y), at(3.5, y));
    }
  });

  // ---- the corridors behind the four doorways: floor, walls, ceiling with a light strip, a door at the far end
  const HALL = { albedo: 0x6a6e76, tone: panel(23, 1.0, 1.15) }, HALLF = { albedo: 0x3c3f45 }, DOOR = { albedo: 0x30333a };
  const tunnel = (s, len, sign) => {
    const dir = s.n, side = s.u;
    const P = (t, s2, y) => s.c.clone().addScaledVector(dir, t).addScaledVector(side, s2).setY(y);
    S.patch(P(0, -DW, 0), P(0, DW, 0), P(len, DW, 0), P(len, -DW, 0), HALLF, UP, 0.5);
    S.patch(P(0, -DW, DH), P(0, DW, DH), P(len, DW, DH), P(len, -DW, DH), HALL, UP.clone().negate(), 0.5);
    S.patch(P(0, -DW, 0), P(len, -DW, 0), P(len, -DW, DH), P(0, -DW, DH), HALL, side, 0.5);
    S.patch(P(0, DW, 0), P(len, DW, 0), P(len, DW, DH), P(0, DW, DH), HALL, side.clone().negate(), 0.5);
    S.patch(P(len, -DW, 0), P(len, DW, 0), P(len, DW, DH), P(len, -DW, DH), DOOR, dir.clone().negate(), 0.5);
    S.bar(P(0.4, 0, DH - 0.02), P(len - 0.4, 0, DH - 0.02), 0.12, 0.03, glow(0xffd3a0));                 // the light strip
    S.bar(P(len - 0.03, -0.5, 2.05), P(len - 0.03, 0.5, 2.05), 0.04, 0.1, glow(sign));                   // the sign over the far door
    S.bar(P(len - 0.02, 0, 0), P(len - 0.02, 0, 1.95), 0.02, 0.02, FRAME);                               // its two leaves
    for (const s2 of [-1, 1]) S.bar(P(-0.03, s2 * (DW + 0.06), 0), P(-0.03, s2 * (DW + 0.06), DH + 0.12), 0.12, 0.12, FRAME, dir);
    S.bar(P(-0.03, -DW - 0.12, DH + 0.06), P(-0.03, DW + 0.12, DH + 0.06), 0.12, 0.12, FRAME, dir);
  };
  for (const [i, len, sign] of HALLS) tunnel(SIDES[i], len - 0.3, sign);     // green: a module behind the door; amber: closed until one docks
  // ---- the way up to the Command room: a gallery along the five rear sides, a landing hung in the middle of the room,
  // a stair through a hatch in the ceiling. The front side and the two forward diagonals stay open (the media's side).
  const SLAB = { albedo: 0x50545c, tone: panel(31, 1.3, 1.3) }, TREAD = { albedo: 0x3c3f45 }, RAIL = { albedo: 0x8a8d93 }, POST = { albedo: 0x2a2d33 };
  const corner = (r, j, y) => {                        // the corner between sides j and j + 1 of the octagon with apothem r
    const th = (j * Math.PI) / 4 + Math.PI / 8, R = r / Math.cos(Math.PI / 8);
    return V(C.x + R * Math.sin(th), y, C.z - R * Math.cos(th));
  };
  const railing = (p, q) => {                          // along p -> q (points at floor level of the walkway)
    const n = Math.max(1, Math.ceil(p.distanceTo(q) / 1.4)), up = (v, h) => v.clone().setY(v.y + h);
    for (let k = 0; k <= n; k += 1) { const m = p.clone().lerp(q, k / n); S.bar(m, up(m, 1.05), 0.04, 0.04, POST); }
    S.bar(up(p, 1.05), up(q, 1.05), 0.06, 0.05, RAIL); S.bar(up(p, 0.55), up(q, 0.55), 0.03, 0.03, POST);
  };
  for (let i = 2; i <= 6; i += 1) {
    const s = SIDES[i], P = (r, j, y) => corner(r, j, y), y0 = GY - GT;
    S.patch(P(A, i - 1, GY), P(A, i, GY), P(A - GW, i, GY), P(A - GW, i - 1, GY), SLAB, UP, 0.7);
    S.patch(P(A, i - 1, y0), P(A, i, y0), P(A - GW, i, y0), P(A - GW, i - 1, y0), SLAB, UP.clone().negate(), 0.7);
    S.patch(P(A - GW, i - 1, y0), P(A - GW, i, y0), P(A - GW, i, GY), P(A - GW, i - 1, GY), TRIM, s.n.clone().negate(), 0.7);
    if (i !== 4) railing(P(A - GW + 0.06, i - 1, GY), P(A - GW + 0.06, i, GY));
    if (i === 2 || i === 6) {                          // the open ends
      const j = i === 2 ? 1 : 6, f = s.u.clone().multiplyScalar(i === 2 ? -1 : 1);
      S.patch(P(A, j, y0), P(A - GW, j, y0), P(A - GW, j, GY), P(A, j, GY), TRIM, f, 0.7);
      railing(P(A - 0.06, j, GY).addScaledVector(f, -0.06), P(A - GW + 0.06, j, GY).addScaledVector(f, -0.06));
    }
  }
  for (let j = 1; j <= 6; j += 1) S.cyl(corner(A - GW + 0.2, j, 0), corner(A - GW + 0.2, j, GY - GT), 0.14, 0.14, POST, { sides: 12, caps: "" });
  // the back gallery's edge (now inside the deck)
  const ZE = C.z + A - GW, XE = (A - GW - 0.06) * Math.tan(Math.PI / 8), SX = 2.2, SW = 1.2;
  // the deck in front of the back gallery: slab, columns, railing (open where the stair from the floor arrives)
  S.box(0, GY - GT / 2, (MEZZ.z0 + ZE) / 2, 2 * MEZZ.hw, GT, ZE - MEZZ.z0, SLAB, { cell: 0.7, skip: "+z" });
  for (const x of [-MEZZ.hw + 0.2, 0, MEZZ.hw - 0.2]) S.cyl(V(x, 0, MEZZ.z0 + 0.2), V(x, GY - GT, MEZZ.z0 + 0.2), 0.14, 0.14, POST, { sides: 12, caps: "" });
  const MX = MEZZ.hw - 0.06, MZ = MEZZ.z0 + 0.06;
  const FX = 3.6;                                     // the floor stair's middle: left of the planter in the room's centre
  railing(V(-MX, GY, MZ), V(-FX - SW / 2, GY, MZ)); railing(V(-FX + SW / 2, GY, MZ), V(MX, GY, MZ));
  for (const sx of [-1, 1]) railing(V(sx * MX, GY, MZ), V(sx * XE, GY, ZE - 0.06));
  /* A straight stair of n steps from o (middle of its foot) along dir. */
  const stair = (o, dir, n, rise, going, w = SW) => {
    const side = V(0, 0, 0).crossVectors(UP, dir), top = o.clone().addScaledVector(dir, n * going).setY(o.y + n * rise);
    for (let k = 0; k < n; k += 1) {
      const c = o.clone().addScaledVector(dir, (k + 0.5) * going).setY(o.y + (k + 1) * rise - 0.03);
      S.obox(c, dir, UP, side, going / 2, 0.03, w / 2, TREAD, { cell: 1e9 });
      if (k % 3 === 1) for (const s of [-1, 1]) { const f = c.clone().addScaledVector(side, s * (w / 2 - 0.02)); S.bar(f, f.clone().setY(f.y + 1.0), 0.04, 0.04, POST); }
    }
    for (const s of [-1, 1]) {
      const a = o.clone().addScaledVector(side, s * (w / 2 - 0.02)), b2 = top.clone().addScaledVector(side, s * (w / 2 - 0.02));
      S.bar(a.clone().setY(a.y - 0.1), b2.clone().setY(b2.y - 0.1), 0.05, 0.28, TRIM);
      S.bar(a.clone().setY(a.y + 1.03), b2.clone().setY(b2.y + 1.03), 0.06, 0.05, RAIL);
    }
  };
  stair(V(-FX, 0, MEZZ.z0 - 19 * 0.26), Z, 19, GY / 19, 0.26);                      // floor -> the deck (it passes under the landing)
  const ZT = ZE - 13 * 0.28;
  stair(V(SX, GY, ZE), Z.clone().negate(), 13, (LY - GY) / 13, 0.28);               // deck -> the bridge
  S.box(SX, LY - 0.1, (ZT + LAND.z1) / 2, SW, 0.2, ZT - LAND.z1, SLAB, { cell: 0.7 });  // the bridge
  for (const s of [-1, 1]) railing(V(SX + s * (SW / 2 - 0.03), LY, ZT), V(SX + s * (SW / 2 - 0.03), LY, LAND.z1));
  // the landing, hung from the ceiling
  S.box(0, LY - 0.1, (LAND.z0 + LAND.z1) / 2, 2 * LAND.hw, 0.2, LAND.z1 - LAND.z0, SLAB, { cell: 0.7 });
  const LX = LAND.hw - 0.04;
  railing(V(-LX, LY, LAND.z0 + 0.04), V(LX, LY, LAND.z0 + 0.04));
  for (const s of [-1, 1]) railing(V(s * LX, LY, LAND.z0 + 0.04), V(s * LX, LY, LAND.z1 - 0.04));
  railing(V(-LX, LY, LAND.z1 - 0.04), V(SX - SW / 2, LY, LAND.z1 - 0.04)); railing(V(SX + SW / 2, LY, LAND.z1 - 0.04), V(LX, LY, LAND.z1 - 0.04));
  for (const sx of [-1, 1]) for (const z of [LAND.z0 + 0.04, LAND.z1 - 0.04]) S.cyl(V(sx * LX, LY + 1.05, z), V(sx * LX, H, z), 0.03, 0.03, POST, { sides: 6, caps: "" });
  stair(V(-2.45, LY, C.z), X, 19, (CMD - LY) / 19, 4.9 / 19);                       // landing -> the Command room, through the hatch
  // the hatch's shaft through the roof, lit from the Command room above
  const SH = [[V(HATCH.x0, 0, HATCH.z0), V(HATCH.x1, 0, HATCH.z0), Z], [V(HATCH.x1, 0, HATCH.z1), V(HATCH.x0, 0, HATCH.z1), Z.clone().negate()],
    [V(HATCH.x0, 0, HATCH.z1), V(HATCH.x0, 0, HATCH.z0), X], [V(HATCH.x1, 0, HATCH.z0), V(HATCH.x1, 0, HATCH.z1), X.clone().negate()]];
  for (const [p, q, f] of SH) S.patch(p.clone().setY(H), q.clone().setY(H), q.clone().setY(CMD), p.clone().setY(CMD), WALL, f, 0.5);
  S.patch(V(HATCH.x0, CMD - 0.02, HATCH.z0), V(HATCH.x1, CMD - 0.02, HATCH.z0), V(HATCH.x1, CMD - 0.02, HATCH.z1), V(HATCH.x0, CMD - 0.02, HATCH.z1), glow(0x6a5a40), UP.clone().negate(), 1e9);

  // ---- the middle of the room, under the landing: a round planter, its rim a bench all the way round
  {
    const RO = 2.3, RB = 1.75, RI = 1.6, SEAT = 0.45, BACK = 0.92, SOIL = 0.8, N = 40, rand = rng(71);
    const WOODL = { albedo: 0x4c3a28 }, RIM = { albedo: 0x3a3d44 }, EARTH = { albedo: 0x1e1710 };
    const at = (r, k, y) => V(C.x + r * Math.sin((k / N) * 2 * Math.PI), y, C.z + r * Math.cos((k / N) * 2 * Math.PI));
    const ring = (y, r0, r1, look) => { for (let k = 0; k < N; k += 1) S.patch(at(r0, k, y), at(r0, k + 1, y), at(r1, k + 1, y), at(r1, k, y), look, UP, 1e9); };
    const drum = (r, y0, y1, look) => S.cyl(V(C.x, y0, C.z), V(C.x, y1, C.z), r, r, look, { sides: N / 2, caps: "" });
    drum(RO - 0.12, 0, SEAT - 0.06, RIM);                         // the plinth, set back under the seat
    drum(RO, SEAT - 0.06, SEAT, WOODL); ring(SEAT, RO, RB, WOODL); ring(SEAT - 0.06, RO, RO - 0.12, WOODL);
    drum(RB, SEAT, BACK, RIM); ring(BACK, RB, RI, RIM); drum(RI, SOIL, BACK, RIM);   // the back rest = the planter's wall
    ring(SOIL, RI, 0, EARTH);
    // a small tree in the middle (it stays below the landing), shrubs and ferns around it
    S.cyl(V(C.x, SOIL, C.z), V(C.x + 0.1, 2.9, C.z - 0.05), 0.13, 0.08, { albedo: 0x4a3524 }, { sides: 8 });
    for (const [dx, dz] of [[0.7, 0.3], [-0.6, 0.5], [0.1, -0.8]]) S.bar(V(C.x + 0.1, 2.7, C.z - 0.05), V(C.x + dx, 3.5, C.z + dz), 0.05, 0.05, { albedo: 0x4a3524 });
    foliage(b, rand, V(C.x + 0.1, 3.7, C.z), 1.6, 0.95, 1.6, 700, 0.2);
    for (let k = 0; k < 7; k += 1) {
      const th = (k / 7) * 2 * Math.PI + 0.3, r = 0.95 + 0.25 * rand();
      foliage(b, rand, V(C.x + r * Math.sin(th), SOIL + 0.35 + 0.2 * rand(), C.z + r * Math.cos(th)), 0.5, 0.38, 0.5, 110, 0.13);
    }
    for (let k = 0; k < 3; k += 1) {                               // the lamps' glow among the plants
      const th = (k * 2 * Math.PI) / 3 + 0.5;
      S.cyl(V(C.x + 1.1 * Math.sin(th), SOIL, C.z + 1.1 * Math.cos(th)), V(C.x + 1.1 * Math.sin(th), SOIL + 0.06, C.z + 1.1 * Math.cos(th)), 0.07, 0.07, glow(0xffc070), { sides: 8 });
    }
  }
  // ---- furniture: the bar on the deck, the lounge corner under it
  {
    const UPH = { albedo: 0x2c4744 }, WOODD = { albedo: 0x3a2a1c, tone: panel(41, 0.6, 2) }, TOP = { albedo: 0x5a4028 }, DARK = { albedo: 0x1c1e22 };
    const WARM = 0xffb060;
    const bench = (y0, x, z, w, dir) => {               // the sitter looks along dir * Z
      S.box(x, y0 + 0.225, z, w, 0.45, 0.55, UPH, { cell: 0.5, skip: "-y" });
      S.box(x, y0 + 0.72, z - dir * 0.215, w, 0.55, 0.12, UPH, { cell: 0.5, skip: "-y" });
    };
    const table = (y0, x, z, w, d, h = 0.72) => {
      S.box(x, y0 + h, z, w, 0.05, d, TOP, { cell: 0.5 });
      S.box(x, y0 + h / 2, z, 0.1, h, 0.1, DARK, { cell: 1e9, skip: "+y,-y" });
      S.box(x, y0 + 0.015, z, 0.5, 0.03, 0.5, DARK, { cell: 1e9, skip: "-y" });
    };
    const stool = (y0, x, z, h = 0.76) => {
      S.cyl(V(x, y0 + h, z), V(x, y0 + h + 0.06, z), 0.18, 0.18, UPH, { sides: 12, caps: "1" });
      S.cyl(V(x, y0 + 0.02, z), V(x, y0 + h, z), 0.03, 0.03, POST, { sides: 6, caps: "" });
      S.cyl(V(x, y0, z), V(x, y0 + 0.02, z), 0.2, 0.2, DARK, { sides: 12, caps: "1" });
    };
    const lamp = (x, y, z, r = 0.09) => S.cyl(V(x, y, z), V(x, y + 0.16, z), r, r * 0.6, glow(WARM), { sides: 12 });
    // the bar: the counter along the deck's front, stools on the window side (the guests look across the room at the media)
    const bx = (BAR.x0 + BAR.x1) / 2, bw = BAR.x1 - BAR.x0;
    S.box(bx, GY + 0.525, BAR.z, bw, 1.05, 0.5, WOODD, { cell: 0.5, skip: "-y" });
    S.box(bx, GY + 1.08, BAR.z - 0.05, bw + 0.2, 0.06, 0.75, TOP, { cell: 0.5 });
    S.bar(V(BAR.x0, GY + 0.22, BAR.z - 0.33), V(BAR.x1, GY + 0.22, BAR.z - 0.33), 0.04, 0.04, RAIL);            // the foot rail
    S.bar(V(BAR.x0 + 0.1, GY + 0.99, BAR.z - 0.27), V(BAR.x1 - 0.1, GY + 0.99, BAR.z - 0.27), 0.02, 0.03, glow(0xa05a20));   // light under the counter's edge
    for (let k = 0; k < 7; k += 1) stool(GY, BAR.x0 + 0.5 + k * 0.8, BAR.z - 0.75);
    for (const x of [-1.2, 0.7, 2.6]) lamp(x, GY + 1.11, BAR.z + 0.1, 0.07);
    // the back bar: a low cabinet with bottles, behind the bartender
    const zb = BAR.z + 1.6, bb = { x0: BAR.x0, x1: 1.2 };
    S.box((bb.x0 + bb.x1) / 2, GY + 0.5, zb, bb.x1 - bb.x0, 1.0, 0.4, WOODD, { cell: 0.5, skip: "-y" });
    S.box((bb.x0 + bb.x1) / 2, GY + 1.02, zb, bb.x1 - bb.x0 + 0.06, 0.04, 0.46, TOP, { cell: 0.5 });
    S.bar(V(bb.x0 + 0.1, GY + 1.05, zb + 0.18), V(bb.x1 - 0.1, GY + 1.05, zb + 0.18), 0.03, 0.02, glow(0xa05a20));
    const rb = rng(52), GLASS = [0x2f5a34, 0x6a3a16, 0x8a6a2a, 0x24384e, 0x5a1e1e, 0xb8b09a];
    for (let x = bb.x0 + 0.18; x < bb.x1 - 0.1; x += 0.14 + 0.08 * rb()) {
      const h = 0.2 + 0.12 * rb(), look = { albedo: GLASS[Math.floor(rb() * GLASS.length)] };
      S.cyl(V(x, GY + 1.04, zb - 0.04), V(x, GY + 1.04 + h, zb - 0.04), 0.038, 0.038, look, { sides: 8, caps: "1" });
      S.cyl(V(x, GY + 1.04 + h, zb - 0.04), V(x, GY + 1.12 + h, zb - 0.04), 0.014, 0.014, look, { sides: 6, caps: "1" });
    }
    // two high tables further back on the deck
    for (const [x, z] of [[-2.6, ZE - 1.6], [-0.4, ZE - 0.9]]) {
      S.cyl(V(x, GY + 1.05, z), V(x, GY + 1.09, z), 0.36, 0.36, TOP, { sides: 16 });
      S.cyl(V(x, GY, z), V(x, GY + 1.05, z), 0.04, 0.04, POST, { sides: 8, caps: "" });
      S.cyl(V(x, GY, z), V(x, GY + 0.02, z), 0.25, 0.25, DARK, { sides: 12, caps: "1" });
      for (let k = 0; k < 3; k += 1) stool(GY, x + 0.62 * Math.sin(k * 2.1 + 0.4), z + 0.62 * Math.cos(k * 2.1 + 0.4));
    }
    // under the deck: two booths, each with a lamp hanging over its table
    for (const [x, z] of BOOTHS) {
      bench(0, x, z - 0.9, 1.9, 1); bench(0, x, z + 0.9, 1.9, -1);
      table(0, x, z, 1.5, 0.75);
      S.bar(V(x, 1.9, z), V(x, GY - GT, z), 0.015, 0.015, DARK);
      S.cyl(V(x, 1.72, z), V(x, 1.9, z), 0.2, 0.06, DARK, { sides: 12, caps: "" });
      lamp(x, 1.7, z, 0.07);
    }
    /* An armchair at c (floor level), the sitter looking along f. */
    const armchair = (c, f) => {
      const r = V(0, 0, 0).crossVectors(UP, f).normalize(), at = (df, dr, y) => c.clone().addScaledVector(f, df).addScaledVector(r, dr).setY(c.y + y);
      S.obox(at(0, 0, 0.21), r, UP, f, 0.375, 0.21, 0.35, UPH, { cell: 0.5, skip: "-y" });
      S.obox(at(-0.3, 0, 0.62), r, UP, f, 0.375, 0.25, 0.06, UPH, { cell: 0.5, skip: "-y" });
      for (const s2 of [-1, 1]) S.obox(at(0, s2 * 0.375, 0.5), r, UP, f, 0.05, 0.1, 0.35, UPH, { cell: 1e9, skip: "-y" });
    };
    const roundTable = (c, r = 0.3, h = 0.5) => {
      S.cyl(c.clone().setY(c.y + h), c.clone().setY(c.y + h + 0.04), r, r, TOP, { sides: 16 });
      S.cyl(c.clone(), c.clone().setY(c.y + h), 0.035, 0.035, POST, { sides: 8, caps: "" });
      S.cyl(c.clone(), c.clone().setY(c.y + 0.02), r * 0.7, r * 0.7, DARK, { sides: 12, caps: "1" });
    };
    // the window niches under the side galleries: two armchairs looking out, a small table with a lamp between them
    for (const { s: sd, p } of NICHES) {
      for (const s2 of [-1, 1]) armchair(p.clone().addScaledVector(sd.u, s2 * 0.75), sd.n.clone().addScaledVector(sd.u, -s2 * 0.25).normalize());
      const tc = p.clone().addScaledVector(sd.n, 0.45);
      roundTable(tc); lamp(tc.x, 0.54, tc.z, 0.05);
    }
    // the front, either side of the viewer: a sofa and a low table looking at the media, an armchair further out, a
    // side table with a lamp behind the eye line. All of it stays below the picture and out of its sight lines.
    for (const sx of [-1, 1]) {
      bench(0, sx * 2.7, 0.2, 2.2, -1);
      for (const s2 of [-1, 1]) S.box(sx * 2.7 + s2 * 1.16, 0.33, 0.2, 0.12, 0.66, 0.6, UPH, { cell: 0.5, skip: "-y" });
      table(0, sx * 2.7, -1.0, 1.1, 0.5, 0.4);
      armchair(V(sx * 4.9, 0, -0.9), V(-sx * 0.55, 0, -0.83).normalize());
      roundTable(V(sx * 4.15, 0, 0.35), 0.26, 0.55); lamp(sx * 4.15, 0.59, 0.35, 0.06);
    }
    // under the back gallery: a long sofa below the window, a low table, two armchairs
    bench(0, 0, SOFA.z, 3.6, -1);
    for (const sx of [-1, 1]) S.box(sx * 1.86, 0.33, SOFA.z, 0.12, 0.66, 0.6, UPH, { cell: 0.5, skip: "-y" });
    table(0, 0, SOFA.z - 1.2, 1.4, 0.6, 0.4);
    lamp(0, 0.43, SOFA.z - 1.2, 0.06);
    for (const sx of [-1, 1]) {
      const x = sx * 1.5, z = SOFA.z - 2.3;
      S.box(x, 0.21, z, 0.75, 0.42, 0.7, UPH, { cell: 0.5, skip: "-y" });
      S.box(x, 0.62, z - 0.3, 0.75, 0.5, 0.12, UPH, { cell: 0.5, skip: "-y" });
      for (const s2 of [-1, 1]) S.box(x + s2 * 0.375, 0.5, z, 0.1, 0.2, 0.7, UPH, { cell: 1e9, skip: "-y" });
    }
  }
  // ceiling lamps (their glow only; the light is baked)
  for (const [x, z] of [[-6, 2], [6, 2], [-6, 13], [6, 13], [0, 8], [0, 18]]) S.cyl(V(x, H - 0.012, z), V(x, H - 0.02, z), 0.35, 0.35, glow(0xffc48a), { sides: 16 });

  const mat = bakedMaterial();
  const mesh = new THREE.Mesh(b.geometry(), mat);
  mesh.frustumCulled = false;
  const out = buildOutside({ skip: ["core"] });        // station coordinates are the Hub's own
  const dist = -ZW - 0.064;                           // 4 mm in front of the mullions' faces
  return place(mesh, mat, out, {
    triangles: b.triangles + out.triangles,
    // the media lies in the front window's central pane, flush on its mullions
    stage: { distance: dist, centre: { x: 0, y: EYE, z: -dist }, maxAngle: { w: deg(4.0, dist), h: deg(2.25, dist) }, depth: "off",
      frame: { x0: -WIN.hw, x1: WIN.hw, y0: WIN.y0, y1: WIN.y1 } },          // the stick may grow the picture over the whole window
    posture: "upright",
  });
}

// ---------------------------------------------------------------- the Sleeping bay

/* The viewer lies in a bunk; in the bay's own frame they are upright at the origin (eye at y = 0) looking along -Z at
 * the bay's "ceiling", which opens into an observation blister with a window. Lying down, the X-held tilt leans the
 * whole place back until that window is over the face. The bunk is the wall behind the viewer's back (z = +0.3), the
 * feet are towards -Y. */
export function buildBay() {
  const HW = 1.25, Y0 = -1.95, Y1 = 0.6, Z0 = -1.15, Z1 = 0.3;         // the bay (the dock, 1.2 m away and below, stays inside)
  const OP = { hw: 1.1, hh: 0.75 };                                     // the opening in front of the face
  const ZG = -3.0, GL = { hw: 2.2, hh: 1.3 }, BL = { hw: 2.45, hh: 1.55 };   // the blister's window plane, its pane, its end wall

  const lights = [];
  lights.push(pointLight(-1.05, 0.3, -0.15, 0xffb070, 0.5, 0.9, "lamp"));       // the reading lamp
  lights.push(pointLight(0.6, -1.5, -0.4, 0xff9050, 0.12, 1.2, "lamp"));       // night light at the feet
  for (const x of [-1.2, 1.2]) lights.push(pointLight(x, -0.9, ZG - 0.8, 0xa3c0ff, 0.5, 2.5));      // earthshine through the blister
  for (const x of [-0.9, 0.9]) lights.push(pointLight(x, 0, ZG + 0.5, 0xdfe6ff, 0.35, 2.2, "screen"));
  const ao = (p, n) => {
    if (p.z < Z0 - 0.01) return 1;
    let f = 1;
    for (const d of [HW - Math.abs(p.x), p.y - Y0, Y1 - p.y, p.z - Z0, Z1 - p.z]) {
      if (d < 0.02 || d > 0.4) continue;
      const s = d / 0.4;
      f *= 0.6 + 0.4 * s * (2 - s);
    }
    return f;
  };
  const b = createBuilder(lights, 0x040405, { ao });
  const S = shapes(b);

  // quilted padding: cushions of 0.3 m with dark seams
  const quilt = (ax, ay) => (p) => {
    const u = p[ax] / 0.3 + 20, v = p[ay] / 0.3 + 20, fu = u - Math.floor(u), fv = v - Math.floor(v);
    const seam = Math.min(fu, 1 - fu, fv, 1 - fv);
    return (seam < 0.1 ? 0.45 : 0.8 + 0.6 * Math.min(0.33, seam)) * (0.92 + 0.14 * hash2(Math.floor(u), Math.floor(v)));
  };
  const PAD = 0x6a6258, PAD_D = 0x4d473f;
  const FRAME = { albedo: 0x1a1b1e }, DARK = { albedo: 0x0e0f11 }, STRAP = { albedo: 0x8a7a50 }, METAL = { albedo: 0x70747a };
  const glow = (hex) => ({ albedo: 0x000000, emit: hex, emitChannel: "lamp" });
  const nX = X.clone().negate(), nZ = Z.clone().negate(), nY = UP.clone().negate();

  // the bay: the bunk behind, the sides, head and foot, the front with its opening
  rectOn(S, V(0, 0, Z1), X, UP, nZ, -HW, HW, Y0, Y1, { albedo: PAD, tone: quilt("x", "y") }, 0.05);
  for (const sx of [-1, 1]) rectOn(S, V(sx * HW, 0, 0), Z, UP, sx > 0 ? nX : X, Z0, Z1, Y0, Y1, { albedo: PAD_D, tone: quilt("z", "y") }, 0.05);
  rectOn(S, V(0, Y1, 0), X, Z, nY, -HW, HW, Z0, Z1, { albedo: PAD_D, tone: quilt("x", "z") }, 0.05);
  rectOn(S, V(0, Y0, 0), X, Z, UP, -HW, HW, Z0, Z1, { albedo: PAD_D, tone: quilt("x", "z") }, 0.05);
  wallOn(S, V(0, 0, Z0), X, UP, Z, -HW, HW, Y0, Y1, [[-OP.hw, OP.hw, -OP.hh, OP.hh]], { albedo: PAD, tone: quilt("x", "y") }, 0.05);
  // the opening's rim, with a dim amber line left and right
  for (const sx of [-1, 1]) {
    S.bar(V(sx * (OP.hw + 0.03), -OP.hh - 0.06, Z0 + 0.02), V(sx * (OP.hw + 0.03), OP.hh + 0.06, Z0 + 0.02), 0.06, 0.06, FRAME, Z);
    S.bar(V(sx * (OP.hw + 0.075), -OP.hh, Z0 + 0.03), V(sx * (OP.hw + 0.075), OP.hh, Z0 + 0.03), 0.012, 0.012, glow(0x3a1c06), Z);
  }
  for (const sy of [-1, 1]) S.bar(V(-OP.hw - 0.06, sy * (OP.hh + 0.03), Z0 + 0.02), V(OP.hw + 0.06, sy * (OP.hh + 0.03), Z0 + 0.02), 0.06, 0.06, FRAME, Z);
  // the sleeping bag on the bunk with two straps, a pillow edge
  S.box(0, -1.1, Z1 - 0.07, 1.0, 1.6, 0.14, { albedo: 0x2f4a5a, tone: (p) => 0.8 + 0.25 * hash2(Math.floor(p.y / 0.2), 3) }, { cell: 0.1, skip: "+z" });
  for (const y of [-0.7, -1.4]) S.bar(V(-0.62, y, Z1 - 0.15), V(0.62, y, Z1 - 0.15), 0.05, 0.012, STRAP, Z);
  S.box(0, -0.12, Z1 - 0.05, 0.7, 0.3, 0.1, { albedo: 0x9a968c }, { cell: 0.1, skip: "+z" });
  // the reading lamp on the left, a stowage net with things in it on the right, a handrail at the head
  S.bar(V(-HW + 0.01, 0.38, -0.05), V(-HW + 0.12, 0.33, -0.12), 0.02, 0.02, METAL);
  S.cyl(V(-HW + 0.12, 0.33, -0.12), V(-HW + 0.2, 0.27, -0.17), 0.02, 0.05, METAL, { sides: 12, caps: "" });
  S.cyl(V(-HW + 0.199, 0.271, -0.169), V(-HW + 0.2, 0.27, -0.17), 0.04, 0.04, glow(0xffb070), { sides: 12 });
  for (const [y, z, w, h, hex] of [[-0.75, -0.45, 0.28, 0.2, 0x7a4a3a], [-0.5, -0.1, 0.2, 0.3, 0x3a5a6a], [-1.0, -0.15, 0.3, 0.16, 0x8a8a7a]]) S.box(HW - 0.06, y, z, 0.1, h, w, { albedo: hex }, { cell: 0.1, skip: "+x" });
  for (let i = 0; i <= 8; i += 1) S.bar(V(HW - 0.125, -1.2, -0.7 + i * 0.1), V(HW - 0.125, -0.3, -0.7 + i * 0.1), 0.006, 0.006, { albedo: 0xb0b0a8 });
  for (let j = 0; j <= 9; j += 1) S.bar(V(HW - 0.125, -1.2 + j * 0.1, -0.7), V(HW - 0.125, -1.2 + j * 0.1, 0.1), 0.006, 0.006, { albedo: 0xb0b0a8 });
  S.bar(V(-0.5, Y1 - 0.06, -0.5), V(0.5, Y1 - 0.06, -0.5), 0.03, 0.03, METAL);

  // the blister: a dark funnel widening from the opening to the window's end wall
  const c0 = (sx, sy) => V(sx * OP.hw, sy * OP.hh, Z0), c1 = (sx, sy) => V(sx * BL.hw, sy * BL.hh, ZG);
  const FUN = { albedo: 0x1d1f23, tone: (p) => 0.85 + 0.3 * hash2(Math.floor(p.z / 0.5), Math.floor((p.x + p.y) / 0.6)) };
  S.patch(c0(-1, -1), c0(1, -1), c1(1, -1), c1(-1, -1), FUN, UP, 0.25);
  S.patch(c0(-1, 1), c0(1, 1), c1(1, 1), c1(-1, 1), FUN, nY, 0.25);
  S.patch(c0(-1, -1), c0(-1, 1), c1(-1, 1), c1(-1, -1), FUN, X, 0.25);
  S.patch(c0(1, -1), c0(1, 1), c1(1, 1), c1(1, -1), FUN, nX, 0.25);
  wallOn(S, V(0, 0, ZG), X, UP, Z, -BL.hw, BL.hw, -BL.hh, BL.hh, [[-GL.hw, GL.hw, -GL.hh, GL.hh]], FRAME, 0.25);
  // the outside of the bay's front wall, seen from nowhere, is left open

  const mat = bakedMaterial();
  const mesh = new THREE.Mesh(b.geometry(), mat);
  mesh.frustumCulled = false;
  // a berth on the Dorms' outer roof edge, reclined: the view goes outwards and 35 degrees up, the head towards the station
  const sd = HUB.side(HUB.doors.dorms), d = sd.n, el = 0.61;
  const view = V(0, 0, 0).addScaledVector(d, Math.cos(el)).addScaledVector(UP, Math.sin(el));
  const head = V(0, 0, 0).addScaledVector(UP, Math.cos(el)).addScaledVector(d, -Math.sin(el));
  const back = view.clone().negate();
  const quat = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(V(0, 0, 0).crossVectors(head, back), head, back));
  const out = buildOutside({ skip: ["dorms"], pos: sd.c.clone().addScaledVector(d, HUB.corridor.dorms + HUB.DORM.len - 0.4).setY(HUB.DORM.y1 - 0.4), quat });
  const dist = -ZG - 0.002;
  return place(mesh, mat, out, {
    triangles: b.triangles + out.triangles,
    // the media lies on the blister's pane (4.4 x 2.6 m), smaller than it, so the window shows around the picture
    stage: { distance: dist, centre: { x: 0, y: 0, z: -dist }, maxAngle: { w: deg(1.7, dist), h: deg(0.956, dist) }, depth: "off",
      frame: { x0: -BL.hw + 0.01, x1: BL.hw - 0.01, y0: -BL.hh + 0.01, y1: BL.hh - 0.01 } },   // the stick may grow the picture over the blister's whole end wall
    posture: "lying",
    compact: true, near: mesh,                        // its walls are nearer than the library wall: they show only while watching, the outside always
  });
}
