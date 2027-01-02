// More AtriHord scenes (1.15.0), in a file of their own. scenes.js builds the set and hands out what a scene is built from
// (VisPresets.kit: the shared equations, the channel helpers, the tail of every composite); VisPresets.add() takes
// the scenes of this file into the set, after its own.
//
// Everything said at the top of scenes.js holds here: a scene draws into CHANNELS, not colours (red = low end,
// green = mids, blue = highs), every band has a continuous layer (its level) and accents on its onsets, and the
// shared tail maps the channels to the design's colours and caps the flash.
//
// All scenes here are drawn in the composite alone (no feedback: CLEAR_WARP), so every edge is sharp at any size.
// In a composite: p = from the centre, the shorter side of the screen is 1, y runs down. q10 / q15 / q16 are the
// kick / snare / hat envelopes, q29 / q27 / q28 the low / mid / high levels (0..1), q11..q14, q17, q30, q31 are the
// scene's own. A scene without waves and shapes has no use for the tunnel's q1..q5 either: Sky Burst takes them.
// What a scene keeps from frame to frame lives in variables of its own on `a` - never under a name MilkDrop sets
// itself every frame (sx, sy, dx, dy, cx, cy, rot, zoom, warp, decay): those start over each frame.
(function () {
  'use strict';
  const { TAU, preset, tail, SHORT, BAND3, BAND_LVL, STARS, CLEAR_WARP } = window.VisPresets.kit;

  const P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;`;
  const H1 = (name) => `float ${name}(float n) { return fract(sin(n * 127.1) * 43758.5453); }`;
  const H2 = (name) => `float ${name}(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }`;
  const STAR_TAIL = (C, lowMix, groundMix) => tail(C, lowMix, groundMix, 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));');
  const DT = 'a.dt = 1 / Math.max(20, a.fps || 60);';

  // -- Sky Burst: fireworks over water, with a town on the far shore. Every kick bursts a large shell (low), every
  //    snare a smaller one (mids), every hat a crackle (highs). A shell is a ring of sparks that the air slows and
  //    that sinks as it fades; each spark draws a short streak. The ages of the shells in seconds: q11, q12, q13, q4
  //    (four kick shells), q17, q30 (two snare shells), q1, q2 (two crackles); q14, q31, q3 count the onsets, and a
  //    shell's number picks its place and its sparks. Music without a kick still gets a shell now and then.
  const skyComp = (C) => `
${H1('sbH')}
vec2 sbAt(float id, float hw, float hz) { return vec2((sbH(id * 3.1 + 0.7) - 0.5) * 1.5 * hw, mix(0.31 - hz, hz - 0.3, sbH(id * 5.3 + 1.9))); }
float sbBurst(vec2 p, vec2 c, float age, float id, float n, float size) {
  vec2 d = p - c - vec2(0.0, 0.045 * age * age);
  float r = length(d);
  float fa = atan(d.y, d.x) / ${TAU} * n + sbH(id + 0.31);
  float h = sbH(mod(floor(fa), n) * 1.37 + id * 17.0);
  float lat = (fract(fa) - 0.5 - 0.3 * (h - 0.5)) * ${TAU} / n * r;
  float reach = size * (0.72 + 0.28 * h);
  float hd = reach * (1.0 - exp(-3.0 * age));
  float tl = reach * (1.0 - exp(-3.0 * max(age - 0.18, 0.0)));
  float off = max(max(tl - r, r - hd), 0.0);
  float w = 0.003 + 0.008 * size;
  float d2 = lat * lat + off * off;
  float along = clamp((r - tl) / max(hd - tl, 1e-4), 0.0, 1.0);
  float tw = mix(1.0, 0.5 + 0.5 * sin(time * 38.0 + h * 90.0), smoothstep(0.6, 1.0, age));
  float fade = exp(-1.6 * age) * (1.0 - smoothstep(1.6, 2.4, age));
  return (exp(-d2 / (w * w)) * (0.3 + 0.7 * along * along) * 2.4 + exp(-d2 / (w * w * 14.0)) * 0.35) * tw * fade
       + exp(-r * r / 0.0016) * exp(-12.0 * age) * 1.6;
}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT};
  float hz = 0.5 * aspect.y / ${SHORT} - 0.14;                               // the water line
  float wet = step(hz, p.y);
  vec2 s = p;                                                                // below the line: the sky, mirrored
  if (wet > 0.5) { s.y = 2.0 * hz - p.y; s.x += 0.005 * sin(p.y * 170.0 + q5 * 3.0) * (1.0 + 8.0 * min(p.y - hz, 0.14)); }
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 4; i++) {
    float fi = float(i);
    float age = i == 0 ? q11 : (i == 1 ? q12 : (i == 2 ? q13 : q4));
    float id = q14 - mod(q14 - fi, 4.0);
    vec2 c = sbAt(id, hw, hz);
    float size = 0.25 + 0.14 * sbH(id * 7.7);
    ch.r += 1.5 * sbBurst(s, c, age, id, 30.0, size) + sbBurst(s, c, age, id + 0.5, 15.0, size * 0.55);
  }
  for (int i = 0; i < 2; i++) {
    float fi = float(i);
    float age = i == 0 ? q17 : q30;
    float id = q31 - mod(q31 - fi, 2.0) + 5000.0;
    ch.g += sbBurst(s, sbAt(id, hw, hz), age, id, 22.0, 0.15 + 0.08 * sbH(id * 7.7));
  }
  for (int i = 0; i < 2; i++) {
    float fi = float(i);
    float age = i == 0 ? q1 : q2;
    float id = q3 - mod(q3 - fi, 2.0) + 9000.0;
    ch.b += 1.3 * sbBurst(s, sbAt(id, hw, hz), age * 1.8, id, 12.0, 0.075);
  }
  // the glow over the far shore, and the town in front of it with its windows
  ch.r += exp(-abs(s.y - hz) * 13.0) * (0.1 + 0.45 * q29 + 0.3 * q10);
  float bx = floor(s.x * 26.0);
  float town = step(hz - 0.012 - 0.05 * sbH(bx * 1.7 + 4.0) * sbH(bx * 0.37 + 9.0), s.y);
  vec2 wc = vec2(s.x * 104.0, (hz - s.y) * 220.0);
  float wl = step(sbH(floor(wc.x) * 7.3 + floor(wc.y) * 13.1), 0.16 + 0.5 * q27) * step(0.25, fract(wc.x)) * step(0.3, fract(wc.y));
  ch = ch * (1.0 - town) + vec3(0.0, town * wl * (0.25 + 0.6 * q27 + 0.3 * q15), 0.0);
  ch *= mix(1.0, 0.5, wet);
  ${STARS('(1.0 - wet) * (1.0 - town)', 'star')}
  ${STAR_TAIL(C, 'p.x / hw + 0.5', '0.5 - p.y * 1.4')}
}`;

  // -- Jelly Drift: eight jellyfish rise through the water. Each belongs to a band: its bell draws together on that
  //    band's onset, which pushes it upward (q11, q14, q17: how far each band's jellyfish have risen), and it glows
  //    with the band's level. Tentacles trail behind and sway (q12). Plankton glints with the highs.
  const jellyComp = (C) => `
${H1('jdH')}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 8; i++) {
    float fi = float(i);
    float band = mod(fi, 3.0);
    ${BAND_LVL}
    float trav = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
    float h = jdH(fi * 3.3 + 1.0);
    float sz = 0.06 + 0.07 * jdH(fi * 7.1 + 2.0);                            // half the width of the bell
    float span = 2.0 * hh + 7.0 * sz;                                        // from below the picture to above it
    float tt = trav * (0.7 + 0.6 * h) + h * 31.0;
    float lap = floor(tt / span);
    vec2 c = vec2((jdH(fi * 5.7 + lap * 1.3) - 0.5) * 1.8 * hw + 0.03 * sin(q12 * 0.7 + fi * 2.0), hh + 1.5 * sz - (tt - lap * span));
    vec2 q = (p - c) / sz;
    if (abs(q.x) > 2.4 || q.y < -1.5 || q.y > 5.6) continue;
    float e1 = 2.0 * px / sz;
    float beat = 0.22 * env + 0.05 * sin(q12 * 2.0 + fi * 1.9);              // how far the bell is drawn together
    float wx = 1.0 - beat, hy = 0.8 + 0.6 * beat;
    float e = length(vec2(q.x / wx, min(q.y, 0.0) / hy));
    float lip = 0.16 * (0.6 + 0.4 * cos(q.x / wx * 15.708));                 // the scalloped rim
    float inside = (1.0 - smoothstep(1.0 - e1, 1.0, e)) * (1.0 - smoothstep(lip - e1, lip, q.y));
    float ribs = pow(abs(cos(atan(q.x / wx, 0.25 - min(q.y, 0.0) / hy) * 3.5)), 10.0);
    float heart = exp(-pow((length(vec2(q.x, (q.y + 0.42 * hy) * 1.6)) - 0.27) / 0.07, 2.0));
    float bell = inside * (0.14 + 0.75 * smoothstep(0.55, 1.0, e) + 0.3 * ribs * e + 0.5 * heart);
    float tn = 0.0;
    if (q.y > 0.0) {
      float len = 3.0 + 2.0 * h;
      for (int k = 0; k < 5; k++) {
        float fk = float(k) - 2.0;
        float sw = 0.13 * sin(q.y * 3.2 - q12 * 3.0 - trav * 30.0 + fk * 1.7 + fi) * min(q.y, 1.5);
        float dx = q.x - fk * 0.38 * wx - sw;
        tn += exp(-dx * dx / 0.004) * max(0.0, 1.0 - q.y / (len * (0.7 + 0.3 * jdH(fi + fk * 3.1 + 7.0))));
      }
      float fr = q.x - 0.16 * sin(q.y * 6.0 - q12 * 4.0 + fi) * min(q.y, 1.0);
      tn = 0.55 * tn + exp(-fr * fr / (0.02 + 0.03 * q.y)) * max(0.0, 1.0 - q.y / 1.8) * 0.6;
    }
    ch += (bell + tn) * (0.3 + 0.9 * lvl + env) * (0.55 + 0.45 * jdH(fi * 9.0)) * ${BAND3};
  }
  // plankton, the light from above
  vec2 pg = p * 26.0 + vec2(0.0, q13);
  float ph = fract(sin(dot(floor(pg), vec2(12.9898, 78.233))) * 43758.5453);
  vec2 pf = fract(pg) - 0.5 - (vec2(fract(ph * 7.3), fract(ph * 13.7)) - 0.5) * 0.7;
  ch.b += step(0.8, ph) * smoothstep(0.09, 0.0, length(pf)) * (0.12 + 0.5 * q28 + 1.2 * q16 * fract(ph * 31.0));
  float top = exp(-(p.y + hh) * 2.4);
  ch.g += pow(0.5 + 0.5 * sin(p.x * 7.0 + p.y * 2.5 + q12 * 0.4), 8.0) * top * (0.03 + 0.12 * q27);
  ch.r += top * top * (0.05 + 0.25 * q29);
  ${tail(C, 'uv.y * 1.3', 'uv.y * 1.2 - 0.1')}
}`;

  // -- Contour Map: the height lines of a land that drifts past (q13). The low ground belongs to the low end, the
  //    slopes to the mids, the summits to the highs: each band's lines light with its level and thicken on its
  //    onset. The bass lifts the whole land, the kick sends a swell outward through it (q11), and a light runs
  //    along the lines of the summits with the hats (q17). Every fourth line is drawn heavier, as on a map.
  const contourComp = (C) => `
${H2('cmH')}
float cmN(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  return mix(mix(cmH(i), cmH(i + vec2(1.0, 0.0)), f.x), mix(cmH(i + vec2(0.0, 1.0)), cmH(i + vec2(1.0, 1.0)), f.x), f.y);
}
float cmF(vec2 x) {
  mat2 m = mat2(0.8, 0.6, -0.6, 0.8);
  float s = 0.5 * cmN(x);
  x = m * x * 2.03 + 7.1; s += 0.25 * cmN(x);
  x = m * x * 2.01 + 3.3; s += 0.125 * cmN(x);
  return s / 0.875;
}
shader_body {
  ${P}
  vec2 g = p * 1.9 + vec2(q13, q13 * 0.37);
  float rr = length(p);
  float h = cmF(g) * (0.82 + 0.3 * q29) + 0.018 * (0.3 + q10) * sin(rr * 13.0 - q11);
  float v = h * 26.0;
  float fw = fwidth(v) + 1e-4;
  float lev = floor(v + 0.5);
  float dl = abs(v - lev) / fw;                                              // to the nearest line, in pixels
  float band = lev < 11.5 ? 0.0 : (lev < 15.5 ? 1.0 : 2.0);
  ${BAND_LVL}
  float heavy = 1.0 - step(0.5, mod(lev, 4.0));
  float wd = 0.5 + 0.6 * heavy + 0.5 * env;
  float ln = 1.0 - smoothstep(wd, wd + 1.2, dl);
  float ants = band > 1.5 ? 0.7 + 0.3 * sin(${TAU} * ((g.x + g.y) * 3.0 - q17)) : 1.0;
  vec3 ch = ln * ants * (0.25 + 0.8 * lvl + 0.35 * env + 0.25 * heavy) * ${BAND3};
  float fl = floor(v);
  ch += vec3(1.0 - step(11.5, fl), step(11.5, fl) * (1.0 - step(15.5, fl)), step(15.5, fl)) * (0.03 + 0.1 * vec3(q29, q27, q28));
  ${tail(C, 'h * 2.2 - 0.5', '0.75 - h')}
}`;

  // -- Circuit Traces: a circuit board that slides past (q13). Traces run across it and, dimmer, up and down it, in
  //    lanes, with the 45-degree steps of a real board and a via here and there. Every trace belongs to a band:
  //    pulses run along it, pushed on by that band's onsets (q11, q14, q17). Chips sit on the board; the cells of a
  //    chip's die change with its band's onsets (q30, q31, q12 count them) and flash with them.
  const circuitComp = (C) => `
