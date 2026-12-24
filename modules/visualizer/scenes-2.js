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

  const PHASES = (b, k) => `a.g1 = (a.g1 + ${b} + ${b} * a.q29 + ${k} * a.ke) % 6283.1853; a.g2 = (a.g2 + ${b} + ${b} * a.q27 + ${k} * a.se) % 6283.1853; a.g3 = (a.g3 + ${b} + ${b} * a.q28 + ${k} * 0.8 * a.he) % 6283.1853; a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;`;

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
      scene('String Lights', lightsComp, 'a.t1=0;a.t2=0;a.t3=0;a.g1=0;a.g2=0;a.g3=0;a.sv=0;a.sx=0;', [
        'a.t1 += a.kick; a.t2 += a.snare; a.t3 += 0.5 * a.hat;',
        'if (a.t1 > 4096) { a.t1 -= 4096; a.g1 -= 4096; } if (a.t2 > 4096) { a.t2 -= 4096; a.g2 -= 4096; } if (a.t3 > 4096) { a.t3 -= 4096; a.g3 -= 4096; }',
        'a.g1 += (a.t1 - a.g1) * 0.18; a.g2 += (a.t2 - a.g2) * 0.18; a.g3 += (a.t3 - a.g3) * 0.18;',
        'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
        // the swing of the strings: pushed by the kick, pulled back by a spring
        'a.sv += 0.09 * a.kick - 0.04 * a.sx - 0.1 * a.sv; a.sx += a.sv; a.q30 = a.sx;',
      ]),
      scene('Zen Garden', zenComp, 'a.tr=0;a.av=0;', [
        'a.tr = (a.tr + 0.0004 + 0.0006 * Math.min(1.5, a.energy)) % 186; a.q13 = a.tr;',
        'a.av = (a.av + 0.015 + 0.02 * a.q27) % 6283.1853; a.q12 = a.av;',
      ]),
      scene('Wave Scales', scalesComp, 'a.tr=0;a.g1=0;a.g2=0;a.g3=0;', [
        'a.tr = (a.tr + 0.0003 + 0.0004 * Math.min(1.5, a.energy)) % 48; a.q13 = a.tr;',
        PHASES('0.02', '0.35'),
      ]),
    ];
  }

  // when each scene last changed (the scene explorer sorts by it)
  window.VisPresets.add(build, {
    'Sky Burst': '2026-12-24 13:30',
    'Jelly Drift': '2026-12-24 13:30',
    'Contour Map': '2026-12-24 13:30',
    'Circuit Traces': '2026-12-24 13:30',
    'String Lights': '2026-12-24 13:30',
    'Zen Garden': '2026-12-24 13:30',
    'Wave Scales': '2026-12-24 13:30',
  });
})();
