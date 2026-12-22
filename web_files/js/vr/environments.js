/* VR backgrounds: low-poly scenes around the viewer, chosen in the Scenes picker and remembered with the other VR
 * settings (settings.js has the catalogue: background -> place -> variant). Built to cost about what the plain clear colour costs:
 *   - all lighting is baked into vertex colours when the scene is built (no live lights, no shadows, no post effects);
 *   - static parts are merged into one mesh per scene, so a scene is a handful of draw calls;
 *   - animation is a few uniforms (light levels, twinkle time) and small transforms (planet spin, a ship, star drift).
 * The baked colours come in three channels: base (fixed) + screen light x uScreen + lamp light x uLamp, so the light from
 * the screen and the lamps can change at run time without rebuilding.
 *
 * Frame: metres, the viewer's floor at y = 0, facing -Z; the app places the group at the recenter pose (x, z, yaw).
 * The media screen (1.5 m high at 1.4 m, i.e. about 56 x 87 degrees) floats in front; each scene puts its own big screen
 * or window behind that area.
 *
 *   const env = createEnvironment("cinema", { place, variant });   // null for "plain" or an unknown id
 *   A builder gets { place, variant } and builds only that place; an id it does not know means its first.
 *   scene.add(env.group); env.update(seconds); env.dispose();
 *   env.background: the clear colour this scene wants (a hex number), or null to keep the room's own
 *   env.stage: where the media screen stands in this place (settings.js normalizeStage), or none: the plain room's rules */
import * as THREE from "../vendor/three.module.min.js";
import { rng, lin, pointLight, dirLight, createBuilder, bakedMaterial, twinkleMaterial, points, starField } from "./env_common.js";
import { buildStation } from "./env_station.js";
import { buildHub, buildBay } from "./env_station_places.js";

// ---------------------------------------------------------------- cinema

/* A large stadium-seated cinema: the viewer sits in the centre of row 0, rows step down 0.55 m each towards a 32 x 17 m
 * screen 16 m ahead, so the screen fills about the angle the media screen covers. Light: the screen (uScreen), wall
 * sconces (uLamp), step lights and the projection booth window (fixed); a fibre-optic star ceiling twinkles. */
const CINEMA_LOOKS = {
  // the classic hall: red seats and curtains, warm sconces
  classic: { seat: 0x7a1420, seatDark: 0x4a0c14, curtain: 0x6a0e18, valance: 0x5a0c16, carpet: 0x2a1d24, riser: 0x1c1418, floor: 0x1a1418,
    sconce: 0xffb070, sconceGlow: 0xffa860, step: 0x9a6a30 },
  // the station's cinema hall: grey seats and drapes that do not pull the eye from the picture, cool lamps
  station: { seat: 0x3c4048, seatDark: 0x25282e, curtain: 0x2b2f37, valance: 0x24272d, carpet: 0x1e2126, riser: 0x15171b, floor: 0x15171a,
    sconce: 0xbcd0ff, sconceGlow: 0xa8c4ff, step: 0x3a6a9a },
};