${H2('ctH')}
float ctLvl(float i, float L, float sd) { return (floor(ctH(vec2(i, L + sd)) * 3.0) - 1.0) * 0.25; }
// the trace of the lane u is in (a lane is one unit high): x = how far from its centre line, y = the lane, z = its via
vec3 ctTrace(vec2 u, float sd, float upx) {
  float L = floor(u.y);
  float x = u.x * 0.5 + ctH(vec2(L, sd + 1.0)) * 9.0;
  float i = floor(x), xl = (x - i) * 2.0;
  float a = ctLvl(i - 1.0, L, sd), b = ctLvl(i, L, sd), c = ctLvl(i + 1.0, L, sd);
  float ha = abs(b - a) * 0.5, hc = abs(c - b) * 0.5;
  float y = b, k = 1.0;
  if (xl < ha) { y = mix(a, b, 0.5 + 0.5 * xl / ha); k = 0.7071; }
  else if (2.0 - xl < hc) { y = mix(b, c, 0.5 - 0.5 * (2.0 - xl) / hc); k = 0.7071; }
  float dv = length(vec2(xl - 1.0, u.y - L - 0.5 - b));
  float via = step(0.7, ctH(vec2(i + 0.5, L + sd))) * (1.0 - smoothstep(0.14, 0.14 + upx, dv)) * smoothstep(0.06, 0.06 + upx, dv);
  return vec3(abs(u.y - L - 0.5 - y) * k, L, via);
}
shader_body {
  ${P}
  vec2 u = p * 12.0 + vec2(q13, q13 * 0.6);
  float upx = 12.0 * px;
  vec3 ch = vec3(0.015, 0.02, 0.015);
  for (int k = 0; k < 2; k++) {
    vec2 uu = k == 0 ? u : vec2(u.y + 0.5, u.x);
    float sd = k == 0 ? 0.0 : 50.0;
    vec3 t = ctTrace(uu, sd, upx);
    float hL = ctH(vec2(t.y, sd + 7.0));
    float band = floor(hL * 3.0);
    ${BAND_LVL}
    float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
    float on = step(0.3, fract(hL * 13.0));
    float ln = on * (1.0 - smoothstep(0.05, 0.05 + upx, t.x));
    float pk = fract(uu.x * 0.06 * (fract(hL * 29.0) < 0.5 ? 1.0 : -1.0) - ph + hL * 5.0);
    float pulse = pow(pk, 10.0);                                             // a head with its tail behind it
    float halo = on * exp(-t.x * t.x / 0.04);
    ch += (ln * (0.13 + 0.3 * lvl + 2.0 * pulse * (0.25 + lvl + env)) + halo * pulse * 0.5 * (lvl + env)
        + on * t.z * (0.3 + 0.6 * lvl + 0.8 * env)) * (k == 0 ? 1.0 : 0.6) * ${BAND3};
  }
  vec2 cg = u / vec2(6.0, 4.0);
  vec2 ci = floor(cg), cf = (fract(cg) - 0.5) * vec2(6.0, 4.0);
  float chh = ctH(ci + 31.0);
  if (chh > 0.55) {
    vec2 hs = vec2(1.2 + fract(chh * 7.0), 0.7 + 0.5 * fract(chh * 13.0));   // half the size of the chip
    vec2 dq = abs(cf) - hs;
    float sdf = max(dq.x, dq.y);
    float body = 1.0 - smoothstep(0.0, upx, sdf);
    float rimc = 1.0 - smoothstep(0.035, 0.035 + upx, abs(sdf));
    float pin = (1.0 - smoothstep(0.07, 0.07 + upx, abs(fract(cf.x / 0.4) - 0.5) * 0.4)) * step(abs(cf.x), hs.x - 0.1) * step(0.0, dq.y) * (1.0 - step(0.22, dq.y));
    float band = floor(fract(chh * 5.0) * 3.0);
    ${BAND_LVL}
    float cnt = band < 0.5 ? q30 : (band < 1.5 ? q31 : q12);
    float die = step(0.55, ctH(floor(cf * 3.0) + ci * 3.1 + cnt)) * (1.0 - smoothstep(-0.14, -0.14 + upx, sdf));
    ch = ch * (1.0 - body) + (rimc * (0.3 + 0.8 * lvl + 0.8 * env) + pin * (0.25 + 0.7 * lvl) + die * (0.04 + 0.25 * lvl + 0.9 * env) + body * 0.02) * ${BAND3};
  }
  ${tail(C, 'uv.x', '0.35')}
}`;

  // -- String Lights: five strings of bulbs hang across the night, the lower ones nearer. The bulbs take the bands in
  //    turn; each glows with its band's level, and a brighter stretch runs along the string, moved on by that band's
  //    onsets (q11, q14, q17: the eased counts), on which some of its bulbs flare. The kick sets the strings
  //    swinging (q30).
  const lightsComp = (C) => `
${H1('slH')}
shader_body {
  ${P}
  float hh = 0.5 * aspect.y / ${SHORT};
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float fi = float(i);
    float dep = 0.55 + 0.1125 * fi;
    float span = 0.75 + 0.35 * slH(fi + 9.0);
    float y0 = (-0.84 + 0.34 * fi) * hh;
    float sag = (0.07 + 0.05 * slH(fi + 3.0)) * (1.0 + 0.3 * q30 * sin(fi * 1.7 + 1.0));
    float xx = p.x + (slH(fi) - 0.5) * span + 0.012 * q30 * cos(fi * 2.3);
    float xl = xx / span - floor(xx / span + 0.5);
    float cy = y0 + sag * (1.0 - 4.0 * xl * xl);
    float slope = 8.0 * xl * sag / span;
    float dc = abs(p.y - cy - 0.013 * dep) / sqrt(1.0 + slope * slope);
    ch += (1.0 - smoothstep(0.001, 0.001 + px, abs(p.y - cy) / sqrt(1.0 + slope * slope))) * 0.05 * dep
        + exp(-dc * dc / (0.0022 * dep * dep)) * 0.09 * dep * (0.25 + vec3(q29 + 0.6 * q10, q27 + 0.6 * q15, q28 + 0.6 * q16));
    float bs = 0.06 * dep;
    float bj = floor(xx / bs + 0.5);
    for (int n = -1; n <= 1; n++) {
      float j = bj + float(n);
      float bl = j * bs / span - floor(j * bs / span + 0.5);
      vec2 d = vec2(xx - j * bs, p.y - (y0 + sag * (1.0 - 4.0 * bl * bl) + 0.013 * dep));
      float band = mod(j + fi, 3.0);
      ${BAND_LVL}
      float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
      float hb = slH(j * 0.731 + fi * 13.7);
      float run = pow(0.5 + 0.5 * cos(${TAU} * (j / 12.0 - cnt / 4.0) + fi), 3.0);
      float b = 0.1 + 0.2 * run + 0.9 * lvl * (0.35 + 0.65 * run) + 1.1 * env * step(0.45, fract(hb * 7.0 + floor(cnt + 0.5) * 0.381));
      float r0 = 0.0085 * dep * (1.0 + 0.25 * env);
      float dd = length(d);
      ch += ((1.0 - smoothstep(r0, r0 + px, dd)) * 1.3 + exp(-dd * dd / (r0 * r0 * 9.0)) * 0.55) * b * dep * ${BAND3};
    }
  }
  ch.r += exp(-(hh - p.y) * 7.0) * (0.06 + 0.25 * q29);
  ${STARS('1.0', 'star')}
  ${STAR_TAIL(C, 'uv.x * 0.6 + 0.2', '1.0 - uv.y * 0.8')}
}`;

  // -- Zen Garden: raked sand. The lines run straight across and part around the stones, the way water runs past a
  //    post, while the garden drifts by (q13). Every stone belongs to a band; the sand near it takes its channel and
  //    glows with its level, and each onset of the band sends a ring of light out from the stone through the lines.
  //    A slow light wanders along the lines (q12).
  const zenComp = (C) => `
${H1('zgH')}
shader_body {
  ${P}
  float hh = 0.5 * aspect.y / ${SHORT};
  float xr = p.x + q13;
  float cell0 = floor(xr / 0.62 + 0.5);
  float psi = p.y;
  vec3 wsum = vec3(0.02), ring = vec3(0.0), scol = vec3(0.0);
  float stone = 0.0;
  for (int k = -2; k <= 2; k++) {
    float cl = cell0 + float(k);
    float band = mod(cl, 3.0);
    ${BAND_LVL}
    vec3 b3 = ${BAND3};
    vec2 c = vec2(cl * 0.62 + (zgH(cl * 1.31 + 2.0) - 0.5) * 0.22 - q13, (zgH(cl * 2.77 + 5.0) - 0.5) * 1.2 * hh);
    float a = (0.05 + 0.05 * zgH(cl * 4.1 + 1.0)) * (1.0 + 0.12 * env + 0.1 * lvl);
    vec2 d = p - c;
    float win = smoothstep(1.5, 1.05, abs(d.x));                             // a stone far to the side counts for nothing
    float r2 = max(dot(d, d), a * a * 0.25);
    float r = sqrt(r2);
    psi -= win * a * a * d.y / r2;
    wsum += b3 * win * a / (r2 + 0.01);
    ring += b3 * win * env * exp(-pow((r - a - 0.5 * (1.0 - env)) / 0.035, 2.0));
    float inst = 1.0 - smoothstep(a - px, a + px, r);
    stone = max(stone, inst);
    scol += b3 * inst * (0.04 + 0.1 * lvl + (0.25 + 0.7 * lvl + env) * smoothstep(a * 0.72, a, r));
  }
  float v = psi * 34.0;
  float dl = abs(fract(v) - 0.5) / (fwidth(v) + 1e-4);
  float ln = 1.0 - smoothstep(0.7, 1.9, dl);
  float soft = pow(0.5 + 0.5 * cos(${TAU} * (v - 0.5)), 2.0);
  vec3 wn = wsum / (wsum.x + wsum.y + wsum.z);
  float wander = 0.5 + 0.5 * sin(xr * 6.0 + floor(v) * 0.7 - q12);
  vec3 ch = (ln * 0.9 + soft * 0.12) * (wn * (0.1 + 0.55 * vec3(q29, q27, q28)) * (0.6 + 0.4 * wander) + ring * 1.3) * (1.0 - stone) + scol;
  ${tail(C, '0.5 + p.y', '0.4')}
}`;

  // -- Wave Scales: the old pattern of overlapping waves (seigaiha), rolling slowly upward (q13). The rows take the
  //    bands in turn. Every scale fills from its centre outward with its band's level, and a swell runs along each
  //    row, pushed on by the band's onsets (q11, q14, q17), on which the edges light.
  const scalesComp = (C) => `shader_body {
  ${P}
  float R = 0.16, hgt = 0.08;
  vec2 g = vec2(p.x, p.y + q13);
  float jb = floor(g.y / hgt);
  vec3 ch = vec3(0.0);
  float found = 0.0;
  for (int k = 2; k >= -2; k--) {                                           // the lower rows lie on top
    float j = jb + float(k);
    float off = mod(j, 2.0) * R;
    float i = floor((g.x - off) / (2.0 * R) + 0.5);
    float dist = length(g - vec2(i * 2.0 * R + off, j * hgt));
    if (found < 0.5 && dist < R) {
      found = 1.0;
      float t = dist / R;
      float band = mod(j, 3.0);
      ${BAND_LVL}
      float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
      float tk = t * 5.0;
      float ln = 1.0 - smoothstep(0.8, 2.0, abs(tk - floor(tk + 0.5)) * R / 5.0 / px);
      float rim = 1.0 - smoothstep(1.5, 3.0, (1.0 - t) * R / px);
      float swell = pow(0.5 + 0.5 * sin(ph - i * 0.9 + j * 0.5), 4.0);
      float full = 0.2 + 0.75 * lvl + 0.45 * swell;
      float lit = 1.0 - smoothstep(full - 0.15, full + 0.05, t);
      float fillr = step(0.5, mod(floor(tk), 2.0));
      ch = (rim * (0.35 + 0.5 * lvl + 0.3 * env) + ln * (0.12 + 0.8 * lit * (0.4 + lvl)) + fillr * lit * (0.25 + 0.6 * lvl + 0.3 * env * swell) + 0.03) * ${BAND3};
    }
  }
  ${tail(C, 'uv.y', '0.4')}
}`;

  // -- Afterburner: the stern of a ship seen from the side, flying left; the stars slide past (q13). Its three engines
  //    are the bands (mids above, the low end in the middle, highs below). A plume is as long as its band is loud
  //    and narrows and widens along its length, with a bright diamond in every narrow place, as in a real exhaust;
  //    every onset sends a bulge of light down it. The hull has windows (mids) and running lights (q17, the hats).
  const burnerComp = (C) => `
