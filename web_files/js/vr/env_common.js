/* Shared building blocks of the VR backgrounds (environments.js and the env_*.js scene files): a seeded rng,
 * baked vertex-colour lighting (createBuilder: rect/box/beam/curtain/quad -> one merged BufferGeometry with
 * cbase/cscreen/clamp colour channels), the baked material (uScreen/uLamp uniforms), twinkling star points.
 * See environments.js for the scene contract. */
import * as THREE from "../vendor/three.module.min.js";

// ---------------------------------------------------------------- helpers

export function rng(seed) {                                // mulberry32: the same scene every time
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const lin = (hex) => new THREE.Color(hex);          // sRGB hex -> linear working colour (three's colour management)

/* A light for baking: point (pos) or directional (dir, pointing FROM the surface TO the light).
 * channel: "base" | "screen" | "lamp". range: distance at which a point light has fallen to half. */
export const pointLight = (x, y, z, hex, intensity, range, channel = "base") => ({ pos: new THREE.Vector3(x, y, z), color: lin(hex), intensity, range, channel });
export const dirLight = (x, y, z, hex, intensity, channel = "base") => ({ dir: new THREE.Vector3(x, y, z).normalize(), color: lin(hex), intensity, channel });

/* Collects triangles with three colour channels, baked from the lights at build time.
 * hooks (optional): { ao(p, n) -> 0..1 } scales all received light at a point (ambient occlusion); a light may carry
 * vis(p, n) -> 0..1, its visibility from a point (asked only where the surface faces the light). */
export function createBuilder(lights, ambient, hooks = {}) {
  const pos = [], base = [], scr = [], lamp = [];
  const amb = lin(ambient);
  const L = new THREE.Vector3(), c0 = new THREE.Color(), c1 = new THREE.Color(), c2 = new THREE.Color();
  const shade = (p, n, albedo, emit, emitChannel) => {
    c0.setRGB(amb.r, amb.g, amb.b); c1.setRGB(0, 0, 0); c2.setRGB(0, 0, 0);
    for (const l of lights) {
      let k;
      if (l.dir) k = Math.max(0, n.dot(l.dir)) * l.intensity;
      else {
        L.subVectors(l.pos, p);
        const d = L.length() || 1e-6;
        const ndl = Math.max(0, n.dot(L) / d);
        k = ndl * l.intensity / (1 + (d / l.range) * (d / l.range));
      }
      if (k <= 0) continue;
      if (l.vis) { k *= l.vis(p, n); if (k <= 0) continue; }
      const t = l.channel === "screen" ? c1 : l.channel === "lamp" ? c2 : c0;
      t.r += l.color.r * k; t.g += l.color.g * k; t.b += l.color.b * k;
    }
    c0.multiply(albedo); c1.multiply(albedo); c2.multiply(albedo);
    if (hooks.ao) { const ao = hooks.ao(p, n); c0.multiplyScalar(ao); c1.multiplyScalar(ao); c2.multiplyScalar(ao); }
    if (emit) {
      const t = emitChannel === "lamp" ? c2 : emitChannel === "screen" ? c1 : c0;
      t.r += emit.r; t.g += emit.g; t.b += emit.b;
    }
    base.push(c0.r, c0.g, c0.b); scr.push(c1.r, c1.g, c1.b); lamp.push(c2.r, c2.g, c2.b);
  };
  const e1 = new THREE.Vector3(), e2 = new THREE.Vector3(), nrm = new THREE.Vector3();
  const tri = (a, b, c, albedo, emit, emitChannel) => {
    e1.subVectors(b, a); e2.subVectors(c, a); nrm.crossVectors(e1, e2).normalize();
    for (const p of [a, b, c]) { pos.push(p.x, p.y, p.z); shade(p, nrm, albedo, emit, emitChannel); }
  };
  const P = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()];
  const api = {
    /* A rectangle centred at c spanned by unit vectors u, v (normal = u x v faces the viewer side), half sizes hu, hv,
     * split into nu x nv cells so point lights shade it smoothly. look: { albedo hex, emit hex?, emitChannel?, vary?: f(i,j)->scale } */
    rect(c, u, v, hu, hv, look, nu = 1, nv = 1) {
      const albedo = lin(look.albedo), emit = look.emit != null ? lin(look.emit) : null;
      const a2 = new THREE.Color();
      for (let i = 0; i < nu; i += 1) {
        for (let j = 0; j < nv; j += 1) {
          const s0 = -hu + (2 * hu * i) / nu, s1 = -hu + (2 * hu * (i + 1)) / nu;
          const t0 = -hv + (2 * hv * j) / nv, t1 = -hv + (2 * hv * (j + 1)) / nv;
          P[0].copy(c).addScaledVector(u, s0).addScaledVector(v, t0);
          P[1].copy(c).addScaledVector(u, s1).addScaledVector(v, t0);
          P[2].copy(c).addScaledVector(u, s1).addScaledVector(v, t1);
          P[3].copy(c).addScaledVector(u, s0).addScaledVector(v, t1);
          const k = look.vary ? look.vary(i, j) : 1;
          a2.copy(albedo).multiplyScalar(k);
          tri(P[0], P[1], P[2], a2, emit, look.emitChannel);
          tri(P[0], P[2], P[3], a2, emit, look.emitChannel);
        }
      }
    },
    /* An axis-aligned box (rotated by ry about Y around its centre); faces: skip some with { skip: "-y,+z" }. */
    box(cx, cy, cz, w, h, d, look, ry = 0, opts = {}) {
      const c = new THREE.Vector3(cx, cy, cz), q = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), ry);
      const X = new THREE.Vector3(1, 0, 0).applyQuaternion(q), Y = new THREE.Vector3(0, 1, 0), Z = new THREE.Vector3(0, 0, 1).applyQuaternion(q);
      const hx = w / 2, hy = h / 2, hz = d / 2, skip = opts.skip || "", n = opts.cells || 1;
      const face = (id, nrmV, hn, u, hu, v, hv) => {
        if (skip.includes(id)) return;
        api.rect(c.clone().addScaledVector(nrmV, hn), u, v, hu, hv, look, n, n);
      };
      const nX = X.clone().negate(), nZ = Z.clone().negate();
      face("+x", X, hx, nZ, hz, Y, hy);
      face("-x", nX, hx, Z, hz, Y, hy);
      face("+y", Y, hy, X, hx, nZ, hz);
      face("-y", Y.clone().negate(), hy, X, hx, Z, hz);
      face("+z", Z, hz, X, hx, Y, hy);
      face("-z", nZ, hz, nX, hx, Y, hy);
    },
    /* A beam (square cross-section s) from a to b. */
    beam(a, b, s, look) {
      const d = new THREE.Vector3().subVectors(b, a), len = d.length();
      const dir = d.clone().normalize();
      const side = Math.abs(dir.y) > 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
      const u = new THREE.Vector3().crossVectors(dir, side).normalize(), v = new THREE.Vector3().crossVectors(u, dir).normalize();
      const mid = a.clone().addScaledVector(d, 0.5), h = s / 2;
      // four long sides, normals u, v, -u, -v; each rect spans (dir, other)
      api.rect(mid.clone().addScaledVector(u, h), dir, v, len / 2, h, look);
      api.rect(mid.clone().addScaledVector(v, h), u, dir, h, len / 2, look);
      api.rect(mid.clone().addScaledVector(u, -h), v, dir, h, len / 2, look);
      api.rect(mid.clone().addScaledVector(v, -h), dir, u, len / 2, h, look);
    },
    /* A vertical curtain of folds: from x0 to x1 at depth z, y0..y1; folds of the given depth and count. */
    curtain(x0, x1, z, y0, y1, depth, folds, look) {
      const albedo = lin(look.albedo), nx = folds * 8, ny = 6;
      const at = (i, j) => {
        const f = i / nx;
        return new THREE.Vector3(x0 + (x1 - x0) * f, y0 + ((y1 - y0) * j) / ny, z + depth * 0.5 * (1 + Math.sin(f * folds * Math.PI * 2)));
      };
      for (let i = 0; i < nx; i += 1) {
        for (let j = 0; j < ny; j += 1) {
          const a = at(i, j), b = at(i + 1, j), c = at(i + 1, j + 1), d = at(i, j + 1);
          if (x1 > x0) { tri(a, b, c, albedo, null); tri(a, c, d, albedo, null); } else { tri(a, c, b, albedo, null); tri(a, d, c, albedo, null); }
        }
      }
    },
    /* A quad from four corners (counter-clockwise seen from the lit side). */
    quad(a, b, c, d, look) {
      const albedo = lin(look.albedo), emit = look.emit != null ? lin(look.emit) : null;
      tri(a, b, c, albedo, emit, look.emitChannel); tri(a, c, d, albedo, emit, look.emitChannel);
    },
    /* A quad with a normal per corner (round surfaces: the light runs smoothly over the facets). */
    quadN(a, b, c, d, na, nb, nc, nd, look) {
      const albedo = lin(look.albedo), emit = look.emit != null ? lin(look.emit) : null;
      for (const [p, n] of [[a, na], [b, nb], [c, nc], [a, na], [c, nc], [d, nd]]) { pos.push(p.x, p.y, p.z); shade(p, n, albedo, emit, look.emitChannel); }
    },
    /* A single triangle (counter-clockwise seen from the lit side). */
    tri(a, b, c, look) {
      tri(a, b, c, lin(look.albedo), look.emit != null ? lin(look.emit) : null, look.emitChannel);
    },
    geometry() {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute("cbase", new THREE.Float32BufferAttribute(base, 3));
      g.setAttribute("cscreen", new THREE.Float32BufferAttribute(scr, 3));
      g.setAttribute("clamp", new THREE.Float32BufferAttribute(lamp, 3));
      g.computeBoundingSphere();
      return g;
    },
    get triangles() { return pos.length / 9; },
  };
  return api;
}