function buildCinema({ look = "classic" } = {}) {
  const C = CINEMA_LOOKS[look] || CINEMA_LOOKS.classic;
  const ROW = 1.15, STEP = 0.55, FRONT_ROWS = 11, BACK_ROWS = 4;
  const XW = 19, ZSCREEN = -16, ZBACK = 5.6, CEIL = 12, SCREEN_W = 32, SCREEN_H = 17, SCREEN_CY = 1.6;
  const yRow = (k) => -STEP * k, zRow = (k) => -ROW * k;
  const floorFront = yRow(FRONT_ROWS) - 0.5;
  const lights = [];
  // the screen as a 4 x 3 grid of point lights on its surface (a cheap area light), pale blue-white
  for (let i = 0; i < 4; i += 1) for (let j = 0; j < 3; j += 1) {
    lights.push(pointLight(-SCREEN_W * 0.375 + i * SCREEN_W * 0.25, SCREEN_CY - SCREEN_H / 3 + j * SCREEN_H / 3, ZSCREEN + 0.3, 0xdfe6ff, 2.2, 13, "screen"));
  }
  const sconces = [];
  for (const side of [-1, 1]) for (let k = -3; k <= FRONT_ROWS; k += 3) {
    const s = { x: side * (XW - 0.15), y: yRow(k) + 3.2, z: zRow(k) };
    sconces.push(s);
    lights.push(pointLight(s.x - side * 0.4, s.y, s.z, C.sconce, 0.9, 2.2, "lamp"));
  }
  lights.push(pointLight(0, 8.2, ZBACK - 0.6, 0x9fb4ff, 0.6, 3, "base"));       // the booth window
  const b = createBuilder(lights, 0x0a0a10);
  const X = new THREE.Vector3(1, 0, 0), Y = new THREE.Vector3(0, 1, 0), Z = new THREE.Vector3(0, 0, 1);
  const nX = X.clone().negate(), nZ = Z.clone().negate();
  const rand = rng(7);

  // tiers: a top slab per row and the riser in front of it (facing the screen)
  const carpet = { albedo: C.carpet };
  for (let k = -BACK_ROWS; k <= FRONT_ROWS; k += 1) {
    const y = yRow(k), z = zRow(k);
    b.rect(new THREE.Vector3(0, y, z), X, nZ, XW, ROW / 2, carpet, 19, 1);
    b.rect(new THREE.Vector3(0, y - STEP / 2, z - ROW / 2), X, Y, XW, STEP / 2, { albedo: C.riser }, 19, 1);
  }
  // the floor in front of the first row and the stage
  const zFrontRow = zRow(FRONT_ROWS) - ROW / 2;
  b.rect(new THREE.Vector3(0, floorFront, (zFrontRow + ZSCREEN) / 2), X, nZ, XW, (zFrontRow - ZSCREEN) / 2, { albedo: C.floor }, 19, 3);
  b.box(0, floorFront + 0.3, ZSCREEN + 0.9, SCREEN_W + 1, 0.6, 1.8, { albedo: 0x16121a }, 0, { skip: "-y" });
  // seats: cushion + back, red, in a centre block and two side blocks; the viewer's own seat and the three in front of it
  // are left out
  const seat = { albedo: C.seat }, seatDark = { albedo: C.seatDark };
  const xs = [];
  for (let x = -4.8; x <= 4.81; x += 0.6) xs.push(x);
  for (let x = 6.6; x <= 17.4; x += 0.6) { xs.push(x); xs.push(-x); }
  for (let k = -BACK_ROWS; k <= FRONT_ROWS; k += 1) {
    const y = yRow(k), z = zRow(k) + 0.1;
    for (const x of xs) {
      if (k === 0 && Math.abs(x) < 0.5) continue;
      if (k === 1 && Math.abs(x) < 0.9) continue;      // the dock and its rows stand where these three seat backs would be
      b.box(x, y + 0.45, z, 0.52, 0.14, 0.5, seat, 0, { skip: "-y" });
      b.box(x, y + 0.72, z + 0.3, 0.52, 0.62, 0.1, seatDark, 0, { skip: "-y" });
      b.box(x + 0.3, y + 0.55, z + 0.05, 0.06, 0.25, 0.5, { albedo: 0x141014 }, 0, { skip: "-y" });
    }
  }
  // aisle step lights (fixed, warm), one per tier on both aisles
  for (let k = -BACK_ROWS; k <= FRONT_ROWS; k += 1) for (const x of [-5.7, 5.7]) {
    b.rect(new THREE.Vector3(x, yRow(k) - 0.06, zRow(k) - ROW / 2 - 0.005), X, Y, 0.35, 0.025, { albedo: 0x000000, emit: C.step });
  }
  // side walls with acoustic panels (alternating shade), back wall, ceiling
  const wallBottom = floorFront - 0.5, wallH = (CEIL - wallBottom) / 2, wallY = (CEIL + wallBottom) / 2;
  const zLen = (ZBACK - ZSCREEN) / 2, zMid = (ZBACK + ZSCREEN) / 2, nz = 22;
  const panels = (i, j) => (i % 2 ? 0.8 : 1) * (j === 0 ? 0.7 : 1);
  b.rect(new THREE.Vector3(-XW, wallY, zMid), Z, Y, zLen, wallH, { albedo: 0x2b2440, vary: panels }, nz, 10);
  b.rect(new THREE.Vector3(XW, wallY, zMid), nZ, Y, zLen, wallH, { albedo: 0x2b2440, vary: panels }, nz, 10);
  b.rect(new THREE.Vector3(0, wallY, ZBACK), nX, Y, XW, wallH, { albedo: 0x231e30 }, 12, 8);
  b.rect(new THREE.Vector3(0, CEIL, zMid), X, Z, XW, zLen, { albedo: 0x0c0c18 }, 10, 10);
  // the projection booth window and the sconces (the sconce glow is in the lamp channel, so it follows uLamp)
  b.rect(new THREE.Vector3(0, 8.2, ZBACK - 0.01), nX, Y, 1.2, 0.35, { albedo: 0x000000, emit: 0x8fa4e8 });
  for (const s of sconces) b.box(s.x, s.y, s.z, 0.12, 0.5, 0.7, { albedo: 0x000000, emit: C.sconceGlow, emitChannel: "lamp" }, 0, { skip: s.x > 0 ? "+x" : "-x" });
  // screen wall: the screen (faintly lit by its own light), a black masking frame, curtains to the sides
  b.rect(new THREE.Vector3(0, wallY, ZSCREEN - 0.05), X, Y, XW, wallH, { albedo: 0x0e0d12 }, 12, 8);
  b.rect(new THREE.Vector3(0, SCREEN_CY, ZSCREEN), X, Y, SCREEN_W / 2, SCREEN_H / 2, { albedo: 0x1c1d22 }, 8, 4);
  const curtain = { albedo: C.curtain };
  b.curtain(-XW, -SCREEN_W / 2 - 0.2, ZSCREEN + 0.35, wallBottom, CEIL, 0.5, 4, curtain);
  b.curtain(XW, SCREEN_W / 2 + 0.2, ZSCREEN + 0.35, wallBottom, CEIL, 0.5, 4, curtain);
  b.rect(new THREE.Vector3(0, SCREEN_CY + SCREEN_H / 2 + 1.2, ZSCREEN + 0.4), X, Y, XW, 1.2, { albedo: C.valance, vary: (i) => (i % 2 ? 0.75 : 1) }, 24, 1);

  const mat = bakedMaterial();
  const room = new THREE.Mesh(b.geometry(), mat);
  room.frustumCulled = false;

  // fibre-optic star ceiling
  const sr = rand, sp = [], ss = [], sph = [], st = [];
  for (let i = 0; i < 1400; i += 1) {
    sp.push((sr() * 2 - 1) * (XW - 0.5), CEIL - 0.02, ZSCREEN + 3 + sr() * (ZBACK - ZSCREEN - 3.5));
    ss.push(1.5 + sr() * 2); sph.push(sr());
    const w = 0.35 + sr() * 0.5; st.push(w, w * 0.95, w * 1.1);
  }
  const tmat = twinkleMaterial(1.3);
  const ceiling = points(sp, ss, sph, st, tmat);

  const group = new THREE.Group();
  group.add(room, ceiling);
  return {
    group, background: null, triangles: b.triangles,
    // the media stands on the cinema screen: just in front of it, at most as large as it, and never behind it
    stage: {
      distance: -ZSCREEN - 0.01, centre: { x: 0, y: SCREEN_CY, z: ZSCREEN + 0.01 },   // flush on the hall's screen (1 cm: depth precision at 16 m)
      maxAngle: { w: (2 * Math.atan(SCREEN_W / 2 / (-ZSCREEN - 0.01)) * 180) / Math.PI, h: (2 * Math.atan(SCREEN_H / 2 / (-ZSCREEN - 0.01)) * 180) / Math.PI },
      depth: "off",
    },
    posture: "upright",
    update(t) {
      tmat.uniforms.uTime.value = t;
      mat.uniforms.uLamp.value = 0.85 + 0.15 * Math.sin(t * 0.4);                        // a slow, barely visible breathing
      mat.uniforms.uScreen.value = 0.85 + 0.06 * Math.sin(t * 1.7) + 0.04 * Math.sin(t * 4.3 + 1);   // light from the picture
    },
    dispose() { room.geometry.dispose(); mat.dispose(); ceiling.geometry.dispose(); tmat.dispose(); },
  };
}