${H1('abH')}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  float x0 = -0.54 * hw;                                                     // where the bells end
  float dy = min(0.54 * hh, 0.36);                                           // from one engine to the next
  vec3 lv = vec3(q29, q27, q28);
  vec3 ch = vec3(0.0), lit = vec3(0.0);
  float solid = 0.0;
  for (int i = 0; i < 3; i++) {
    float fi = float(i);
    float band = i == 1 ? 0.0 : (i == 0 ? 1.0 : 2.0);
    ${BAND_LVL}
    vec3 b3 = ${BAND3};
    float r0 = i == 1 ? 0.075 : 0.054;
    vec2 d = vec2(p.x - x0, p.y - (fi - 1.0) * dy);
    float x = max(d.x, 0.0);
    float len = 0.4 + 1.1 * lvl + 0.2 * env;                                // how far the plume reaches
    float k = x / (r0 * (2.4 + 1.2 * lvl));                                  // counted in diamonds
    float damp = exp(-0.25 * k);
    float w = r0 * (0.8 + 0.22 * cos(${TAU} * k) * damp) * (1.0 - 0.45 * x / len) + 0.02 * x;
    float yy = d.y + 0.12 * r0 * sin(x * 30.0 - q12 * (3.0 + fi) + fi * 2.1) * smoothstep(0.15, 0.8, x / len);
    float fade = pow(max(0.0, 1.0 - x / len), 1.2) * step(0.0, d.x);
    float t2 = yy * yy / (w * w);
    float core = exp(-t2 * t2);                                              // the sheath, with an edge
    float hot = exp(-t2 / 0.12);
    float dia = pow(0.5 - 0.5 * cos(${TAU} * k), 4.0) * damp;
    float push = env * step(0.0, d.x) * exp(-pow((x - 0.03 - 0.85 * len * (1.0 - env)) / (0.03 + 0.5 * r0), 2.0));
    ch += (fade * (core * 0.5 + hot * 0.5) * (0.35 + 1.1 * lvl + 0.5 * env) + push * core * 1.4
        + smoothstep(0.0, 0.15, d.x) * exp(-d.y * d.y / (0.012 + 0.12 * x * x)) * pow(max(0.0, 1.0 - x / (len * 1.5)), 2.0) * (0.03 + 0.2 * lvl)) * b3
        + fade * hot * (0.25 + 1.4 * dia) * (0.12 + 0.5 * lvl + 0.25 * env);   // in every channel: the middle and its diamonds burn white
    float bx = -d.x;                                                         // into the bell
    float sb = max(max(-bx, bx - 0.11), abs(d.y) - r0 * (1.25 - 0.65 * clamp(bx / 0.11, 0.0, 1.0)));
    float body = 1.0 - smoothstep(0.0, px, sb);
    solid = max(solid, body);
    lit += ((1.0 - smoothstep(0.0025, 0.0025 + px, abs(sb))) * (0.3 + 0.7 * lvl + 0.6 * env)
         + body * exp(-bx / 0.03) * (0.12 + 0.7 * lvl + 0.4 * env)) * b3;
  }
  // the hull: its edge, a seam, the glow of the engines on its stern, two rows of windows, the running lights
  float xb = x0 - 0.1, hgt = dy + 0.115;
  float sdh = max(max(p.x - xb, abs(p.y) - hgt), (p.x - xb + abs(p.y) - hgt + 0.09) * 0.7071);
  float hull = 1.0 - smoothstep(0.0, px, sdh);
  lit += (1.0 - smoothstep(0.0025, 0.0025 + px, abs(sdh))) * (0.1 + 0.35 * lv);
  float wx = p.x * 44.0;
  float win = step(0.42, abH(floor(wx) * 1.7 + step(0.0, p.y) * 31.0)) * smoothstep(0.2, 0.3, fract(wx))
      * (1.0 - smoothstep(0.006, 0.006 + px, abs(abs(p.y) - (0.5 * dy + 0.05)))) * (1.0 - smoothstep(xb - 0.07, xb - 0.05, p.x));
  float rid = floor(p.x / 0.1 + 0.5);
  vec2 rd = vec2(p.x - rid * 0.1, abs(p.y) - (hgt - 0.024));
  float rl = exp(-dot(rd, rd) / 0.00003) * (1.0 - smoothstep(xb - 0.12, xb - 0.08, p.x))
      * (0.2 + 0.5 * q28 + (0.3 + q16) * pow(0.5 + 0.5 * cos(${TAU} * (rid / 6.0 - q17)), 4.0));
  vec3 heat = exp((p.x - xb) / 0.06) * (0.03 + 0.3 * lv * vec3(exp(-p.y * p.y / 0.012), exp(-(p.y + dy) * (p.y + dy) / 0.012), exp(-(p.y - dy) * (p.y - dy) / 0.012)));
  vec3 inner = heat + (1.0 - smoothstep(0.0015, 0.0015 + px, abs(abs(p.y) - 0.5 * dy))) * (0.04 + 0.08 * lv)
      + vec3(0.0, win * (0.16 + 0.5 * q27 + 0.6 * q15 * step(0.7, abH(floor(wx) * 5.1 + 2.0))), rl);
  solid = max(solid, hull);
  ch = ch * (1.0 - solid) + lit + hull * inner;
  float star = 0.0;
  for (int i = 0; i < 2; i++) {                                              // the stars, the farther ones slower
    vec2 sg = vec2(p.x - q13 * (i == 0 ? 1.0 : 0.45), p.y) * (i == 0 ? 30.0 : 52.0);
    float sh = fract(sin(dot(floor(sg) + float(i) * 37.0, vec2(12.9898, 78.233))) * 43758.5453);
    vec2 sp = fract(sg) - 0.5 - (vec2(fract(sh * 7.3), fract(sh * 13.7)) - 0.5) * 0.7;
    star += step(0.86, sh) * smoothstep(0.1, 0.0, length(sp)) * (0.22 + 0.3 * q28 + 0.8 * q16 * fract(sh * 31.0));
  }
  star *= 1.0 - solid;
  ${STAR_TAIL(C, 'uv.y', '0.3')}
}`;

  // On a console (drawn into `con`): a dial for every band, `dx` apart at the height `cy`, that fills with the band's
  // level and whose middle lights on its onsets; and a row of lamps under the console's edge (edge(x): its height at
  // x) that runs with the hats (q17).
  const DIALS = (dx, cy, R) => `for (int i = 0; i < 3; i++) {
    float band = float(i);
    ${BAND_LVL}
    vec2 g = p - vec2((band - 1.0) * ${dx}, ${cy});
    float gr = length(g), R = ${R};
    float sweep = (atan(g.x, -g.y) / 2.356 + 1.0) * 0.5;                     // 0..1 around the dial, the gap at the bottom
    float arc = (1.0 - smoothstep(0.22 * R, 0.22 * R + px, abs(gr - 0.66 * R))) * step(0.0, sweep) * step(sweep, 1.0);
    float full = 1.0 - smoothstep(lvl * 0.95 + 0.02, lvl * 0.95 + 0.07, sweep);
    con += ((1.0 - smoothstep(0.002, 0.002 + px, abs(gr - R))) * (0.2 + 0.4 * lvl + 0.4 * env) + arc * (0.1 + 1.1 * full * (0.5 + 0.5 * lvl))
         + exp(-gr * gr / (R * R * 0.05)) * (0.12 + 1.2 * env)) * ${BAND3};
  }`;
  const LAMPS = (edge, where) => `float lid = floor(p.x / 0.05 + 0.5);
  vec2 ld = vec2(p.x - lid * 0.05, p.y - (${edge('(lid * 0.05)')}) - 0.022);
  con.b += ${where || '1.0'} * exp(-dot(ld, ld) / 0.00003) * (0.2 + 0.5 * q28 + (0.3 + q16) * pow(0.5 + 0.5 * cos(${TAU} * (lid / 7.0 - q17)), 4.0));`;

  // -- Flight Deck: the view from the pilot's seat. Stars come out of the point the ship flies toward (q13: how far
  //    it has flown); each belongs to a band, is as bright as that band is loud and stretches on its onsets. The
  //    kick rocks the ship (q30), which the line of the horizon and the marker on the arc above it show.
  //    On the console each band has a dial that fills with its level, and a row of lamps runs with the hats (q17).
  const deckComp = (C) => `
${H1('fdH')}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  vec3 lv = vec3(q29, q27, q28);
  vec2 nose = vec2(0.0, -0.22 * hh);
  float roll = q30 + 0.05 * sin(q12 * 0.4);
  vec2 v = p - nose - vec2(0.06 * sin(q12 * 0.31), 0.035 * sin(q12 * 0.23));
  v = vec2(cos(roll) * v.x - sin(roll) * v.y, sin(roll) * v.x + cos(roll) * v.y);
  float r = length(v), an = atan(v.y, v.x) / ${TAU};
  vec3 ch = vec3(exp(-r * r / 0.06) * (0.06 + 0.3 * q29), exp(-v.y * v.y / 0.015) * exp(-r * 1.2) * (0.04 + 0.16 * q27), 0.0);
  for (int i = 0; i < 2; i++) {
    float fl = float(i);
    float n = i == 0 ? 64.0 : 96.0;
    float fa = an * n;
    float id = floor(fa);
    float h = fdH(id * 1.37 + fl * 71.3), h2 = fdH(id * 3.11 + fl * 13.7 + 5.0);
    float band = floor(h2 * 3.0);
    ${BAND_LVL}
    float t = fract(h + q13 * (0.35 + 0.65 * fract(h2 * 7.0)));              // 0 far ahead .. 1 past the window
    float rs = 1.25 * t * t + 0.01;
    float sl = (0.05 + 0.16 * lvl + 0.35 * env) * t * (0.3 + t);             // the streak behind the star
    float lat = (fract(fa) - 0.5 - 0.6 * (fract(h * 9.0) - 0.5)) * ${TAU} / n * r;
    float off = max(max(rs - sl - r, r - rs), 0.0);
    float wd = 0.0008 + 0.0022 * t + 0.4 * px;
    float head = clamp((r - rs + sl) / max(sl, 1e-4), 0.0, 1.0);
    ch += exp(-(lat * lat + off * off) / (wd * wd)) * (0.3 + 0.7 * head) * smoothstep(0.0, 0.25, t) * (0.35 + lvl + 0.8 * env) * ${BAND3};
  }
  // the head-up display: a ring on the nose, the horizon, the arc of the bank with its marker
  vec2 u = p - nose;
  float ur = length(u);
  float hud = max(1.0 - smoothstep(0.002, 0.002 + px, abs(ur - 0.075)), 1.0 - smoothstep(0.0015, 0.0015 + px, abs(ur - 0.012)));
  float hz = -2.5 * roll;
  float ha = u.x * cos(hz) + u.y * sin(hz), hc = u.y * cos(hz) - u.x * sin(hz);
  hud = max(hud, (1.0 - smoothstep(0.0015, 0.0015 + px, abs(hc))) * smoothstep(0.47 * hw, 0.25 * hw, abs(ha)) * 0.7);
  hud = max(hud, (1.0 - smoothstep(0.0015, 0.0015 + px, abs(ur - 0.19))) * smoothstep(1.0, 0.7, abs(atan(u.x, -u.y))) * 0.8);
  vec2 mk = u - 0.19 * vec2(sin(-4.0 * roll), -cos(-4.0 * roll));
  ch.g += (hud + exp(-dot(mk, mk) / 0.00006)) * (0.22 + 0.6 * q27 + 0.35 * q15);
  // the canopy: the console below, the frame above, a strut on either side
  float xn = p.x / hw;
  float sdc = hh * (0.56 - 0.12 * xn * xn) - p.y;
  float sdt = p.y + hh * (0.94 - 0.1 * xn * xn);
  vec2 sa = vec2(0.36 * hw, 0.6 * hh), sb = vec2(0.66 * hw, -1.05 * hh);
  vec2 pa = vec2(abs(p.x), p.y) - sa, ba = sb - sa;
  float sdf = min(min(sdc, sdt), length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)) - 0.026);
  float canopy = 1.0 - smoothstep(0.0, px, sdf);
  vec3 con = (1.0 - smoothstep(0.002, 0.002 + px, abs(sdf))) * (0.07 + 0.3 * lv);
  ${DIALS('0.44 * hw', '0.8 * hh', '0.074')}
  ${LAMPS((x) => `hh * (0.56 - 0.12 * pow(${x} / hw, 2.0))`)}
  ch = ch * (1.0 - canopy) + con;
  ${tail(C, 'uv.x', '0.25 + 0.3 * uv.y')}
}`;

  // -- Convoy: ships cross from left to right in four lanes, the far ones small and fast. The scouts in the two far
  //    lanes belong to the highs, the cruisers to the mids, the freighters in front to the low end: a lane moves on
  //    with its band (q17, q14, q11), faster when it is loud, with a push on every onset. The drive of a ship burns
  //    as long as its band is loud, its outline and its windows glow with the level.
  const convoyComp = (C) => `