export function bakedMaterial() {
  return new THREE.ShaderMaterial({
    uniforms: { uScreen: { value: 1 }, uLamp: { value: 1 } },
    vertexShader: `
      attribute vec3 cbase; attribute vec3 cscreen; attribute vec3 clamp;
      uniform float uScreen; uniform float uLamp;
      varying vec3 vC;
      void main() {
        vC = cbase + cscreen * uScreen + clamp * uLamp;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      varying vec3 vC;
      void main() {
        gl_FragColor = vec4(vC, 1.0);
        #include <colorspace_fragment>
      }`,
    side: THREE.DoubleSide,
  });
}

/* Twinkling points (stars, fibre-optic ceiling). positions: Float32Array xyz; one size (px) and tint per point. */
export function twinkleMaterial(speed = 1) {
  return new THREE.ShaderMaterial({
    uniforms: { uTime: { value: 0 }, uSpeed: { value: speed } },
    vertexShader: `
      attribute float size; attribute float phase; attribute vec3 tint;
      uniform float uTime; uniform float uSpeed;
      varying vec3 vC;
      void main() {
        float tw = 0.7 + 0.3 * sin(uTime * uSpeed * (0.6 + fract(phase * 7.13) * 1.8) + phase * 6.2831);
        vC = tint * tw;
        gl_PointSize = size;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      varying vec3 vC;
      void main() {
        float r = length(gl_PointCoord - 0.5);
        float a = 1.0 - smoothstep(0.15, 0.5, r);
        if (a < 0.04) discard;
        gl_FragColor = vec4(vC * a, 1.0);
        #include <colorspace_fragment>
      }`,
  });
}
export function points(positions, sizes, phases, tints, material) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  g.setAttribute("size", new THREE.Float32BufferAttribute(sizes, 1));
  g.setAttribute("phase", new THREE.Float32BufferAttribute(phases, 1));
  g.setAttribute("tint", new THREE.Float32BufferAttribute(tints, 3));
  g.computeBoundingSphere();
  const p = new THREE.Points(g, material);
  p.frustumCulled = false;
  return p;
}