// ---------------------------------------------------------------- stars

/* Open night sky: a dense starfield with a Milky-Way band turning slowly, a dark ground disc with a faint ring so the
 * floor is never lost, and now and then a shooting star. */
function buildStars() {
  const sf = starField(9, 4200, 90, 0.5);
  const smat = twinkleMaterial(1.0);
  const stars = points(sf.pos, sf.size, sf.phase, sf.tint, smat);
  // ground: concentric rings, darker outwards, with a faint glowing ring at 3 m
  const b = createBuilder([], 0x000000);
  const ringSeg = 64, rings = [0, 1.5, 2.9, 3.1, 6, 12, 30];
  for (let r = 0; r + 1 < rings.length; r += 1) {
    const r0 = rings[r], r1 = rings[r + 1];
    const glow = r0 === 2.9;
    const look = glow ? { albedo: 0x000000, emit: 0x1d3550 } : { albedo: 0x000000, emit: [0x10141c, 0x0d1118, 0x10141c, 0x0a0d12, 0x06080b, 0x020304][r] };
    for (let s = 0; s < ringSeg; s += 1) {
      const a0 = (s / ringSeg) * Math.PI * 2, a1 = ((s + 1) / ringSeg) * Math.PI * 2;
      const p = (rr, a) => new THREE.Vector3(Math.cos(a) * rr, 0, Math.sin(a) * rr);
      b.quad(p(r0, a0), p(r0, a1), p(r1, a1), p(r1, a0), look);
    }
  }
  const gmat = bakedMaterial();
  const ground = new THREE.Mesh(b.geometry(), gmat);
  ground.frustumCulled = false;
  // shooting star: a short line that crosses a random part of the sky every ~9 s
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute("position", new THREE.Float32BufferAttribute([0, 0, 0, 0, 0, 0], 3));
  const lineMat = new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0 });
  const meteor = new THREE.Line(lineGeo, lineMat);
  meteor.frustumCulled = false;
  const mr = rng(5);
  let next = 4, start = -1, from = new THREE.Vector3(), dir = new THREE.Vector3();
  const group = new THREE.Group();
  group.add(stars, ground, meteor);
  return {
    group, background: 0x000000, triangles: 0,
    update(t) {
      smat.uniforms.uTime.value = t;
      stars.rotation.y = t * 0.004;
      if (start < 0 && t >= next) {
        start = t;
        const a = mr() * Math.PI * 2, el = 0.35 + mr() * 0.6;
        from.set(Math.cos(a) * Math.cos(el), Math.sin(el), Math.sin(a) * Math.cos(el)).multiplyScalar(80);
        dir.set(mr() - 0.5, -0.4 - mr() * 0.3, mr() - 0.5).normalize();
      }
      if (start >= 0) {
        const k = (t - start) / 0.8;
        if (k >= 1) { start = -1; next = t + 6 + mr() * 8; lineMat.opacity = 0; return; }
        const head = from.clone().addScaledVector(dir, 30 * k), tail = head.clone().addScaledVector(dir, -6);
        const p = lineGeo.attributes.position;
        p.setXYZ(0, tail.x, tail.y, tail.z); p.setXYZ(1, head.x, head.y, head.z); p.needsUpdate = true;
        lineMat.opacity = Math.sin(k * Math.PI);
      }
    },
    dispose() { stars.geometry.dispose(); smat.dispose(); ground.geometry.dispose(); gmat.dispose(); lineGeo.dispose(); lineMat.dispose(); },
  };
}

// ---------------------------------------------------------------- entry

// the station's places: the observation room (env_station.js) and its cinema hall (the cinema in grey)
const BUILDERS = {
  cinema: () => buildCinema(),
  station: (o) => (o.place === "cinema" ? buildCinema({ look: "station" }) : o.place === "hub" ? buildHub(o) : o.place === "bay" ? buildBay(o) : buildStation(o)),
  stars: buildStars,
};

export function createEnvironment(id, { place = "", variant = "" } = {}) {
  const build = BUILDERS[id];
  if (!build) return null;
  const env = build({ place, variant });
  env.id = id;
  env.place = place;
  env.variant = variant;
  env.group.name = `env:${id}`;
  return env;
}