${H1('cvH')}
float cvBox(vec2 q, vec2 c, vec2 h) { vec2 d = abs(q - c) - h; return max(d.x, d.y); }
// the hull of a ship (0 a freighter, 1 a cruiser, 2 a scout) from the side, the stern at -1, the bow at 1: < 0 inside
float cvHull(vec2 q, float kind) {
  if (kind < 0.5) {                                                          // a spine, three holds, the head, the engines
    float xr = q.x + 0.1 - 0.42 * clamp(floor((q.x + 0.1) / 0.42 + 0.5), -1.0, 1.0);
    float head = max(cvBox(q, vec2(0.8, -0.06), vec2(0.19, 0.16)), (q.x - 0.99 + abs(q.y + 0.06) - 0.04) * 0.7071);
    return min(min(cvBox(q, vec2(0.0, -0.04), vec2(0.97, 0.06)), cvBox(vec2(xr, q.y), vec2(0.0, 0.13), vec2(0.17, 0.19))),
               min(head, cvBox(q, vec2(-0.9, -0.04), vec2(0.1, 0.17))));
  }
  if (kind < 1.5) {                                                          // a wedge, the bridge with its mast, a keel, the engines
    float wedge = max(cvBox(q, vec2(0.0), vec2(1.0, 0.15)), (abs(q.y) * 3.2 + q.x - 1.0) * 0.298);
    float bridge = min(cvBox(q, vec2(-0.35, -0.23), vec2(0.15, 0.1)), cvBox(q, vec2(-0.4, -0.4), vec2(0.014, 0.1)));
    return min(min(wedge, bridge), min(cvBox(q, vec2(-0.15, 0.19), vec2(0.3, 0.05)), cvBox(q, vec2(-0.93, 0.0), vec2(0.08, 0.21))));
  }
  float dart = max((abs(q.y) * 9.0 + q.x - 1.0) * 0.11, -1.0 - q.x);         // a dart with swept wings
  return min(dart, max(max((q.x + 1.3 * abs(q.y) + 0.1) * 0.61, -0.85 - q.x), abs(q.y) - 0.5));
}
shader_body {
  ${P}
  float hh = 0.5 * aspect.y / ${SHORT};
  float n1 = 0.5 + 0.5 * sin(p.x * 2.1 + q12 * 0.2 + 1.7 * sin(p.y * 2.7 - q12 * 0.13));
  float n2 = 0.5 + 0.5 * sin(p.y * 3.1 - p.x * 1.3 + 2.0 * sin(p.x * 1.9 + q12 * 0.11));
  vec3 ch = vec3(n1 * n1 * (0.05 + 0.2 * q29), n2 * n2 * n1 * (0.03 + 0.14 * q27), 0.0);
  float cover = 0.0;
  for (int i = 0; i < 4; i++) {                                              // from the farthest lane to the nearest
    float fi = float(i);
    float band = i < 2 ? 2.0 : (i == 2 ? 1.0 : 0.0);
    ${BAND_LVL}
    vec3 b3 = ${BAND3};
    float s = i == 0 ? 0.05 : (i == 1 ? 0.04 : (i == 2 ? 0.125 : 0.25));     // half the length of a ship
    float spd = i == 1 ? 0.5 : 1.0;
    float trav = (band < 0.5 ? q11 : (band < 1.5 ? q14 : q17)) * spd;
    float cw = 6.4 * s;                                                      // a ship and the room around it
    float xx = p.x - trav + fi * 0.37;
    float j = floor(xx / cw);
    float h = cvH(mod(j, floor(64.0 * spd / cw + 0.5)) * 1.37 + fi * 9.1);
    if (fract(h * 13.0) < 0.22) continue;                                    // some places in a lane are empty
    float y0 = (i == 0 ? -0.7 : (i == 1 ? -0.38 : (i == 2 ? 0.0 : 0.55))) * hh + (fract(h * 7.0) - 0.5) * (i == 3 ? 0.08 : 0.2) * hh;
    vec2 q = vec2(xx - (j + 0.5) * cw - (h - 0.5) * 0.5 * s, p.y - y0) / s;
    if (abs(q.y) > 0.9) continue;
    float e1 = px / s;
    float d = cvHull(q, band);
    float body = 1.0 - smoothstep(0.0, e1, d);
    float wl = max(0.012, 0.7 * e1);
    float rim = 1.0 - smoothstep(wl, wl + e1, abs(d));
    float ex = -1.0 - q.x, ey = q.y + (band < 0.5 ? 0.04 : 0.0);             // behind the stern
    float eh = band < 0.5 ? 0.15 : (band < 1.5 ? 0.18 : 0.12);
    float drive = step(0.0, ex) * exp(-ey * ey / (eh * eh * 0.5)) * pow(max(0.0, 1.0 - ex / (0.4 + 1.2 * lvl + 0.6 * env)), 1.5) * (0.35 + 1.2 * lvl + env)
                + exp(-(ex * ex + ey * ey) / (eh * eh * 1.5)) * (0.25 + 0.8 * lvl + 0.8 * env);
    float wx = q.x * (band < 0.5 ? 15.0 : 9.0);
    float win = band > 1.5 ? 0.0 : step(0.35, cvH(floor(wx) * 3.3 + j * 7.7)) * step(0.3, fract(wx)) * (1.0 - step(0.028, abs(q.y + 0.035))) * step(abs(q.x), 0.8);
    vec2 nv = q - (band < 0.5 ? vec2(0.8, -0.27) : vec2(-0.4, -0.53));       // the lamp on the mast
    float lamp = band > 1.5 ? 0.0 : exp(-dot(nv, nv) / 0.002) * (0.2 + 0.5 * q28 + 0.5 * (0.5 + 0.5 * sin(q12 * 4.0 + j * 2.0)));
    ch = ch * (1.0 - body) + (rim * (0.3 + 0.8 * lvl + 0.5 * env) + body * win * (0.2 + 0.6 * lvl + 0.7 * env * step(0.6, cvH(floor(wx) * 1.9 + 3.0)))
       + (1.0 - body) * drive) * b3 + vec3(0.0, 0.0, lamp);
    cover = max(cover, body);
  }
  ${STARS('1.0', 'star')}
  star *= 1.0 - cover;
  ${STAR_TAIL(C, 'uv.x', '0.3')}
}`;

  // -- Airlock: the two halves of a door in a ship's wall, with teeth that close into each other (owner,
  //    2027-01-01: more going on outside and inside; closed while the music is quiet, open once it has grown loud).
  //    The door follows the loudness of the track (window.__visLoud, see audioFeatures in strands.js; q1), not the
  //    band levels, which are measured against the last seconds and so hardly fall in a quiet stretch: loud for about
  //    a second opens it, quiet for a second and a half shuts it (q30: how far it is open). The row of lamps above it
  //    shows the loudness climbing. While it moves, steam blows from the frame (q2).
  //    Outside: a sun that circles (q12) and changes the light on the planet and the moon, towns on the night side, a
  //    station with a turning ring, ships that cross (q13) and now and then a freighter close by with lit windows.
  //    Inside: someone waiting at the door who nods with the kick, suits in their niches, screens with the bands. The
  //    wheel on each half turns on by a notch with every snare (q14), a beacon on either side of the frame sweeps with
  //    the hats (q17), and lights run toward the door along the floor with the mids (q11).
  const airlockComp = (C) => `