/* Stars on a sphere of radius r (inside the camera's 100 m far plane). band: share of stars pulled into a Milky-Way band. */
export function starField(seed, count, r, band = 0) {
  const rand = rng(seed), pos = [], size = [], phase = [], tint = [];
  const palette = [0xffffff, 0xcfe0ff, 0xfff1d6, 0xffd6b0, 0xb8ccff].map(lin);
  const tilt = new THREE.Quaternion().setFromEuler(new THREE.Euler(0.5, 0.3, 0.9));
  const v = new THREE.Vector3();
  for (let i = 0; i < count; i += 1) {
    const inBand = rand() < band;
    const u = rand() * 2 - 1, a = rand() * Math.PI * 2;
    let y = inBand ? (rand() + rand() + rand() - 1.5) * 0.12 : u;
    const s = Math.sqrt(Math.max(0, 1 - y * y));
    v.set(s * Math.cos(a), y, s * Math.sin(a));
    if (inBand) v.applyQuaternion(tilt);
    pos.push(v.x * r, v.y * r, v.z * r);
    const bright = inBand ? 0.25 + rand() * 0.35 : Math.pow(rand(), 3) * 0.9 + 0.15;
    size.push(inBand ? 1.5 + rand() : 1.5 + Math.pow(rand(), 4) * 3.5);
    phase.push(rand());
    const c = palette[Math.floor(rand() * palette.length)];
    tint.push(c.r * bright, c.g * bright, c.b * bright);
  }
  return { pos, size, phase, tint };
}