${H2('alH')}
float alN(vec2 x) { vec2 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(alH(i), alH(i + vec2(1.0, 0.0)), f.x), mix(alH(i + vec2(0.0, 1.0)), alH(i + vec2(1.0, 1.0)), f.x), f.y); }
float alBox(vec2 v, vec2 b, float r) { vec2 q = abs(v) - b + r; return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r; }
float alCap(vec2 v, vec2 a, vec2 b, float r) { vec2 pa = v - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)) - r; }
// a space suit 1 high, its middle at 0: < 0 inside; nod moves the helmet
float alSuit(vec2 v, float nod) {
  vec2 m = vec2(abs(v.x), v.y);
  float s = length(v - vec2(0.0, -0.37 + nod)) - 0.125;
  s = min(s, alBox(v - vec2(0.0, -0.1), vec2(0.135, 0.18), 0.06));
  s = min(s, alBox(v - vec2(0.0, -0.13), vec2(0.18, 0.13), 0.03));
  s = min(s, alCap(m, vec2(0.16, -0.2), vec2(0.215, 0.1), 0.05));
  return min(s, alCap(m, vec2(0.07, 0.06), vec2(0.085, 0.45), 0.058));
}
// a small ship flying to the right: x hull, y engine and its trail
vec2 alShip(vec2 v, float s, float soft) {
  v /= s;
  float b = min(alBox(v, vec2(1.0, 0.16), 0.15), alBox(v + vec2(0.45, 0.0), vec2(0.3, 0.42), 0.05));
  float tr = exp(-v.y * v.y * 40.0 / (1.0 + max(-v.x - 1.0, 0.0) * 0.3)) * exp(-max(-v.x - 1.0, 0.0) * 0.28) * step(v.x, -1.0);
  return vec2(1.0 - smoothstep(0.0, soft / s, b), tr);
}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  float dw = min(0.6 * hw, 0.5), dh = min(0.62 * hh, 0.42);                  // half the door
  vec2 d = p - vec2(0.0, -0.12 * hh);
  float fb = max(abs(d.x) - dw, abs(d.y) - dh);                              // the opening in the wall: < 0 inside
  float o = q30 * dw * 0.94;
  float zig = 0.03 * clamp((abs(fract(d.y / (0.5 * dh) + 0.25) - 0.5) - 0.25) * 7.0, -1.0, 1.0);
  float dl = d.x + o - zig, dr = o + zig - d.x;                              // < 0 inside the left / the right half
  float dm = min(dl, dr);
  vec3 ch = vec3(0.0);
  float clear = 1.0;                                                         // 0 where something hides the stars
  vec2 sun = vec2(1.25 * dw * sin(q12), -0.25 * dh + 0.75 * dh * cos(q12 * 0.7 + 1.0));
  float day = clamp(0.5 - sun.y / dh * 0.6, 0.0, 1.0);

  if (q30 > 0.005 && dm > -0.01 && fb < 0.01) {
    // the sun and its light in the air
    float sl = length(d - sun);
    vec3 sunc = vec3(1.0, 0.75, 0.7) * (exp(-sl * sl / 0.0012) * 2.2 + exp(-sl / 0.07) * (0.35 + 0.5 * q10) + exp(-sl / 0.25) * 0.1);
    sunc += vec3(0.5, 0.3, 0.6) * exp(-abs(d.y - sun.y) / 0.003) * exp(-abs(d.x - sun.x) / 0.16) * (0.3 + 0.6 * q10);
    ch += sunc;
    // the moon, lit from the side the sun is on
    vec2 mc = vec2(-0.62 * dw + 0.3 * dw * sin(q12 * 0.6 + 2.0), -0.52 * dh + 0.1 * dh * cos(q12 * 0.6));
    vec2 mv = (d - mc) / (0.17 * dh + 0.02);
    float m2 = dot(mv, mv);
    float mon = 1.0 - smoothstep(0.96, 1.04, m2);
    vec3 mn = vec3(mv, sqrt(max(1.0 - m2, 0.0)));
    float ml = clamp(dot(mn, normalize(vec3(sun - mc, 0.16))), 0.0, 1.0);
    ch = mix(ch, vec3(0.55, 0.28, 0.42) * ml * (0.55 + 0.6 * alN(mv * 4.0 + 9.0)) + 0.02, mon);
    clear *= 1.0 - mon;
    // the station: a ring seen from the side, turning round its hub, its windows lit by the mids
    vec2 tv = d - vec2(0.5 * dw + 0.12 * dw * sin(q12 * 0.45), -0.3 * dh + 0.06 * dh * sin(q12 * 0.8));
    float ca = cos(0.35), sa = sin(0.35);
    tv = vec2(tv.x * ca + tv.y * sa, tv.y * ca - tv.x * sa) / (0.3 * dh);
    vec2 el = vec2(tv.x, tv.y / 0.34);
    float er0 = length(el), ew = fwidth(er0) + 1e-4;
    float ta = atan(el.y, el.x) + q12 * 4.0;
    float ringb = 1.0 - smoothstep(0.1, 0.1 + ew, abs(er0 - 0.9));
    float spk = (1.0 - smoothstep(0.05, 0.05 + ew, er0 * abs(sin(mod(ta, 1.5708) - 0.7854)))) * step(er0, 0.9);
    float hub = 1.0 - smoothstep(0.0, 0.04, alBox(tv, vec2(0.1, 0.62), 0.05));
    float stn = max(max(ringb, spk * 0.8), hub);
    float win = ringb * step(0.45, fract(ta * 7.0)) * (1.0 - smoothstep(0.03, 0.06, abs(er0 - 0.9)));
    ch = mix(ch, vec3(0.14, 0.07, 0.1) * (0.5 + day) + vec3(0.0, 1.0, 0.25) * win * (0.3 + 0.9 * q27 + 0.6 * q15)
                 + vec3(0.0, 0.0, 1.2) * (1.0 - smoothstep(0.0, 0.09, abs(length(tv) - 0.0) - 0.02)) * (0.3 + q16), stn);
    clear *= 1.0 - stn;
    // the planet: its light side toward the sun, clouds drifting, towns on the night side
    vec2 pc = vec2(0.25 * dw, 0.34 * dh + 1.2 + 0.03 * sin(q12 * 0.5));
    vec2 pv = (d - pc) / 1.1;
    float pr = length(pv);
    float pin = 1.0 - smoothstep(1.0, 1.0 + px / 1.1, pr);
    vec3 n = vec3(pv, sqrt(max(1.0 - pr * pr, 0.0)));
    float lit = smoothstep(-0.12, 0.5, dot(n, normalize(vec3(sun - vec2(0.0, 0.25), 0.25 * cos(q12)))));
    vec2 sp1 = vec2(atan(n.x, n.z + 0.35) * 3.0 + q12 * 0.25, n.y * 9.0);
    float land = alN(sp1 * 1.8) * 0.6 + alN(sp1 * 4.3 + 5.0) * 0.4;
    float cl = smoothstep(0.5, 0.75, alN(sp1 * vec2(2.2, 5.0) + vec2(q12 * 0.3, 3.0)) * 0.6 + alN(sp1 * vec2(6.0, 11.0)) * 0.4);
    vec2 tg = sp1 * 26.0;
    float town = step(0.8, alH(floor(tg))) * smoothstep(0.35, 0.1, length(fract(tg) - 0.5)) * smoothstep(0.52, 0.6, land) * (1.0 - lit);
    vec3 pcol = mix(vec3(0.5, 0.02, 0.1), vec3(0.3, 0.3, 0.12), smoothstep(0.48, 0.56, land)) * (0.05 + 0.6 * lit) + vec3(0.5, 0.3, 0.45) * cl * (0.03 + 0.7 * lit);
    pcol += vec3(0.7, 0.5, 0.2) * town * (0.5 + q28 + q16);
    ch = mix(ch, pcol, pin);
    float air = exp(-abs(pr - 1.0) * 1.1 / 0.012);
    float toSun = exp(-dot(d.x - sun.x, d.x - sun.x) / 0.12);
    ch += vec3(0.25, 0.1, 0.9) * (air * (0.2 + 0.6 * lit + 0.4 * q28) + exp(-max(pr - 1.0, 0.0) * 1.1 / 0.05) * (1.0 - pin) * 0.16) + vec3(1.0, 0.7, 0.2) * air * toSun * day * 0.5;
    clear *= 1.0 - pin;
    // ships: three cross far off, each in its own time
    for (int i = 0; i < 3; i++) {
      float k = float(i), way = i == 1 ? -1.0 : 1.0;
      float run = q13 * (0.8 + 0.27 * k) + 0.37 * k, leg = floor(run), x = fract(run) * 2.0 - 1.0;
      vec2 c = vec2(way * x * (dw + 0.3), dh * (-0.62 + 0.85 * alH(vec2(leg, k + 3.0))) - 0.05 * x * x);
      float size = 0.012 + 0.012 * alH(vec2(leg, k + 8.0));
      vec2 sv = d - c; sv.x *= way;
      vec2 sb = alShip(sv, size, px * 1.5);
      ch = mix(ch, vec3(0.3, 0.16, 0.24) * (0.5 + day), sb.x);
      ch += (i == 0 ? vec3(1.0, 0.2, 0.1) : (i == 1 ? vec3(0.1, 1.0, 0.2) : vec3(0.1, 0.1, 1.0))) * sb.y * (0.5 + 0.5 * (i == 0 ? q29 + q10 : (i == 1 ? q27 + q15 : q28 + q16)));
      clear *= 1.0 - sb.x;
    }
    // the freighter: close, long and dark, rows of windows
    float fr = fract(q13 * 0.31 + 0.55) * 2.0 - 1.0;
    vec2 fv = (d - vec2(-fr * (dw + 1.5) * 1.3, 0.12 * dh)) / 0.9;
    float hull = min(alBox(fv, vec2(0.62, 0.05), 0.03), min(alBox(fv - vec2(0.44, -0.05), vec2(0.1, 0.06), 0.015), alBox(fv - vec2(-0.05, 0.05), vec2(0.34, 0.025), 0.01)));
    float fin = 1.0 - smoothstep(0.0, px, hull);
    vec2 wg = fv * vec2(70.0, 55.0);
    float wn = step(0.35, alH(floor(wg) + 3.0)) * step(0.25, fract(wg.x)) * step(0.35, fract(wg.y)) * step(hull, -0.012) * step(abs(fract(fv.y * 18.0) - 0.5), 0.3);
    vec3 fcol = vec3(0.05, 0.02, 0.04) * (1.0 + 2.0 * day) + vec3(0.5, 0.35, 0.3) * exp(min(hull, 0.0) / 0.004) * (0.2 + 0.5 * day);
    fcol += vec3(0.25, 0.9, 0.3) * wn * (0.2 + 0.5 * q27 + 0.8 * q15 * step(0.5, alH(floor(wg) + 21.0)));
    ch = mix(ch, fcol, fin);
    vec2 fe = fv - vec2(0.618, 0.0);
    ch += vec3(1.1, 0.4, 0.3) * exp(-fe.y * fe.y / 0.0006) * exp(-max(fe.x, 0.0) / 0.12) * step(0.0, fe.x) * (0.4 + 0.5 * q29 + 0.6 * q10);
    clear *= 1.0 - fin;
  }
  ${STARS('clear', 'star')}

  // the door: the light on its teeth, two ribs, the wheels; shut, the seam glows with the kick
  float door = 1.0 - smoothstep(0.0, px, dm);
  vec3 dcol = vec3(0.07, 0.035, 0.05) * (0.7 + 0.5 * alN(vec2(d.x * 3.0, d.y * 60.0)));
  dcol += vec3((1.0 - smoothstep(0.003, 0.003 + px, abs(dm) * 0.8)) * (0.35 + 0.9 * q29 + 0.6 * q10) + exp(min(dm, 0.0) / 0.04) * (0.05 + 0.3 * q29 + 0.25 * q10), 0.0, 0.0);
  dcol += (1.0 - smoothstep(0.0015, 0.0015 + px, abs(abs(d.y) - 0.72 * dh))) * (0.05 + 0.1 * vec3(q29, q27, q28));
  float side = dl < dr ? -1.0 : 1.0;
  vec2 e = d - vec2(side * (0.5 * dw + o), 0.0);
  float er = length(e), rw = 0.34 * min(dw, dh);
  float spoke = er * abs(sin(mod(atan(e.y, e.x) + side * (q14 * 0.5236 + q30 * 4.0), 1.0472) - 0.5236));
  float wheel = max(max(1.0 - smoothstep(0.003, 0.003 + px, abs(er - rw)), 1.0 - smoothstep(0.003, 0.003 + px, abs(er - 0.28 * rw))),
                    (1.0 - smoothstep(0.0025, 0.0025 + px, spoke)) * step(0.28 * rw, er) * step(er, rw));
  dcol.g += wheel * (0.2 + 0.7 * q27 + 0.5 * q15);
  ch = mix(ch, dcol, door);

  // the wall around it: plates, the light of the open door on it, the beacons; below, the floor with its two rails
  float fy = dh + 0.04, out1 = q30 * (0.5 + 0.5 * day);
  float room = hw - dw - 0.05;                                               // the wall beside the door
  vec2 pl2 = abs(fract(vec2(d.x * 4.0, d.y * 5.0 + 0.5)) - 0.5);
  float plate = 1.0 - smoothstep(0.012, 0.012 + 5.0 * px, 0.5 - max(pl2.x, pl2.y));
  vec3 wall = vec3(0.045, 0.02, 0.035) * (1.0 - 0.7 * plate) + vec3(exp(-max(fb, 0.0) / 0.15) * (0.03 + 0.1 * q29) * out1, 0.0, 0.0);
  float sx = sign(d.x);
  if (d.y > fy) {
    float t = clamp((d.y - fy) / (1.12 * hh - fy), 0.0, 1.0);
    float spill = o + 0.03 + t * (0.3 + 0.8 * o);
    float rail = 1.0 - smoothstep(0.002, 0.002 + px, abs(abs(d.x) - (dw + 0.04 + 0.4 * t)) * 0.9);
    wall = vec3(0.03, 0.012, 0.025) + vec3(exp(-d.x * d.x / (spill * spill)) * (1.0 - 0.6 * t) * (0.06 + 0.5 * q29 + 0.3 * q10) * (0.12 + 0.88 * out1),
                rail * (0.12 + 0.5 * q27 * (0.4 + 0.6 * pow(0.5 + 0.5 * cos(${TAU} * (t * 1.5 + q11)), 3.0))), exp(-d.x * d.x / (spill * spill)) * 0.14 * out1);
  } else {
    for (int i = 0; i < 2; i++) {
      float sd = i == 0 ? -1.0 : 1.0;
      vec2 b = d - vec2(sd * (dw + 0.1), 0.02 - dh);
      float bl = length(b);
      wall.b += exp(-bl * bl / 0.0002) * (0.5 + q28 + q16)
              + pow(0.5 + 0.5 * cos(atan(b.y, b.x) - sd * q17), 6.0) * exp(-bl / 0.2) * (0.1 + 0.5 * q28 + 0.5 * q16);
    }
    // beside the door: a niche with a suit in it, and a screen above
    float nh = min(0.44, 2.0 * room), nx = dw + 0.05 + 0.5 * room;
    vec2 nv = vec2(d.x - sx * nx, d.y - (fy - 0.5 * nh - 0.01));
    float nic = alBox(nv, vec2(min(0.5 * room - 0.015, 0.27 * nh + 0.02), 0.5 * nh), 0.03);
    float nin = 1.0 - smoothstep(0.0, px, nic);
    vec3 nc = vec3(0.16, 0.05, 0.3) * exp(-(nv.y + 0.5 * nh) / 0.14) * (0.35 + 0.5 * q28 + 0.3 * q16);
    vec2 uv1 = nv / nh / 0.94;
    float su = alSuit(uv1, 0.0);
    float sin1 = 1.0 - smoothstep(0.0, px / nh, su);
    nc = mix(nc, vec3(0.12, 0.07, 0.11) * (1.2 - uv1.y) + vec3(0.25, 0.1, 0.4) * exp(min(su, 0.0) / 0.03) * 0.5, sin1);
    float vis1 = 1.0 - smoothstep(0.0, 2.0 * px / nh, alBox(uv1 - vec2(-0.012 * sx, -0.37), vec2(0.085, 0.06), 0.05));
    nc = mix(nc, vec3(0.3 * q29 + 0.5 * out1 * (0.4 + uv1.x * -sx * 4.0), 0.0, 0.35 + 0.5 * q28) * (0.4 + 0.6 * smoothstep(-0.44, -0.3, uv1.y)), vis1);
    wall = mix(wall, nc, nin);
    wall += vec3(0.08, 0.05, 0.25) * (1.0 - smoothstep(0.002, 0.002 + px, abs(nic))) * (0.6 + q28);
    // the screen: the three bands as bars on the left, a running line on the right
    vec2 zv = vec2(d.x - sx * nx, d.y - (fy - nh - 0.085));
    vec2 zs = vec2(min(0.5 * room - 0.015, 0.13), 0.05);
    float scr = alBox(zv, zs, 0.01);
    if (scr < 0.01 && fy - nh - 0.14 > -hh) {
      vec2 zu = zv / zs;                                                     // -1..1
      vec3 zc = vec3(0.02, 0.01, 0.05);
      if (sx < 0.0) {
        float bi = floor((zu.x + 1.0) * 6.0), band = floor(bi / 4.0);
        ${BAND_LVL}
        float top = (0.35 + 0.65 * alN(vec2(bi * 3.7, q11 * 40.0))) * min(1.0, 0.1 + 0.75 * lvl + 0.35 * env);
        zc += ${BAND3} * step(0.5 - 0.5 * zu.y, top) * step(0.18, fract((zu.x + 1.0) * 6.0)) * step(0.2, fract(zu.y * 5.0)) * 0.8;
      } else {
        float y = 0.7 * (alN(vec2(zu.x * 5.0 - q11 * 30.0, 1.0)) - 0.5) * (0.4 + 1.8 * q27) + 0.25 * q15 * sin(zu.x * 30.0);
        zc.g += exp(-abs(zu.y - y) / 0.07) * (0.5 + 0.6 * q27);
        zc.b += 0.12 * step(0.94, fract(zu.x * 3.0)) + 0.12 * step(0.9, fract(zu.y * 2.0));
      }
      wall = mix(wall, zc, 1.0 - smoothstep(0.0, px, scr));
      wall.b += 0.35 * (1.0 - smoothstep(0.0015, 0.0015 + px, abs(scr)));
    }
  }
  wall.g += max(1.0 - smoothstep(0.003, 0.003 + px, abs(fb)), 1.0 - smoothstep(0.002, 0.002 + px, abs(fb - 0.04))) * (0.18 + 0.5 * q27 + 0.3 * q15);
  // the row of lamps in the lintel: how loud it is, from the middle out
  float lu = d.x / (0.62 * dw) * 9.0, li = floor(abs(lu) + 0.0);
  float lamp = (1.0 - smoothstep(0.0, px * 1.5, alBox(vec2((fract(abs(lu)) - 0.5) * 0.62 * dw / 9.0, d.y + dh + 0.02), vec2(0.0195 * dw, 0.0055), 0.003))) * step(abs(lu), 9.0);
  wall += lamp * (mix(vec3(0.1, 1.0, 0.1), vec3(0.1, 0.1, 1.2), q30) * step(li + 0.5, q1 * 9.0) * (0.7 + 0.6 * q10) + 0.05);
  float inside = 1.0 - smoothstep(0.0, px, fb);
  ch = mix(wall, ch, inside);
  star *= inside * (1.0 - door);

  // steam from the frame while the door moves
  float from = dw - abs(d.x), sy = abs(abs(d.y) - 0.55 * dh);
  float puff = q2 * step(-0.02, from) * exp(-max(from, 0.0) / 0.16) * exp(-dot(sy / (0.02 + 0.45 * max(from, 0.0)), sy / (0.02 + 0.45 * max(from, 0.0)))) * (0.35 + 0.9 * alN(vec2(from * 16.0 - time * 7.0, d.y * 26.0)));
  float low1 = q2 * exp(-abs(d.y - fy) / 0.045) * exp(-d.x * d.x / (dw * dw)) * alN(vec2(abs(d.x) * 9.0 - time * 1.6, d.y * 22.0 + time));
  ch += vec3(0.5, 0.25, 0.5) * (puff + 0.9 * low1);
  star *= 1.0 - clamp(puff, 0.0, 1.0);

  // the one who waits: a dark figure in front, its edge lit by what comes in
  float ah = min(0.4, 0.95 * dh + 0.1);
  vec2 av = (d - vec2(-0.3 * dw, fy + 0.085 - 0.5 * ah)) / ah;
  av.x += 0.012 * sin(q12 * 3.0) * (0.5 - av.y);
  float as1 = alSuit(av, 0.018 * q10);
  float ain = 1.0 - smoothstep(0.0, px / ah, as1);
  vec3 ac = vec3(0.03, 0.015, 0.03) + vec3(0.6, 0.15, 0.55) * exp(min(as1, 0.0) / 0.014) * (0.12 + 0.8 * out1 + 0.25 * q10);
  ac += vec3(0.0, 0.9, 0.3) * (1.0 - smoothstep(0.0, 2.0 * px / ah, alBox(av - vec2(0.0, -0.17), vec2(0.07, 0.012), 0.008))) * (0.3 + 0.7 * q27 + 0.5 * q15);
  float foot = exp(-dot((d.y - fy - 0.085) / 0.012, (d.y - fy - 0.085) / 0.012)) * exp(-dot((d.x + 0.3 * dw) / (0.17 * ah), (d.x + 0.3 * dw) / (0.17 * ah)));
  ch *= 1.0 - 0.7 * foot * (1.0 - ain);
  ch = mix(ch, ac, ain);
  star *= 1.0 - ain;
  ${STAR_TAIL(C, 'uv.x', '0.35')}
}`;

  // -- Wormhole Transit: through a wormhole, seen from the deck. The tube bends ahead (q12) and turns (q14); light
  //    drifts along its walls in filaments (mids, low end) and in streaks that belong to the bands, each as bright as
  //    its band is loud and longer on its onsets. q13 / q5: how far the ship has come. Every kick sends a ring of
  //    light toward the ship (q11), and the way out glows ahead with the low end. Below the one wide window the
  //    console has a light bar, a third of it for each band, and a row of lamps (q17).
  const transitComp = (C) => `
${H2('wtH')}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  vec3 lv = vec3(q29, q27, q28);
  vec2 nose = vec2(0.0, -0.2 * hh);
  vec2 v = p - nose;
  float r0 = dot(v, v);                                                      // the far parts of the tube lie off to the side
  v -= 0.13 * exp(-r0 / 0.06) * vec2(sin(q12), cos(0.7 * q12)) + 0.08 * exp(-r0 / 0.35) * vec2(cos(0.6 * q12 + 1.0), sin(0.8 * q12));
  float r = length(v);
  float z = 0.3 / max(r, 0.02);                                              // how far down the tube
  float an = atan(v.y, v.x) / ${TAU} + 0.05 * z + q14;
  float zf = z + q5, open = smoothstep(0.0, 0.35, r);
  vec3 ch = vec3(0.0);
  ch.g += pow(0.5 + 0.5 * sin(an * ${TAU * 3} + zf + 2.0 * sin(0.5 * zf + an * ${TAU * 2})), 3.0) * open * (0.06 + 0.32 * q27);
  ch.r += pow(0.5 + 0.5 * sin(an * ${TAU * 5} - zf + 2.0 * sin(zf - an * ${TAU})), 4.0) * open * (0.06 + 0.32 * q29)
        + pow(0.5 + 0.5 * cos(3.0 * log(z) + q11), 20.0) * smoothstep(0.05, 0.3, r) * (0.04 + 0.15 * q29 + 0.4 * q10)
        + exp(-r * r / 0.012) * (0.25 + 0.6 * q29);
  ch.b += exp(-r * r / 0.0015) * (0.3 + 0.5 * q28);
  for (int i = 0; i < 2; i++) {
    float fl = float(i);
    float n = i == 0 ? 40.0 : 56.0, per = i == 0 ? 1.0 : 0.5;                // streaks around the tube; cells along it
    float fa = fract(an + fl * 0.37) * n;
    float zc = (z + q13) * per + fl * 0.5;
    float h = wtH(vec2(floor(fa), mod(floor(zc), 256.0)) + fl * 71.0);
    float band = floor(fract(h * 13.7) * 3.0);
    ${BAND_LVL}
    float lat = (fract(fa) - 0.5 - 0.5 * (fract(h * 7.3) - 0.5)) * ${TAU} / n * r;
    float off = max(abs(fract(zc) - 0.5) - 0.1 - 0.12 * lvl - 0.25 * env, 0.0) / per * r / z;
    float wd = 0.0008 + 0.004 * r + 0.4 * px;
    ch += step(0.38, h) * exp(-(lat * lat + off * off) / (wd * wd)) * smoothstep(0.03, 0.2, r) * (0.3 + lvl + 0.8 * env) * ${BAND3};
  }
  // the deck: one wide window with its corners cut; below it the console
  vec2 wq = vec2(abs(p.x), abs(p.y + 0.2 * hh));
  float sdw = max(max(wq.x - 0.9 * hw, wq.y - 0.72 * hh), (wq.x / hw + wq.y / hh - 1.38) / sqrt(1.0 / (hw * hw) + 1.0 / (hh * hh)));
  float canopy = smoothstep(-px, 0.0, sdw);
  vec3 con = (1.0 - smoothstep(0.002, 0.002 + px, abs(sdw))) * (0.07 + 0.3 * lv);
  float bq = abs(p.x) / (0.7 * hw);
  float band = min(floor(bq * 3.0), 2.0);
  ${BAND_LVL}
  float sdb = max(abs(p.x) - 0.7 * hw, abs(p.y - 0.77 * hh) - 0.014);
  con += (1.0 - smoothstep(0.0, px, sdb)) * (0.1 + 0.8 * lvl + 1.2 * env * exp(-pow((fract(bq * 3.0) - 1.0 + env) / 0.15, 2.0))) * ${BAND3}
       + (1.0 - smoothstep(0.0015, 0.0015 + px, abs(sdb - 0.012))) * (0.1 + 0.2 * lv);
  ${LAMPS(() => '0.52 * hh', 'step(abs(p.x), 0.6 * hw)')}
  ch = ch * (1.0 - canopy) + con;
  ${tail(C, 'uv.x', '0.25 + 0.3 * uv.y')}
}`;

  // -- Wormhole Mouth: a wormhole from outside: a ball in space with another sky in it. The sky of the far side, with
  //    its galaxy (mids) and its many stars (highs), shows as in a glass ball and turns slowly (q14); our own stars
  //    are bent around the mouth into arcs. The low end swells it, the kick sends a faint ring outward, a glint runs
  //    around its rim with the hats (q17). A small ship, a turning wheel, circles in front of it.
  const mouthComp = (C) => `
${H2('wmH')}
// the stars of a sky at u: x = how bright, y = a number of its own for every star
vec2 wmStars(vec2 u, float sc, float rare) {
  vec2 sg = u * sc;
  float sh = wmH(floor(sg));
  vec2 sp = fract(sg) - 0.5 - (vec2(fract(sh * 7.3), fract(sh * 13.7)) - 0.5) * 0.7;
  return vec2(step(rare, sh) * smoothstep(0.12, 0.0, length(sp)), fract(sh * 31.0));
}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  vec2 c = vec2(0.03 * sin(q12 * 0.5), 0.02 * cos(q12 * 0.37));
  vec2 v = p - c;
  float r = length(v);
  float R = 0.27 + 0.06 * q29 + 0.015 * q10;
  vec3 ch = vec3(0.0);
  float star = 0.0;
  if (r > R) {                                                               // our sky, bent around the mouth
    vec2 u = c + v * (1.0 - 0.62 * R * R / (r * r)) + vec2(q13, 0.0);
    vec2 st = wmStars(u, 34.0, 0.84);
    star = st.x * (0.25 + 0.3 * q28 + 0.8 * q16 * st.y);
    float neb = 0.5 + 0.5 * sin(u.x * 2.3 + 1.6 * sin(u.y * 2.9 + 1.0));
    ch.r += neb * neb * (0.04 + 0.14 * q29) + exp(-(r - R) / 0.12) * (0.05 + 0.3 * q29)
          + q10 * q10 * exp(-pow((r - R - 0.5 * (1.0 - q10)) / 0.02, 2.0)) * 0.5;
  } else {                                                                   // the far side
    vec2 s = v / R;
    float zc = sqrt(max(1.0 - dot(s, s), 0.0));
    vec2 w = s / (0.3 + zc);
    w = vec2(cos(q14) * w.x - sin(q14) * w.y, sin(q14) * w.x + cos(q14) * w.y);
    vec2 g = w - vec2(0.25, -0.15);
    float gr = length(g);
    float arm = pow(0.5 + 0.5 * cos(2.0 * atan(g.y, g.x) - 7.0 * log(gr + 0.06) + q12), 2.0) * exp(-gr * 1.6);
    vec2 st = wmStars(w + 3.7, 22.0, 0.72);
    ch = vec3(exp(-gr * gr / 0.4) * (0.1 + 0.4 * q29), arm * (0.15 + 0.9 * q27 + 0.3 * q15) + exp(-gr * gr / 0.02) * (0.3 + 0.5 * q27),
              st.x * (0.3 + 0.9 * q28 + 1.2 * q16 * st.y)) * (0.55 + 0.45 * zc);
  }
  float rimd = abs(r - R);
  ch.b += (exp(-rimd / 0.005) * 0.9 + exp(-rimd / 0.03) * 0.25) * (0.55 + 0.45 * pow(0.5 + 0.5 * cos(atan(v.y, v.x) * 3.0 - q17), 3.0)) * (0.3 + 0.8 * q28 + 0.4 * q16);
  vec2 e = p - c - vec2(0.62 * hw * cos(0.15 * q12 + 2.6), 0.36 * hh * sin(0.15 * q12 + 2.6));
  float er = length(e), ea = atan(e.y, e.x) + 3.0 * q14;
  ch.g += max(1.0 - smoothstep(0.002, 0.002 + px, abs(er - 0.028)), (1.0 - smoothstep(0.0015, 0.0015 + px, er * min(abs(sin(ea)), abs(cos(ea))))) * step(er, 0.028))
        * (0.4 + 0.6 * q27 + 0.4 * q15);
  ch.b += exp(-er * er / 0.00004) * (0.4 + q16);
  ${STAR_TAIL(C, 'uv.x', '0.3')}
}`;

  // -- Low Orbit: from the deck of a ship that circles a planet by night. The sun stands at the planet's rim and
  //    grows with the low end; over the rim hangs an aurora (mids) and the thin line of the air (highs). The lights
  //    of the towns below belong to the bands and come toward the ship (q13). The kick banks the ship a little
  //    (q30). On the console: the dials and the lamps of the Flight Deck.
  const orbitComp = (C) => `
${H2('loH')}
shader_body {
  ${P}
  float hw = 0.5 * aspect.x / ${SHORT}, hh = 0.5 * aspect.y / ${SHORT};
  vec3 lv = vec3(q29, q27, q28);
  vec2 v = vec2(cos(q30) * p.x - sin(q30) * p.y, sin(q30) * p.x + cos(q30) * p.y);
  float rp = 2.6;
  vec2 pc = vec2(0.0, rp - 0.12 * hh);                                       // the middle of the planet, far below
  float alt = length(v - pc) - rp;                                           // how high above its rim (below it: < 0)
  float sx = 0.42 * hw;
  float ds = length(v - vec2(sx, pc.y - sqrt(rp * rp - sx * sx) - 0.02 * q29));
  float day = smoothstep(-0.03, 0.005, alt);
  vec3 ch = vec3(exp(-ds * ds / 0.0006) * 0.6 * day);
  ch.r += (exp(-ds * ds / (0.003 + 0.012 * q29)) * (0.5 + 0.8 * q29 + 0.3 * q10) + exp(-ds / 0.25) * (0.06 + 0.25 * q29)) * day
        + exp(-max(alt, 0.0) / 0.04) * step(0.0, alt) * (0.08 + 0.3 * q29)
        + exp(-abs(alt) / 0.012) * exp(-abs(v.x - sx) / (0.5 * hw)) * (0.2 + 0.6 * q29)
        + step(alt, 0.0) * exp(alt / 0.06) * exp(-abs(v.x - sx) / (0.6 * hw)) * (0.08 + 0.35 * q29);
  ch.b += exp(-abs(alt - 0.004) / 0.004) * (0.3 + 0.5 * q28);
  float la = atan(v.x - pc.x, pc.y - v.y) * rp;                              // along the rim
  ch.g += (0.4 + 0.6 * pow(0.5 + 0.5 * sin(la * 46.0 + 3.0 * sin(la * 7.0 + q12)), 2.0)) * (0.3 + 0.7 * pow(0.5 + 0.5 * sin(la * 3.1 - 0.3 * q12), 2.0))
        * smoothstep(0.004, 0.02, alt) * exp(-alt / (0.03 + 0.03 * q27)) * (0.08 + 0.8 * q27 + 0.4 * q15);
  float star = 0.0;
  if (alt < 0.0) {                                                           // the towns on the night side
    vec2 cg = vec2(v.x, 1.0) * (5.0 / (0.02 - alt)) + vec2(0.0, 40.0 * q13);
    vec2 ci = floor(cg);
    float hc = loH(vec2(ci.x, mod(ci.y, 256.0)));
    float town = step(0.45, loH(vec2(floor(cg.x / 6.0), mod(floor(cg.y / 12.0), 2560.0)) + 9.0));
    vec2 cf = fract(cg) - 0.5 - (vec2(fract(hc * 7.3), fract(hc * 13.7)) - 0.5) * 0.6;
    float band = floor(fract(hc * 5.0) * 3.0);
    ${BAND_LVL}
    ch += smoothstep(0.22, 0.06, length(cf)) * step(mix(0.95, 0.4, town), hc) * smoothstep(0.0, 0.05, -alt)
        * (0.2 + 0.8 * lvl + 0.8 * env * fract(hc * 31.0)) * ${BAND3};
  } else {
    vec2 sg = v * 38.0 + 100.0;
    float sh = loH(floor(sg));
    vec2 sp = fract(sg) - 0.5 - (vec2(fract(sh * 7.3), fract(sh * 13.7)) - 0.5) * 0.7;
    star = step(0.84, sh) * smoothstep(0.1, 0.0, length(sp)) * (0.22 + 0.3 * q28 + 0.8 * q16 * fract(sh * 31.0)) * smoothstep(0.0, 0.05, alt);
  }
  // the deck: the console, the brow above, a post in the middle, the walls at the sides
  float xn = p.x / hw;
  float sdf = min(min(hh * (0.62 - 0.05 * xn * xn) - p.y, p.y + 0.86 * hh), min(abs(p.x) - 0.013, 0.94 * hw - abs(p.x)));
  float canopy = 1.0 - smoothstep(0.0, px, sdf);
  vec3 con = (1.0 - smoothstep(0.002, 0.002 + px, abs(sdf))) * (0.07 + 0.3 * lv);
  ${DIALS('0.44 * hw', '0.82 * hh', '0.07')}
  ${LAMPS((x) => `hh * (0.62 - 0.05 * pow(${x} / hw, 2.0))`)}
  ch = ch * (1.0 - canopy) + con;
  star *= 1.0 - canopy;
  ${STAR_TAIL(C, 'uv.x', '0.25 + 0.3 * uv.y')}
}`;

  // The two fractal scenes count how long z -> z * z + c takes to leave. fzEsc for one point: x = the count, made
  // smooth; y = how far the point is from the set; z = 1 inside the set; w = how close z came to 0. A point that
  // has not left when the count ends is inside the set if its orbit has settled (dv: how much it still depends on
  // where it began), and counts as on the edge if not.
  // fzShade lights it: rings around the set, each 2.2 times as far from it as the one before, that run outward with
  // the low end (q11); bands of the count that run toward the set with the mids (q14); and the edge of the set as a
  // fine line for the highs, with a glint that runs along it (q17). `fw` is how much the count changes from one
  // pixel to the next: where that is more than a band, the bands give way to their average instead of turning to
  // grain. The levels change the brightness only a little: the music shows in how everything moves.
  // FZ_VIEW: the kick pulls the middle of the picture closer, the snare twists it (q30), and the low end sets it
  // swaying (q13); it leaves the place to look up in `w`.
  const ESCAPE = `
vec4 fzEsc(vec2 z, vec2 c, vec2 dv, float one, float n) {
  float m2 = dot(z, z), clo = 1e9, cnt = 0.0;
  for (int i = 0; i < 340; i++) {
    if (cnt >= n || m2 > 65536.0) break;
    dv = 2.0 * vec2(z.x * dv.x - z.y * dv.y, z.x * dv.y + z.y * dv.x) + vec2(one, 0.0);
    z = vec2(z.x * z.x - z.y * z.y, 2.0 * z.x * z.y) + c;
    m2 = dot(z, z);
    clo = min(clo, m2);
    cnt += 1.0;
  }
  if (m2 <= 65536.0) return vec4(n, 0.0, step(dot(dv, dv), mix(1.0, 1e14, one)), sqrt(clo));   // still here: inside, or (dv large) on the edge
  float lz = 0.5 * log(m2);
  return vec4(cnt + 1.0 - log2(lz), sqrt(m2) * lz / max(length(dv), 1e-12), 0.0, sqrt(clo));
}
vec3 fzShade(vec4 e, float fw, float dn) {
  if (e.z > 0.5) return vec3(0.035 + 0.12 * q29 + 0.05 * q10, 0.0, 0.0);
  float soft = 1.0 / (1.0 + 0.4 * fw * fw);
  float ring = 0.5 + 0.5 * cos(8.0 * log(dn + 1e-6) - q11), bm = 0.5 + 0.5 * cos(${TAU * 0.13} * e.x - q14);
  float edge = exp(-dn / (0.0035 + 0.004 * q28));
  return vec3(mix(0.375, ring * ring, smoothstep(0.003, 0.03, dn)) * (0.11 + 0.36 * q29) + exp(-dn / 0.05) * (0.05 + 0.15 * q29 + 0.1 * q10),
              mix(0.3125, bm * bm * bm, soft) * (0.08 + 0.4 * q27 + 0.15 * q15) + edge * mix(0.5, bm, soft) * (0.08 + 0.25 * q27),
              (edge * (0.75 + 0.25 * soft * cos(${TAU * 0.31} * e.x + q17)) + 0.25 * exp(-dn / 0.02)) * (0.25 + 0.4 * q28 + 0.25 * q16));
}`;
  const FZ_VIEW = `float r2 = dot(p, p);
  vec2 w = p * (1.0 - 0.09 * q10 * exp(-2.5 * r2)) + 0.012 * (0.3 + q29) * vec2(sin(6.0 * p.y + q13), cos(6.0 * p.x + 0.7 * q13));
  float sa = q12 + q30 * exp(-2.0 * r2);
  w = vec2(cos(sa) * w.x - sin(sa) * w.y, sin(sa) * w.x + cos(sa) * w.y);`;

  // -- Mandelbrot Dive: a flight into the Mandelbrot set. It starts with the whole set in view and goes down toward
  //    one spot on its edge, deeper than 3000 times; how fast follows the music, and every kick drives it on. At
  //    the bottom the next dive, to another spot, fades in from the top. q1, q2: the middle of the picture in the
  //    set; q3: how much of it the shorter side shows; q4: how long to count. q5, q6, q7, q18: the same for the
  //    dive that fades in, q19: how far it has. The picture turns slowly with the mids (q12).
  const mandelComp = (C) => `
${ESCAPE}
vec4 mbAt(vec2 c, float n) {                                                 // the two large bodies of the set need no counting
  float cq = (c.x - 0.25) * (c.x - 0.25) + c.y * c.y;
  if (cq * (cq + c.x - 0.25) < 0.25 * c.y * c.y || (c.x + 1.0) * (c.x + 1.0) + c.y * c.y < 0.0625) return vec4(n, 0.0, 1.0, 1.0);
  return fzEsc(vec2(0.0), c, vec2(0.0), 1.0, n);
}
shader_body {
  ${P}
  ${FZ_VIEW}
  vec4 ea = mbAt(vec2(q1, q2) + w * q3, q4);
  vec3 ch = fzShade(ea, fwidth(ea.x), ea.y / q3);
  if (q19 > 0.001) {
    vec4 eb = mbAt(vec2(q5, q6) + w * q7, q18);
    ch = mix(ch, fzShade(eb, fwidth(eb.x), eb.y / q7), smoothstep(0.0, 1.0, q19));
  }
  ${tail(C, '1.0 - exp(-2.5 * r2)', '0.3')}
}`;

  // -- Julia Bloom: the Julia set of a point c that walks around the heart of the Mandelbrot set, a little outside
  //    its edge (q1, q2), so the figure keeps changing its number of arms; how fast it changes follows the music,
  //    and every kick drives it on. The low end draws c inward, across the edge, which closes the figure into one
  //    piece; its inside then shows how close each point came to the middle (mids).
  const juliaComp = (C) => `
${ESCAPE}
shader_body {
  ${P}
  ${FZ_VIEW}
  vec4 e = fzEsc(w * q3, vec2(q1, q2), vec2(1.0, 0.0), 0.0, 180.0);
  vec3 ch = fzShade(e, fwidth(e.x), e.y / q3);
  ch.g += e.z * exp(-5.0 * e.w) * (0.1 + 0.5 * q27);
  ${tail(C, '1.0 - exp(-2.5 * r2)', '0.3')}
}`;

  // the view of the fractal scenes: it turns with the mids (q12), sways with the low end (q13), and every snare
  // twists it to the other side (q30)
  const FZ_MOVE = [
    'a.rl = (a.rl + (0.0004 + 0.0016 * a.q27) * 60 * a.dt) % 6.2831853; a.q12 = a.rl;',
    'a.av = (a.av + (0.004 + 0.03 * Math.min(1.5, a.energy)) * 60 * a.dt) % 6283.1853; a.q13 = a.av;',
    'if (a.snare) { a.sd = -a.sd; a.sv = 0.22 * a.sd; } a.sv *= 0.93; a.lean += (a.sv - a.lean) * 0.15; a.q30 = a.lean;',
  ];
  // where the dives go: spots on the edge of the set around which it looks the same at every depth (Misiurewicz
  // points), so the picture stays rich all the way down: spirals, a star of four arms, a pinwheel, a star of three,
  // a field of spirals, a star of five, a chain of spirals
  const DIVES = [[-0.77568377, 0.13646737], [0.3663629834227644, 0.5915337732614452], [0.3721377054495765, 0.0903982331581729], [-0.1010963638456222, 0.9562865108091415],
    [-0.7994163080266389, 0.1827254826313044], [-0.5622026215230372, 0.6428171490727753], [0.0005697777730443, 0.7514647407619403]];
  const DIVE_X = '[' + DIVES.map((d) => d[0]).join(', ') + ']', DIVE_Y = '[' + DIVES.map((d) => d[1]).join(', ') + ']';

  const PHASES = (b, k) => `a.g1 =(a.g1 + ${b} + ${b} * a.q29 + ${k} * a.ke) % 6283.1853; a.g2 = (a.g2 + ${b} + ${b} * a.q27 + ${k} * a.se) % 6283.1853; a.g3 = (a.g3 + ${b} + ${b} * a.q28 + ${k} * 0.8 * a.he) % 6283.1853; a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;`;

  function build(D) {
    const C = (n) => D.vec3(n);
    // none of these scenes takes the shared whole-screen flash (q9): their accents are local
    const scene = (name, comp, init, frame) => ({ name: 'AtriHord - ' + name, preset: preset(C, { init, frame: frame.concat('a.q9 = 0;').join(' '), warpSrc: CLEAR_WARP, compSrc: comp }) });
    return [
      scene('Sky Burst', skyComp, 'a.kc=0;a.sc=0;a.hc=0;a.k0=9;a.k1=9;a.k2=9;a.k3=9;a.s0=9;a.s1=9;a.h0=9;a.h1=9;a.av=0;a.own=0;', [
        DT,
        'a.k0 = Math.min(9, a.k0 + a.dt); a.k1 = Math.min(9, a.k1 + a.dt); a.k2 = Math.min(9, a.k2 + a.dt); a.k3 = Math.min(9, a.k3 + a.dt);',
        'a.s0 = Math.min(9, a.s0 + a.dt); a.s1 = Math.min(9, a.s1 + a.dt); a.h0 = Math.min(9, a.h0 + a.dt); a.h1 = Math.min(9, a.h1 + a.dt);',
        // a shell on every kick; with no kick for a while, one now and then as long as there is music
        'a.go = a.kick || (a.time - a.kt > 2.2 && a.time - a.own > 1.5 && a.q29 + a.q27 > 0.12) ? 1 : 0;',
        'if (a.go) { a.own = a.time; a.kc = (a.kc + 1) % 4096; a.sl = a.kc % 4; if (a.sl === 0) a.k0 = 0; else if (a.sl === 1) a.k1 = 0; else if (a.sl === 2) a.k2 = 0; else a.k3 = 0; }',
        'if (a.snare) { a.sc = (a.sc + 1) % 4096; if (a.sc % 2 === 0) a.s0 = 0; else a.s1 = 0; }',
        'if (a.hat) { a.hc = (a.hc + 1) % 4096; if (a.hc % 2 === 0) a.h0 = 0; else a.h1 = 0; }',
        'a.av = (a.av + 0.01) % 6283.1853;',
        'a.q11 = a.k0; a.q12 = a.k1; a.q13 = a.k2; a.q4 = a.k3; a.q14 = a.kc; a.q17 = a.s0; a.q30 = a.s1; a.q31 = a.sc; a.q1 = a.h0; a.q2 = a.h1; a.q3 = a.hc; a.q5 = a.av;',
      ]),
      scene('Jelly Drift', jellyComp, 'a.av=0;a.g1=0;a.g2=0;a.g3=0;a.tr=0;', [
        'a.av = (a.av + 0.01 + 0.006 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.g1 = (a.g1 + 0.0005 + 0.0008 * a.q29 + 0.006 * a.ke) % 256; a.g2 = (a.g2 + 0.0005 + 0.0008 * a.q27 + 0.006 * a.se) % 256; a.g3 = (a.g3 + 0.0005 + 0.0008 * a.q28 + 0.004 * a.he) % 256;',
        'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
        'a.tr = (a.tr + 0.004 + 0.004 * Math.min(1.5, a.energy)) % 256; a.q13 = a.tr;',
      ]),
      scene('Contour Map', contourComp, 'a.tr=0;a.g1=0;a.g3=0;', [
        'a.tr = (a.tr + 0.0006 + 0.001 * Math.min(1.5, a.energy) + 0.004 * a.ke) % 256; a.q13 = a.tr;',
        'a.g1 = (a.g1 + 0.05 + 0.5 * a.ke) % 6283.1853; a.q11 = a.g1;',
        'a.g3 = (a.g3 + 0.01 + 0.02 * a.q28 + 0.12 * a.he) % 4096; a.q17 = a.g3;',
      ]),
      scene('Circuit Traces', circuitComp, 'a.tr=0;a.g1=0;a.g2=0;a.g3=0;a.c1=0;a.c2=0;a.c3=0;', [
        'a.tr = (a.tr + 0.0012 + 0.0015 * Math.min(1.5, a.energy)) % 1024; a.q13 = a.tr;',
        'a.g1 = (a.g1 + 0.004 + 0.006 * a.q29 + 0.05 * a.ke) % 64; a.g2 = (a.g2 + 0.004 + 0.006 * a.q27 + 0.05 * a.se) % 64; a.g3 = (a.g3 + 0.005 + 0.007 * a.q28 + 0.04 * a.he) % 64;',
        'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
        'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64; a.q30 = a.c1; a.q31 = a.c2; a.q12 = a.c3;',
      ]),
      scene('String Lights', lightsComp, 'a.t1=0;a.t2=0;a.t3=0;a.g1=0;a.g2=0;a.g3=0;a.sv=0;a.lean=0;', [
        'a.t1 += a.kick; a.t2 += a.snare; a.t3 += 0.5 * a.hat;',
        'if (a.t1 > 4096) { a.t1 -= 4096; a.g1 -= 4096; } if (a.t2 > 4096) { a.t2 -= 4096; a.g2 -= 4096; } if (a.t3 > 4096) { a.t3 -= 4096; a.g3 -= 4096; }',
        'a.g1 += (a.t1 - a.g1) * 0.18; a.g2 += (a.t2 - a.g2) * 0.18; a.g3 += (a.t3 - a.g3) * 0.18;',
        'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
        // the swing of the strings: pushed by the kick, pulled back by a spring
        'a.sv += 0.09 * a.kick - 0.04 * a.lean - 0.1 * a.sv; a.lean += a.sv; a.q30 = a.lean;',
      ]),
      scene('Zen Garden', zenComp, 'a.tr=0;a.av=0;', [
        'a.tr = (a.tr + 0.0004 + 0.0006 * Math.min(1.5, a.energy)) % 186; a.q13 = a.tr;',
        'a.av = (a.av + 0.015 + 0.02 * a.q27) % 6283.1853; a.q12 = a.av;',
      ]),
      scene('Wave Scales', scalesComp, 'a.tr=0;a.g1=0;a.g2=0;a.g3=0;', [
        'a.tr = (a.tr + 0.0003 + 0.0004 * Math.min(1.5, a.energy)) % 48; a.q13 = a.tr;',
        PHASES('0.02', '0.35'),
      ]),
      scene('Afterburner', burnerComp, 'a.av=0;a.tr=0;a.g3=0;', [
        'a.av = (a.av + 0.03 + 0.05 * Math.min(1.5, a.energy)) % 6283.1853; a.q12 = a.av;',
        'a.tr = (a.tr + 0.0008 + 0.002 * Math.min(1.5, a.energy) + 0.003 * a.ke) % 256; a.q13 = a.tr;',
        'a.g3 = (a.g3 + 0.004 + 0.006 * a.q28 + 0.03 * a.he) % 64; a.q17 = a.g3;',
      ]),
      scene('Flight Deck', deckComp, 'a.av=0;a.tr=0;a.g3=0;a.sv=0;a.lean=0;a.sd=1;', [
        'a.av = (a.av + 0.01 + 0.01 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.tr = (a.tr + 0.003 + 0.007 * Math.min(1.5, a.energy) + 0.012 * a.ke) % 4096; a.q13 = a.tr;',
        // the roll of the ship: every kick leans it to the other side, and it comes back by itself
        'if (a.kick) { a.sd = -a.sd; a.sv = 0.09 * a.sd; } a.sv *= 0.97; a.lean += (a.sv - a.lean) * 0.1; a.q30 = a.lean;',
        'a.g3 = (a.g3 + 0.004 + 0.006 * a.q28 + 0.03 * a.he) % 64; a.q17 = a.g3;',
      ]),
      scene('Convoy', convoyComp, 'a.av=0;a.g1=0;a.g2=0;a.g3=0;', [
        'a.av = (a.av + 0.008 + 0.008 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.g1 = (a.g1 + 0.0004 + 0.0008 * a.q29 + 0.004 * a.ke) % 64; a.g2 = (a.g2 + 0.0008 + 0.0014 * a.q27 + 0.005 * a.se) % 64; a.g3 = (a.g3 + 0.0018 + 0.003 * a.q28 + 0.006 * a.he) % 64;',
        'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
      ]),
      scene('Airlock', airlockComp, 'a.op=-1;a.want=0;a.up=0;a.dn=0;a.mv=0;a.pz=0;a.t2=0;a.g2=0;a.g3=0;a.gm=0;a.av=Math.random()*60;a.tr=Math.random()*40;', [
        DT,
        // the loudness of the track, 0..1; without it (a page that does not measure it) the energy has to do
        'a.ld = (typeof window !== "undefined" && window.__visLoud != null) ? window.__visLoud : Math.max(0, Math.min(1, a.energy * 0.75));',
        'if (a.op < 0) { a.want = a.ld > 0.55 ? 1 : 0; a.op = a.want; a.pz = a.want; }',
        'a.up = a.ld > 0.62 ? a.up + a.dt : 0; a.dn = a.ld < 0.45 ? a.dn + a.dt : 0;',
        'if (a.up > 1) a.want = 1; if (a.dn > 1.5) a.want = 0;',
        // it opens in 1.6 s and shuts in 2.4 s, starting and ending softly
        'a.old = a.op; a.op = a.want > a.op ? Math.min(1, a.op + a.dt / 1.6) : Math.max(a.want, a.op - a.dt / 2.4);',
        'a.pz = a.op * a.op * (3 - 2 * a.op); a.q30 = Math.max(0, a.pz * (0.93 + 0.07 * a.ke));',
        'a.mv += ((a.op !== a.old ? 1 : 0) - a.mv) * Math.min(1, a.dt * (a.op !== a.old ? 9 : 1.6)); a.q2 = a.mv; a.q1 = a.ld;',
        'a.av = (a.av + a.dt * (0.1 + 0.1 * Math.min(1.5, a.energy))) % 6283.1853; a.q12 = a.av;',
        'a.tr = (a.tr + a.dt * (0.05 + 0.05 * Math.min(1.5, a.energy)) + 0.002 * a.ke) % 4096; a.q13 = a.tr;',
        'a.t2 += a.snare; if (a.t2 > 4096) { a.t2 -= 4096; a.g2 -= 4096; } a.g2 += (a.t2 - a.g2) * 0.15; a.q14 = a.g2;',
        'a.g3 = (a.g3 + 0.015 + 0.03 * a.q28 + 0.2 * a.he) % 6283.1853; a.q17 = a.g3;',
        'a.gm = (a.gm + 0.003 + 0.006 * a.q27 + 0.03 * a.se) % 64; a.q11 = a.gm;',
      ]),
      scene('Wormhole Transit', transitComp, 'a.tr=0;a.fp=0;a.av=0;a.rl=0;a.g1=0;a.g3=0;', [
        'a.dz = 0.012 + 0.035 * Math.min(1.5, a.energy) + 0.07 * a.ke;',
        'a.tr = (a.tr + a.dz) % 512; a.q13 = a.tr; a.fp = (a.fp + a.dz) % 6283.1853; a.q5 = a.fp;',
        'a.av = (a.av + 0.006 + 0.006 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.rl = (a.rl + 0.0004 + 0.0012 * a.q27 + 0.002 * a.se) % 64; a.q14 = a.rl;',
        'a.g1 = (a.g1 + 0.03 + 0.05 * a.q29 + 0.3 * a.ke) % 6283.1853; a.q11 = a.g1;',
        'a.g3 = (a.g3 + 0.004 + 0.006 * a.q28 + 0.03 * a.he) % 64; a.q17 = a.g3;',
      ]),
      scene('Wormhole Mouth', mouthComp, 'a.av=0;a.tr=0;a.rl=0;a.g3=0;', [
        'a.av = (a.av + 0.01 + 0.01 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.tr = (a.tr + 0.0002 + 0.0003 * Math.min(1.5, a.energy)) % 256; a.q13 = a.tr;',
        'a.rl = (a.rl + 0.002 + 0.004 * a.q27 + 0.01 * a.se) % 6283.1853; a.q14 = a.rl;',
        'a.g3 = (a.g3 + 0.02 + 0.03 * a.q28 + 0.2 * a.he) % 6283.1853; a.q17 = a.g3;',
      ]),
      scene('Low Orbit', orbitComp, 'a.av=0;a.tr=0;a.g3=0;a.sv=0;a.lean=0;a.sd=1;', [
        'a.av = (a.av + 0.008 + 0.01 * a.q27) % 6283.1853; a.q12 = a.av;',
        'a.tr = (a.tr + 0.0015 + 0.003 * Math.min(1.5, a.energy) + 0.004 * a.ke) % 256; a.q13 = a.tr;',
        'if (a.kick) { a.sd = -a.sd; a.sv = 0.03 * a.sd; } a.sv *= 0.98; a.lean += (a.sv - a.lean) * 0.06; a.q30 = a.lean;',
        'a.g3 = (a.g3 + 0.004 + 0.006 * a.q28 + 0.03 * a.he) % 64; a.q17 = a.g3;',
      ]),
      scene('Mandelbrot Dive', mandelComp, 'a.zd=0;a.ti=0;a.rl=0;a.av=0;a.g1=0;a.g2=0;a.g3=0;a.sv=0;a.lean=0;a.sd=1;', [
        DT,
        // how deep the dive is (zd: every 1 is 2.7 times closer): slow without music, faster with it, driven on by the kick
        'a.zd += (0.0005 + 0.002 * Math.min(1.5, a.energy) + 0.014 * a.ke) * 60 * a.dt;',
        `if (a.zd >= 8.5) { a.zd -= 7.8; a.ti = (a.ti + 1) % ${DIVES.length}; }`,
        `a.tx = ${DIVE_X}[a.ti]; a.ty = ${DIVE_Y}[a.ti]; a.zk = Math.exp(-1.7 * a.zd);`,
        'a.q1 = a.tx - (0.6 + a.tx) * a.zk; a.q2 = a.ty - a.ty * a.zk; a.q3 = 2.6 * Math.exp(-a.zd); a.q4 = 80 + 30 * a.zd;',
        // the next dive fades in over the last 0.7 of this one
        `a.zb = Math.max(0, a.zd - 7.8); a.ux = ${DIVE_X}[(a.ti + 1) % ${DIVES.length}]; a.uy = ${DIVE_Y}[(a.ti + 1) % ${DIVES.length}]; a.zk = Math.exp(-1.7 * a.zb);`,
        'a.q5 = a.ux - (0.6 + a.ux) * a.zk; a.q6 = a.uy - a.uy * a.zk; a.q7 = 2.6 * Math.exp(-a.zb); a.q18 = 80 + 30 * a.zb; a.q19 = Math.min(1, a.zb / 0.7);',
        PHASES('0.02', '0.3'),
      ].concat(FZ_MOVE)),
      scene('Julia Bloom', juliaComp, 'a.th=0;a.lw=0;a.rl=0;a.av=0;a.g1=0;a.g2=0;a.g3=0;a.sv=0;a.lean=0;a.sd=1;', [
        DT,
        // c walks around the set (th), drawn inward by the low end (lw)
        'a.th = (a.th + (0.0004 + 0.002 * Math.min(1.5, a.energy) + 0.01 * a.ke) * 60 * a.dt) % 6.2831853;',
        'a.lw += (a.q29 - a.lw) * 0.05; a.cr = 1.05 - 0.07 * a.lw;',
        'a.q1 = a.cr * (0.5 * Math.cos(a.th) - 0.25 * Math.cos(2 * a.th)); a.q2 = a.cr * (0.5 * Math.sin(a.th) - 0.25 * Math.sin(2 * a.th)); a.q3 = 2.7;',
        PHASES('0.02', '0.3'),
      ].concat(FZ_MOVE)),
    ];
  }

  // when each scene last changed (the scene explorer sorts by it)
  window.VisPresets.add(build, {
    'Sky Burst': '2026-12-24 13:30',
    'Jelly Drift': '2026-12-24 13:30',
    'Contour Map': '2026-12-24 13:30',
    'Circuit Traces': '2026-12-24 13:30',
    'String Lights': '2026-12-24 15:40',
    'Zen Garden': '2026-12-24 13:30',
    'Wave Scales': '2026-12-24 13:30',
    'Afterburner': '2026-12-24 15:40',
    'Flight Deck': '2026-12-24 15:40',
    'Convoy': '2026-12-24 15:40',
    'Airlock': '2027-01-01 20:58',
    'Wormhole Transit': '2026-12-24 15:40',
    'Wormhole Mouth': '2026-12-24 15:40',
    'Low Orbit': '2026-12-24 15:40',
    'Mandelbrot Dive': '2026-12-24 18:40',
    'Julia Bloom': '2026-12-24 18:40',
  });
})();
