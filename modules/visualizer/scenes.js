// The AtriHord scene set: our own Butterchurn (MilkDrop) presets in the AtriHord Spectrum design language
// (vis/design.js), meant to play one after another (vis/conductor.js changes them on phrases, drops or a trigger).
// VisPresets.set(VisDesign) -> [{ name, preset }]; a scheme change = build again and load with a blend.
//
// What every scene shares:
//  - Everything is drawn into CHANNELS, not colours: red = low end (kick, bass, the main shape), green = mids and
//    harmony, blue = highs. The composite pass tone maps each channel on its own and maps it through the design's
//    colours, so a loud bass layer cannot drown the others and all three roles are always on screen.
//  - Every channel has a CONTINUOUS layer driven by its band level, plus accents on onsets (kick / snare / hat), so
//    music without a clear snare or hats still shows all colours.
//  - The main shape is a superformula loop (red): its lobe count morphs to a new value every 8 kicks, kicks make it
//    spikier, bigger and give it a turn (direction flips every 4 kicks), the bass swells it, the waveform roughens
//    its edge. The feedback pass carries every frame of it outward into a tunnel of its own past.
//  - The composite pass folds the picture into a kaleidoscope whose order changes every 16 kicks, adds glow, lays
//    the ground (night -> ink) under it, adds the flash: sparing and faint (owner, 2026-12-24): at most one in 4 s, <= 0.06 white; a scene can do without (`flash: 0`).
//  - Since 1.5.0 there are scenes of other families too (Aurora Veil, Lissajous Loom, Neon Horizon, Silk Currents,
//    Shockwave Reactor, Prism Lattice): they share the channels, the palette, the onsets and the flash cap, but have
//    their own feedback and composite instead of the tunnel and the kaleidoscope (see "scene families" below).
//    1.7.0 added Glass Tide, Ember Drift, Helix Engine, Block Tide and Ink Bloom (see "scene families of 1.7.0").
//    1.8.0 added Arc Storm, Orbit Garden, Mosaic Glass, Mercury Pool and Wire Globe (see "scene families of 1.8.0").
//    1.9.0 added 94 scenes: fourteen of their own kind and eight each on ten themes (see "scene families of 1.9.0").
//  - Onsets come from bass/mid/treb against their slow averages; if window.__visIn exists (the pseudo-MIDI, later),
//    its kick / snare / hat / energy values win.
//
// Shared q-variables (frame -> shapes, waves, shaders):
//   q1 zoom/frame (<1 = in)  q2 rotation/frame  q3 swirl  q4..q6 channel decay (R, G, B)  q7 symmetry order
//   q8 amber (energy)  q9 flash  q10 kick env  q15 snare env  q16 hat env  q18/q19 shape-position scale x/y
//   q20/q21 lobe count from/to  q22 morph 0..1  q23 superformula exponent  q24 its normaliser  q25 main rotation
//   q26 main scale  q27 mid level  q28 high level  q29 bass level (levels 0..1)
//   q32 wave scale (see the aspect note in frameEqs)   q11..q14, q17, q30, q31: free for the scene
(function () {
  'use strict';

  const fn = (body) => new Function('a', body + ' return a;');   // Butterchurn runs equations as functions of `a`
  const TAU = '6.2831853';
  const list = (v) => '[' + v.join(', ') + ']';

  // ---- shared equations ----------------------------------------------------------------------------------------
  function initEqs(o) {
    return 'a.kt=-9;a.st=-9;a.ht=-9;a.ft=-9;a.kicks=0;a.fl=0;a.ke=0;a.se=0;a.he=0;a.dir=1;a.rv=0;a.rot=0;a.mt=1;' +
      `a.sym=${o.sym[0]};a.m0=${o.lobes[0]};a.m1=${o.lobes[0]};` + (o.init || '');
  }
  function frameEqs(o) {
    return [
      'a.vin = (typeof window !== "undefined" && window.__visIn) ? window.__visIn : null;',
      'a.energy = Math.min(2, (a.bass_att + a.mid_att + a.treb_att) / 3);',
      'a.kick = a.vin ? (a.vin.kick ? 1 : 0) : ((a.bass > 1.25 * a.bass_att && a.bass > 0.55 && a.time - a.kt > 0.25) ? 1 : 0);',
      'a.snare = a.vin ? (a.vin.snare ? 1 : 0) : ((a.mid > 1.3 * a.mid_att && a.mid > 0.6 && a.time - a.st > 0.2) ? 1 : 0);',
      'a.hat = a.vin ? (a.vin.hat ? 1 : 0) : ((a.treb > 1.3 * a.treb_att && a.time - a.ht > 0.09) ? 1 : 0);',
      'if (a.vin && a.vin.energy != null) a.energy = 2 * a.vin.energy;',
      'if (a.kick) { a.kt = a.time; a.kicks += 1; }',
      'if (a.snare) a.st = a.time;',
      'if (a.hat) a.ht = a.time;',
      // envelopes live in own variables (q-variables are not carried from frame to frame) and are copied out
      'a.ke = a.kick ? 1 : a.ke * 0.82; a.se = a.snare ? 1 : a.se * 0.8; a.he = a.hat ? 1 : a.he * 0.7;',
      'a.q10 = a.ke; a.q15 = a.se; a.q16 = a.he;',
      // continuous levels 0..1 (the band values hover around 1 on average)
      'a.q29 = Math.max(0, Math.min(1, (a.bass_att - 0.35) / 1.3));',
      'a.q27 = Math.max(0, Math.min(1, (a.mid_att - 0.35) / 1.3));',
      'a.q28 = Math.max(0, Math.min(1, (a.treb_att - 0.35) / 1.3));',
      // travel: always inward, faster with energy and on the kick
      `a.q1 = ${o.zoom[0]} - ${o.zoom[1]} * a.energy - ${o.zoom[2]} * a.ke;`,
      'a.q2 = 0.0025 * Math.sin(a.time * 0.17) + 0.003 * Math.max(0, a.bass_att - 1);',
      'a.q3 = Math.sin(a.time * 0.11);',
      `a.q4 = ${o.decay[0]}; a.q5 = ${o.decay[1]}; a.q6 = ${o.decay[2]};`,
      // kaleidoscope order: a new one every 16 kicks
      `a.symset = ${list(o.sym)};`,
      'if (a.kick && a.kicks % 16 === 0) a.sym = a.symset[Math.floor(Math.random() * a.symset.length)];',
      'a.q7 = a.sym;',
      // main shape: a new lobe count every 8 kicks, morphed over ~0.7 s
      `a.lobeset = ${list(o.lobes)};`,
      'if (a.kick && a.kicks % 8 === 4) { a.m0 = a.m1; a.nm = a.m1; while (a.nm === a.m1 && a.lobeset.length > 1) a.nm = a.lobeset[Math.floor(Math.random() * a.lobeset.length)]; a.m1 = a.nm; a.mt = 0; }',
      'a.mt = Math.min(1, a.mt + 1.4 / Math.max(20, a.fps || 60));',
      'a.q20 = a.m0; a.q21 = a.m1; a.q22 = a.mt * a.mt * (3 - 2 * a.mt);',
      // spikiness: rounded polygon (0) .. star (1); the kick and the bass push it toward the star
      `a.sp = Math.max(0, Math.min(1, ${o.spike} + 0.5 * a.ke + 0.25 * a.q29));`,
      'a.q23 = 6 + (0.35 - 6) * a.sp;',
      'a.q24 = a.q23 > 2 ? Math.SQRT2 * Math.pow(2, -1 / a.q23) : 1;',
      // turn: each kick gives a push, the direction flips every 4 kicks
      'if (a.kick) { if (a.kicks % 4 === 0) a.dir = -a.dir; a.rv += 0.045 * a.dir; }',
      'a.rv *= 0.93; a.rot += a.rv + 0.002 * a.dir; a.q25 = a.rot;',
      'a.q26 = 1 + 0.35 * a.ke + 0.2 * a.q29;',
      // energy colour and the flash. The flash lights the whole screen, the dark ground too, so it is sparing and
      // faint: a loud kick at most once in 4 s, at most 0.06 white (`flash` scales it; 0 = none in this scene)
      'a.q8 = Math.max(0, Math.min(1, a.energy - 1.1));',
      o.flash > 0 ? `if (a.kick && a.energy > 1.35 && a.time - a.ft > 4) { a.fl = ${(0.06 * Math.min(1, o.flash)).toFixed(3)}; a.ft = a.time; }` : '',
      'a.fl *= 0.8; a.q9 = a.fl;',
      // Keeping things round. Butterchurn hands the equations the INVERSE aspects (wide: aspectx = 1, aspecty = w/h).
      // Shape centres are plain screen coordinates: x scales by 1/aspecty, y by 1/aspectx (q18, q19). Custom waves
      // are already aspect-corrected by Butterchurn, in units of the LONGER side; q32 rescales them to the shorter
      // side, so one radius means the same size in waves and shape placements (0.5 = half the shorter side).
      'a.q18 = 1 / (a.aspecty || 1); a.q19 = 1 / (a.aspectx || 1); a.q32 = a.q18 * a.q19;',
      o.frame || '',
    ].join('\n');
  }

  // ---- shaders --------------------------------------------------------------------------------------------------
  // Feedback: each scene moves the previous frame its own way; the body sets `an` (angle) and `rs` (source radius).
  const WARPS = {
    // straight tunnel: zoom in, slow roll, a little swirl near the centre
    tunnel: 'an += q2 + q3 * 0.005 * (0.3 - r); float rs = r * q1;',
    // spiral: the further out, the more it turns, so the trails become spiral arms; the kick winds them up
    twist: 'an += q2 + 0.004 * q3 + (0.025 + 0.03 * q10) * r; float rs = r * q1;',
    // bloom: zooms faster along q11 directions, so the trails grow into petals; q12 turns the petals
    bloom: 'float rs = r * (q1 - 0.01 * (0.5 + q29) * cos(q11 * an + q12)); an += q2;',
    // ripple: a wave runs outward through the radius, so every trail wobbles as it travels
    ripple: 'float rs = r * q1 + 0.003 * (0.4 + q29) * sin(r * 40.0 - time * 5.0); an += q2;',
    // weave: a slow turn that swings back and forth, so a drawn figure is laid over itself like threads
    weave: 'an += q2 + 0.006 * q3; float rs = r * q1;',
    // blast: outward, shoved by the kick, torn sideways by a turbulence that grows with the bass
    blast: 'an += q2 + 0.012 * (0.4 + q29) * sin(an * 5.0 + r * 9.0 - time * 1.3); float rs = r * (q1 - 0.012 * q10);',
  };
  const warpShader = (body) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy;
  float r = length(p);
  float an = atan(p.y, p.x);
  ${body}
  vec2 src = vec2(cos(an), sin(an)) * rs * aspect.zw + 0.5;
  vec3 c = texture(sampler_main, src).xyz * vec3(q4, q5, q6);
  ret = max(c - 0.002, 0.0);
}`;
  // Composite: kaleidoscope, glow, each channel tone mapped on its own and mapped to its colour, ground, flash.
  const compShader = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy;
  float r = length(p);
  float an = atan(p.y, p.x);
  if (q7 > 1.5) {
    float s = 6.2831853 / q7;
    an = abs(mod(an + 0.5 * s, s) - 0.5 * s);
  }
  vec2 k = vec2(cos(an), sin(an)) * r * aspect.zw + 0.5;
  vec3 ch = texture(sampler_main, k).xyz;
  ch += (texture(sampler_blur1, k).xyz * scale1 + bias1) * 1.2;
  vec3 tm = 1.0 - exp(-ch * vec3(1.3, 1.8, 2.2));
  vec3 low = mix(${C('blue')}, ${C('violet')}, clamp(r * 1.8, 0.0, 1.0));
  vec3 col = tm.x * low + tm.y * ${C('magenta')} + tm.z * ${C('cyan')};
  col += ${C('amber')} * pow(clamp(tm.x * tm.y, 0.0, 1.0), 0.75) * q8 * 1.5;
  col = 1.0 - exp(-col * 1.25);
  vec3 ground = mix(${C('night')}, ${C('ink')}, clamp(r * 1.5, 0.0, 1.0));
  col = ground + col * (1.0 - ground);
  col = mix(col, ${C('white')}, q9);
  ret = col;
}`;

  // ---- building blocks ------------------------------------------------------------------------------------------
  const pos = (rr) => `a.x = 0.5 + ${rr} * Math.cos(a.t) * a.q32; a.y = 0.5 + ${rr} * Math.sin(a.t) * a.q32;`;   // waves only
  // superformula radius (normalised to max 1) for lobe count m at angle u -> into variable `out`
  const sf = (m, u, out) => `a.cc = Math.pow(Math.abs(Math.cos(${m} * ${u} / 4)), a.q23) + Math.pow(Math.abs(Math.sin(${m} * ${u} / 4)), a.q23); ${out} = Math.pow(Math.max(a.cc, 1e-4), -1 / a.q23) / a.q24;`;
  const CH = { r: [1, 0, 0], g: [0, 1, 0], b: [0, 0, 1] };
  const colourEqs = (c) => `a.r = ${CH[c][0]}; a.g = ${CH[c][1]}; a.b = ${CH[c][2]};`;

  function wave(o) {
    const [r, g, b] = CH[o.ch];
    return {
      baseVals: Object.assign({ enabled: 1, samples: 512, sep: 0, scaling: 1, smoothing: 0, r, g, b, a: 0, spectrum: 0, usedots: 0, thick: 1, additive: 1 }, o.base || {}),
      init_eqs_str: '',
      frame_eqs_str: (o.frame || '') + ' ' + colourEqs(o.ch),
      point_eqs_str: o.point,
    };
  }
  function shape(o) {
    const [r, g, b] = CH[o.ch];
    const fill = o.fill ? 1 : 0;
    return {
      baseVals: Object.assign({ enabled: 1, sides: 72, additive: 1, thickoutline: 1, textured: 0, num_inst: 1, x: 0.5, y: 0.5, rad: 0.05, ang: 0,
        r: r * fill, g: g * fill, b: b * fill, a: 0, r2: r * fill, g2: g * fill, b2: b * fill, a2: 0, border_r: r, border_g: g, border_b: b, border_a: 0 }, o.base || {}),
      init_eqs_str: '',
      frame_eqs_str: o.frame,
    };
  }
  // the main shape: superformula loop, morphing between q20 and q21 lobes; `spin` -1 turns it the other way
  function mainShape(o) {
    const m = o.mul || 1;
    return wave({
      ch: o.ch || 'r',
      frame: `a.a = ${o.alpha};`,
      point: [
        `a.t = ${TAU} * a.sample;`,
        `a.u = a.t - ${o.spin || 1} * a.q25;`,
        sf(`a.q20 * ${m}`, 'a.u', 'a.r0'),
        sf(`a.q21 * ${m}`, 'a.u', 'a.r1'),
        `a.rr = (a.r0 + (a.r1 - a.r0) * a.q22) * ${o.scale} * a.q26 + 0.012 * a.value1;`,
        pos('a.rr'),
      ].join('\n'),
    });
  }
  const OFF_SHAPE = { baseVals: { enabled: 0 }, init_eqs_str: '', frame_eqs_str: '' };
  const OFF_WAVE = { baseVals: { enabled: 0 }, init_eqs_str: '', frame_eqs_str: '', point_eqs_str: '' };

  function preset(C, o) {
    o = Object.assign({ sym: [1], lobes: [4], spike: 0, zoom: [1, 0, 0], decay: [0.96, 0.96, 0.9], flash: 1 }, o);
    const shapes = (o.shapes || []).concat([OFF_SHAPE, OFF_SHAPE, OFF_SHAPE, OFF_SHAPE]).slice(0, 4).map((s) => Object.assign({}, s));
    const waves = (o.waves || []).concat([OFF_WAVE, OFF_WAVE, OFF_WAVE, OFF_WAVE]).slice(0, 4).map((w) => Object.assign({}, w));
    // Butterchurn takes the equations both as text and as compiled functions; give both
    for (const s of shapes) { s.init_eqs = fn(s.init_eqs_str || ''); s.frame_eqs = fn(s.frame_eqs_str || ''); }
    for (const w of waves) { w.init_eqs = fn(w.init_eqs_str || ''); w.frame_eqs = fn(w.frame_eqs_str || ''); w.point_eqs = fn(w.point_eqs_str || ''); }
    const init = initEqs(o), frame = frameEqs(o);
    return {
      baseVals: {
        decay: 1, gammaadj: 1, zoom: 1, rot: 0, warp: 0, wave_a: 0, wave_mode: 0, ob_size: 0, ib_size: 0, mv_a: 0,
        echo_alpha: 0, darken_center: 0, brighten: 0, darken: 0, invert: 0, solarize: 0, additivewave: 1,
      },
      shapes, waves,
      init_eqs_str: init, frame_eqs_str: frame, pixel_eqs_str: '',
      init_eqs: fn(init), frame_eqs: fn(frame), pixel_eqs: fn(''),
      warp: o.warpSrc || warpShader(WARPS[o.warp]),     // a scene of another family brings its own shaders
      comp: o.compSrc ? o.compSrc(C) : compShader(C),
    };
  }

  // ---- the scenes -----------------------------------------------------------------------------------------------
  // a jagged ring (green): a triangle-wave radius of q11 spikes; always there with the mids, deeper on the snare
  const jaggedRing = (radius) => wave({
    ch: 'g',
    frame: 'a.a = Math.min(1, 0.18 + 0.55 * a.q27 + 0.6 * a.q15);',
    point: [
      `a.t = ${TAU} * a.sample;`,
      'a.f = (a.sample * a.q11 + a.q12) % 1;',
      'a.tri = Math.abs(a.f - 0.5) * 2;',
      `a.rr = ${radius} * (1 + 0.15 * a.q10) * (1 + (0.18 + 0.45 * a.q15) * (a.tri - 0.5)) + 0.012 * a.value1;`,
      pos('a.rr'),
    ].join('\n'),
  });
  // sparks (blue): small diamonds on a ring, flickering with the highs and the hats
  const sparks = (radius, n) => shape({
    ch: 'b', fill: true,
    base: { sides: 4, thickoutline: 0, num_inst: n, rad: 0.006 },
    frame: [
      `a.th = ${TAU} * a.instance / a.num_inst + a.time * 0.4;`,
      `a.rr = ${radius} * (1 + 0.2 * a.q10);`,
      'a.x = 0.5 + a.rr * Math.cos(a.th) * a.q18; a.y = 0.5 + a.rr * Math.sin(a.th) * a.q19;',
      'a.a = (0.25 * a.q28 + 0.75 * a.q16) * (0.4 + 0.6 * Math.random()); a.a2 = a.a;',
      'a.rad = 0.004 + 0.007 * a.q16;',
    ].join('\n'),
  });
  // treble shimmer (blue): the waveform as a thin outer ring, always on with the highs
  const shimmer = (radius) => wave({
    ch: 'b', base: { samples: 360, smoothing: 0.3 },
    frame: 'a.a = 0.12 + 0.5 * a.q28 + 0.3 * a.q16;',
    point: [`a.t = ${TAU} * a.sample;`, `a.rr = ${radius} + 0.03 * a.value1;`, pos('a.rr')].join('\n'),
  });

  // ---- scene families beyond the tunnel (1.5.0) -----------------------------------------------------------------
  // These keep the channels, the palette, the onsets and the flash cap, but not the tunnel: each brings its own
  // feedback (warpSrc, which reads uv_orig: the shared frame equations turn the mesh behind uv, for the tunnels) and
  // its own composite (compSrc). Screen coordinates here: sx 0..1 left to right, sy 0..1 top
  // to bottom, whatever the aspect ratio. In both shaders that is uv; the y of a wave or a shape runs the other way.
  const SY = 'uv.y';                                 // sy in a shader
  const SHORT = 'min(aspect.x, aspect.y)';           // (uv - 0.5) * aspect.xy / SHORT: the shorter side is 1
  const BLUR = (k) => `(texture(sampler_blur1, ${k}).xyz * scale1 + bias1)`;
  // a wave point at a screen position
  const scr = (sx, sy) => `a.x = 0.5 + ((${sx}) - 0.5) * a.q19; a.y = 0.5 + (0.5 - (${sy})) * a.q18;`;
  // the end of every composite: `ch` (the three channels) -> tone map, palette, ground, flash. `lowMix` 0..1 picks
  // between the two low colours, `groundMix` between night and ink; `extra` may still change `col`.
  const tail = (C, lowMix, groundMix, extra) => `
  vec3 tm = 1.0 - exp(-ch * vec3(1.3, 1.8, 2.2));
  vec3 low = mix(${C('blue')}, ${C('violet')}, clamp(${lowMix}, 0.0, 1.0));
  vec3 col = tm.x * low + tm.y * ${C('magenta')} + tm.z * ${C('cyan')};
  col += ${C('amber')} * pow(clamp(tm.x * tm.y, 0.0, 1.0), 0.75) * q8 * 1.5;
  col = 1.0 - exp(-col * 1.25);
  ${extra || ''}
  vec3 ground = mix(${C('night')}, ${C('ink')}, clamp(${groundMix}, 0.0, 1.0));
  col = ground + col * (1.0 - ground);
  col = mix(col, ${C('white')}, q9);
  ret = col;`;
  // a pseudo-random number 0..1 from a number, in an equation
  const hash = (v, out, k) => `${out} = Math.sin((${v}) * ${k || 12.9898}) * 43758.5453; ${out} -= Math.floor(${out});`;

  // -- Aurora Veil: three curtains (one per band) stand in space and run away from the viewer into the distance.
  //    Nothing here is feedback: the composite finds, per pixel, where the line of sight passes through each curtain
  //    (a surface v = X(u) over ground axes u, v turned by the curtain's own angle against the viewing direction,
  //    from its lower edge at height 0 up to the height of its rays) and lights that spot, so the edges stay sharp. The viewer is at height 1; the point everything runs toward is AURORA_HZ down the
  //    screen. Each curtain has a brush (a distance) that moves away in strokes, pushed on by its band's onsets
  //    (kick, snare, hat), and lights the stretch it passes.
  const AURORA_HZ = 0.2;
  const AURORA_WARP = `shader_body {
  ret = vec3(0.0);
}`;
  const auroraComp = (C) => `
float auX(float z, float k, float amp, float fr, float off) {
  return off + amp * sin((z - q13 * 0.35) * fr + k * 1.7 + q12) + 0.35 * amp * sin(z * fr * 2.3 - q12 * 1.3 + k);
}
// one curtain along the line of sight (dx, dy, 1) * t: x = how much of it shows in its lower part, y = in its upper
vec2 auCurtain(float dx, float dy, float k, float amp, float fr, float off, float ang, float pen, float level, float hit) {
  vec2 acc = vec2(0.0);
  float ca = cos(ang), sa = sin(ang);
  float du = ca + dx * sa, dv = dx * ca - sa;         // u and v along the line of sight, per t
  float t0 = 0.55;
  float g0 = dv * t0 - auX(du * t0, k, amp, fr, off);
  for (int i = 0; i < 30; i++) {
    float t1 = t0 * 1.12;
    float g1 = dv * t1 - auX(du * t1, k, amp, fr, off);
    if (g0 * g1 < 0.0) {
      float tc = mix(t0, t1, g0 / (g0 - g1));
      float zz = du * tc - q13 * 0.5;                                // the pattern travels along the curtain
      float rh = 0.6 + 0.4 * sin(zz * 2.1 + k * 4.0) * sin(zz * 0.7 - k);          // how high the rays reach here
      float st = 0.5 + 0.5 * sin(zz * 12.0 + k * 2.1 + 2.5 * sin(zz * 1.7 + k));   // the single rays
      float y = 1.0 + dy * tc;
      float yn = y / (1.7 * rh * (1.0 + 0.3 * hit));                   // the rays jump up on the band's onset
      if (yn > 0.0 && yn < 1.0) {
        float body = (1.0 - smoothstep(0.55, 1.0, yn)) * (0.22 + 0.78 * exp(-yn * 4.0)) * (0.3 + 0.7 * st * st);
        float edge = 1.0 - smoothstep(0.055, 0.075, y);                    // the lower edge: a small bar
        float stroke = tc < pen ? exp(-(pen - tc) * 0.5) : exp(-(tc - pen) * 6.0);
        float w = (0.3 + 0.5 * level + 1.3 * stroke * (0.5 + 0.5 * level)) * exp(-tc * 0.13) * smoothstep(0.6, 1.3, tc);
        acc += vec2(body * (1.0 - yn) + 0.8 * edge, body * yn * 1.6) * w;
      }
    }
    t0 = t1; g0 = g1;
  }
  return acc;
}
shader_body {
  vec2 p = (uv - vec2(0.5, ${AURORA_HZ.toFixed(2)})) * aspect.xy / ${SHORT};
  float dx = p.x * 1.15 + 0.03 * sin(q12 * 0.7);
  float dy = -p.y * 1.15;
  vec2 lo = auCurtain(dx, dy, 0.0, 0.7, 0.9, -2.3, 1.22, 0.6 + 10.0 * q11, q29, q10);
  vec2 mi = auCurtain(dx, dy, 1.0, 0.9, 0.7, 3.3, -0.95, 0.6 + 10.0 * q14, q27, q15);
  vec2 hi = auCurtain(dx, dy, 2.0, 0.8, 0.6, -0.6, 0.4, 0.6 + 10.0 * q17, q28, q16);
  // every curtain shows in its own channel; the tops of all of them lean into the low one (violet)
  vec3 ch = vec3(lo.x + lo.y + 0.55 * (mi.y + hi.y), mi.x + 0.35 * mi.y, hi.x + 0.35 * hi.y) * (1.0 + 0.3 * q10);
  float up = 1.0 - ${SY};
  // stars: one in some cells of a grid, twinkling with the highs and the hats; the aurora outshines them
  vec2 sg = uv * aspect.xy * 46.0;
  vec2 cell = floor(sg);
  float h = fract(sin(dot(cell, vec2(12.9898, 78.233))) * 43758.5453);
  vec2 sp = fract(sg) - 0.5 - (vec2(fract(h * 7.3), fract(h * 13.7)) - 0.5) * 0.7;
  float star = step(0.8, h) * smoothstep(0.09 + 0.05 * fract(h * 5.1), 0.0, length(sp))
    * (0.25 + 0.35 * q28 + 0.8 * q16 * fract(h * 31.0));
  ${tail(C, 'up * 1.3', '0.3 + up * 0.9', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(0.5)), 0.0, 1.0));')}
}`;

  // -- Neon Horizon: a floor grid drawn in perspective (in the composite, not in the feedback) rolls toward the
  //    viewer at the speed of the music; above it a striped sun, and the spectrum as a skyline whose echoes rise.
  const HZ = 0.58;                                   // the horizon's sy
  const HORIZON_WARP = `shader_body {
  vec2 c0 = vec2(0.5, ${HZ.toFixed(3)});
  vec2 src = c0 + (uv_orig - c0) * (q1 - 0.004 * q10) + vec2(0.0, 0.0011 + 0.0012 * q29);   // away from the sun, and up
  vec3 c = texture(sampler_main, src).xyz * vec3(q4, q5, q6);
  ret = max(c - 0.0022, 0.0);
}`;
  const horizonComp = (C) => `shader_body {
  float sy = ${SY};
  float hz = ${HZ.toFixed(3)};
  float m = ${SHORT};
  float px = (uv.x - 0.5) * aspect.x / m;
  float py = (hz - sy) * aspect.y / m;
  vec3 ch = vec3(0.0);
  float disc = 0.0;
  vec3 sun = vec3(0.0);
  if (py > 0.0) {
    ch = texture(sampler_main, uv).xyz + ${BLUR('uv')} * 1.2;
    float sr = 0.27 * q11;
    float dd = length(vec2(px, py - 0.07));
    float h = clamp((py - 0.07 + sr) / (2.0 * sr), 0.0, 1.0);
    float cut = smoothstep(0.0, 0.08, sin((py + q12) * 150.0 * (0.45 + 0.55 * h)) + 1.45 * h - 0.62);
    disc = smoothstep(sr, sr - 0.006, dd) * cut;
    sun = mix(${C('magenta')}, ${C('amber')}, h);
    ch.x += 0.55 * exp(-dd * 5.0) * (0.5 + 0.5 * q29 + 0.5 * q10);
    ch *= 1.0 - 0.75 * disc;
  } else {
    float dp = -py;
    float z = 1.0 / (dp + 0.003);
    vec2 g = vec2(px * z * 0.9, z * 0.22);
    vec2 gw = fwidth(g);
    vec2 gl = abs(fract(vec2(g.x, g.y + q13) - 0.5) - 0.5) / (gw * 1.4 + 0.012);
    float line = (1.0 - min(min(gl.x, gl.y), 1.0)) * exp(-max(gw.x, gw.y) * 1.6);
    ch.x = line * (0.55 + 0.9 * q10 + 0.3 * q29);
    vec2 mk = vec2(uv.x, hz - dp * m * aspect.w * 0.7);
    ch += ${BLUR('mk')} * 0.9 * exp(-dp * 4.0);
    ch.y += 0.5 * exp(-abs(px) * 5.0 - dp * 5.0) * q11;
  }
  float hr = abs(py);
  ${tail(C, '0.25 + hr * 2.2', '0.25 + hr * 1.6', 'col = mix(col, sun, disc);\n  col += ' + C('magenta') + ' * 0.5 * exp(-hr * 60.0);')}
}`;
  const skyline = (dir) => wave({
    ch: 'g', base: { samples: 512, spectrum: 1, smoothing: 0.7 },
    frame: 'a.a = 1;',
    point: [
      'a.f = Math.min(1, a.sample / 0.55);',
      `a.sy = ${HZ} - 0.006 - 0.24 * Math.min(1, Math.abs(a.value1) * 0.9) * (0.45 + 0.55 * a.f);`,
      'a.a = (a.sample <= 0.55 ? 1 : 0) * Math.min(1, 0.3 + 0.6 * a.q27 + 0.3 * a.q15);',
      scr(`0.5 + ${dir} * 0.5 * a.f`, 'a.sy'),
    ].join('\n'),
  });

  // -- Shockwave Reactor: a core at the centre throws a ring on every kick; the composite bends the picture where
  //    the newest ring passes and pulls the three bands apart, snares strike a crown of short bolts out of the core.
  const reactorComp = (C) => `shader_body {
  float m = ${SHORT};
  vec2 p = (uv - 0.5) * aspect.xy;
  p += q10 * q10 * 0.004 * vec2(sin(time * 83.0), cos(time * 71.0));
  float r = length(p);
  float an = atan(p.y, p.x);
  if (q7 > 1.5) {
    float s = 6.2831853 / q7;
    an = abs(mod(an + 0.5 * s, s) - 0.5 * s);
  }
  float ring = 0.05 + 0.75 * q11;
  float w = exp(-pow((r / m - ring) / 0.035, 2.0)) * max(0.0, 1.0 - 1.2 * q11);
  r *= 1.0 - 0.1 * w;
  float ca = 0.01 + 0.035 * q10;
  vec2 dir = vec2(cos(an), sin(an)) * aspect.zw;
  vec2 k = dir * r + 0.5;
  vec3 ch = vec3(texture(sampler_main, dir * r * (1.0 - ca) + 0.5).x, texture(sampler_main, k).y, texture(sampler_main, dir * r * (1.0 + ca) + 0.5).z);
  ch += ${BLUR('k')} * 1.3;
  ch.x += 0.6 * w;
  float rn = r / m;
  ${tail(C, 'rn * 1.8', 'rn * 1.5')}
}`;
  // The discharges (green): a crown of eight short bolts around the core, four per wave (k = 0, 1), struck anew by
  // every snare - q14 is that strike's random turn, and each bolt takes its length and lean from it. One wave is one
  // line, so it runs out along a bolt and back the same way, then along a ring round the core to the next bolt of
  // its four - a full turn, so the core is always closed in. (Straight strokes from bolt to bolt left one side open,
  // 1.12.8. Two long arms at two random angles, as before 1.12.3, looked lopsided.)
  const arc = (k) => wave({
    ch: 'g', base: { samples: 256, smoothing: 0 },
    frame: 'a.a = Math.min(1, 0.04 * a.q27 + 0.75 * a.q15 * a.q15);',
    point: [
      // u: 0 .. 0.8 out along the bolt and back (v = how far out), 0.8 .. 1 along the ring to the next bolt (e)
      `a.sg = Math.min(3, Math.floor(a.sample * 4)); a.u = a.sample * 4 - a.sg; a.j = a.sg * 2 + ${k}; a.jn = (a.j + 2) % 8;`,
      'a.v = a.u < 0.8 ? 1 - Math.abs(2.5 * a.u - 1) : 0; a.e = a.u < 0.8 ? 0 : (a.u - 0.8) * 5;',
      hash('a.j * 17.3 + a.q14 * 5.1', 'a.hl'), hash('a.j * 29.7 + a.q14 * 3.3', 'a.ha', 78.233), hash('a.jn * 29.7 + a.q14 * 3.3', 'a.hn', 78.233),
      hash('Math.floor(a.v * 9) + a.j * 31 + a.q14 * 11', 'a.jt'),
      'a.rr = 0.045 + (0.07 + 0.16 * a.hl) * (0.4 + 0.6 * Math.min(1, a.q15 * 1.5)) * a.v;',
      `a.th = a.q14 + a.j * ${TAU} / 8 + 0.4 * (a.ha - 0.5) + a.e * (${TAU} / 4 + 0.4 * (a.hn - a.ha)) + 0.16 * (a.jt - 0.5) * (0.3 + a.v) * Math.min(1, a.v * 8);`,
      'a.x = 0.5 + a.rr * Math.cos(a.th) * a.q32; a.y = 0.5 + a.rr * Math.sin(a.th) * a.q32;',
    ].join('\n'),
  });

  // -- Prism Lattice: the feedback picture is not shown itself; a lattice of cubes samples it. Each cube shows the
  //    three bands on its three faces (top = highs, left = mids, right = low end) and grows with what it shows.
  const latticeComp = (C) => `vec4 hexCell(vec2 p) {
  vec2 s = vec2(1.0, 1.7320508);
  vec4 hc = floor(vec4(p, p - vec2(0.5, 1.0)) / s.xyxy) + 0.5;
  vec4 h = vec4(p - hc.xy * s, p - (hc.zw + 0.5) * s);
  return dot(h.xy, h.xy) < dot(h.zw, h.zw) ? vec4(h.xy, hc.xy) : vec4(h.zw, hc.zw + 0.5);
}
shader_body {
  float m = ${SHORT};
  vec2 ps = (uv - 0.5) * aspect.xy / m;
  float ca = cos(q12), sa = sin(q12);
  vec2 hp = mat2(ca, -sa, sa, ca) * ps * q7;
  vec4 hx = hexCell(hp);
  vec2 l = hx.xy;
  vec2 cp = mat2(ca, sa, -sa, ca) * ((hp - l) / q7);
  vec2 k = cp * m * aspect.zw + 0.5;
  vec3 src = ${BLUR('k')} * 2.2 + texture(sampler_main, k).xyz * 0.5;
  float e = 1.0 - exp(-max(src.x, max(src.y, src.z)) * 2.4);
  float hd = max(abs(l.x), dot(abs(l), vec2(0.5, 0.8660254)));
  float size = 0.5 * (0.5 + 0.44 * e + 0.05 * q10);
  float aa = q7 * 1.5 / min(texsize.x, texsize.y);
  float mask = smoothstep(size, size - aa - 0.004, hd);
  float fa = mod(atan(l.y, l.x) + 6.2831853 - 0.5235988, 6.2831853);
  float face = floor(fa / 2.0943951);
  vec3 wgt = face < 0.5 ? vec3(0.3, 0.35, 1.0) : (face < 1.5 ? vec3(0.3, 1.0, 0.3) : vec3(1.0, 0.25, 0.2));
  float shade = face < 0.5 ? 1.0 : (face < 1.5 ? 0.72 : 0.5);
  float seam = smoothstep(0.0, aa * 2.0 + 0.02, min(mod(fa, 2.0943951), 2.0943951 - mod(fa, 2.0943951)) * length(l));
  vec3 ch = src * wgt * shade * mask * (0.55 + 0.45 * seam) * 1.6;
  float rn = length(ps);
  ${tail(C, 'rn * 1.8', 'rn * 1.4', 'col += ' + C('white') + ' * 0.1 * q10 * mask * step(face, 0.5) * e;')}
}`;

  // -- Silk Currents: no zoom at all. The feedback carries the picture along a slow, swirling flow (the curl of a
  //    few sine waves, so nothing piles up), which the music speeds up; soft emitters and two thin threads feed it.
  const SILK_WARP = `float silkPsi(vec2 p, float t) {
  return sin(p.x * 3.1 + t * 0.23) * cos(p.y * 2.7 - t * 0.19) + 0.55 * sin(p.x * 5.3 - p.y * 4.1 + t * 0.31) + 0.3 * cos(p.y * 8.7 + p.x * 6.5 - t * 0.41);
}
shader_body {
  float m = ${SHORT};
  vec2 p = (uv_orig - 0.5) * aspect.xy / m;
  float e = 0.01;
  vec2 v = vec2(silkPsi(p + vec2(0.0, e), q12) - silkPsi(p - vec2(0.0, e), q12), silkPsi(p - vec2(e, 0.0), q12) - silkPsi(p + vec2(e, 0.0), q12)) / (2.0 * e);
  vec2 sp = p * 0.9985 - v * q13;
  vec2 src = sp * m * aspect.zw + 0.5;
  vec3 c = mix(texture(sampler_main, src).xyz, ${BLUR('src')}, 0.04) * vec3(q4, q5, q6);
  c *= smoothstep(0.0, 0.03, min(min(src.x, 1.0 - src.x), min(src.y, 1.0 - src.y)));   // nothing is dragged in from the edge
  ret = max(c - 0.0022, 0.0);
}`;
  // a soft blob: full at the centre, nothing at the edge
  const blob = (ch, n, frame) => shape({
    ch, fill: true, base: { sides: 40, num_inst: n, thickoutline: 0, additive: 1 },
    frame: frame + ' a.a2 = 0; a.border_a = 0;',
  });

  // ---- scene families of 1.7.0 ------------------------------------------------------------------------------------
  // Four of them are drawn in the composite alone, like Aurora Veil (no feedback, so every edge is sharp at any
  // size); Helix Engine draws lines in space and lets the feedback glow behind them.
  const BAND3 = 'vec3(1.0 - step(0.5, band), step(0.5, band) * (1.0 - step(1.5, band)), step(1.5, band))';   // band 0/1/2 -> its channel

  // -- Glass Tide: a sheet of water seen from just above. Three points on it (one per band) send out rings; every
  //    onset of a band pushes its rings outward (q11, q14, q17 are their phases). A beam of light stands on each
  //    point, as high as its band is loud.
  const GT_HZ = 0.4, GT_CAM = 0.55;
  const tideComp = (C) => `
float gtRing(vec2 w, vec2 src, float ph) {
  float r = length(w - src);
  float a = r * 7.0 - ph;
  float v = pow(0.5 + 0.5 * sin(a), 18.0);
  return v * exp(-r * 0.2) * clamp(1.3 - fwidth(a) * 0.7, 0.0, 1.0);       // rings finer than the pixels fade out
}
float gtBeam(vec2 p, vec2 src, float hgt, float wide) {
  float x = (p.x - src.x / src.y) / wide;
  float foot = ${GT_CAM.toFixed(2)} / src.y;                                // where it stands on the water
  return exp(-x * x) * step(p.y, foot) * (1.0 - smoothstep(hgt * 0.5, hgt, foot - p.y));
}
shader_body {
  vec2 p = (uv - vec2(0.5, ${GT_HZ.toFixed(2)})) * aspect.xy / ${SHORT};
  p.x += 0.02 * sin(q12 * 0.6);
  vec2 s0 = vec2(-1.5 + 0.3 * sin(q12 * 0.31), 3.6), s1 = vec2(1.9 + 0.3 * sin(q12 * 0.23 + 2.0), 5.2), s2 = vec2(0.3 + 0.4 * sin(q12 * 0.19 + 4.0), 8.0);
  vec3 ch = vec3(0.0);
  if (p.y > 0.003) {
    float t = ${GT_CAM.toFixed(2)} / p.y;
    vec2 w = vec2(p.x * t, t);
    ch = vec3(gtRing(w, s0, q11) * (0.3 + 0.9 * q29 + 0.8 * q10),
              gtRing(w, s1, q14) * (0.3 + 0.9 * q27 + 0.8 * q15),
              gtRing(w, s2, q17) * (0.3 + 1.0 * q28 + 0.8 * q16)) * 2.4 * exp(-t * 0.035);
    // the beams mirrored in the water, broken by the rings
    float wob = 0.012 * sin(t * 9.0 - q11) * (0.3 + q29);
    vec2 m = vec2(p.x + wob, -p.y);
    ch += 0.35 * vec3(gtBeam(m, s0, 0.12 + 0.75 * q29 + 0.25 * q10, 0.02), gtBeam(m, s1, 0.1 + 0.65 * q27 + 0.22 * q15, 0.016), gtBeam(m, s2, 0.08 + 0.55 * q28 + 0.2 * q16, 0.012));
  }
  ch += vec3(gtBeam(p, s0, 0.12 + 0.75 * q29 + 0.25 * q10, 0.014 + 0.012 * q10) * (0.5 + 0.8 * q29 + 0.6 * q10),
             gtBeam(p, s1, 0.1 + 0.65 * q27 + 0.22 * q15, 0.011 + 0.01 * q15) * (0.5 + 0.8 * q27 + 0.6 * q15),
             gtBeam(p, s2, 0.08 + 0.55 * q28 + 0.2 * q16, 0.008 + 0.008 * q16) * (0.5 + 0.9 * q28 + 0.6 * q16));
  float hzg = exp(-abs(p.y) * 26.0);
  // stars above the water, twinkling with the hats
  vec2 sg = uv * aspect.xy * 40.0;
  float sh = fract(sin(dot(floor(sg), vec2(12.9898, 78.233))) * 43758.5453);
  vec2 sp = fract(sg) - 0.5 - (vec2(fract(sh * 7.3), fract(sh * 13.7)) - 0.5) * 0.7;
  float star = step(p.y, 0.0) * step(0.82, sh) * smoothstep(0.1, 0.0, length(sp)) * (0.25 + 0.3 * q28 + 0.8 * q16 * fract(sh * 31.0));
  ${tail(C, '0.5 - p.y * 1.5', '0.45 - p.y * 0.6', 'col += ' + C('night') + ' * 0.8 * hzg + ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(0.5)), 0.0, 1.0));')}
}`;

  // -- Ember Drift: sparks rise in seven layers, the near ones large and fast, the far ones small and slow. Every
  //    spark belongs to one band: it swells with that band and flares on its onset; the louder the music, the
  //    faster they rise (q13) and the longer their streaks (q31).
  const emberComp = (C) => `
float edHash(vec2 c, float k) { return fract(sin(dot(c, vec2(12.9898, 78.233)) + k * 37.7) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 7; i++) {
    float L = float(i);
    float n = 3.5 + L * 2.4;
    float sp = 1.7 / (1.0 + L * 0.55);
    vec2 g = p * n + vec2(L * 17.3 + 0.3 * sin(q12 * 0.8 + L), mod(q13 * sp, 64.0) * n * 0.22 + L * 9.1);
    vec2 c = floor(g);
    vec2 f = fract(g) - 0.5;
    float h = edHash(mod(c, 64.0), L);
    float band = floor(h * 3.0);
    float lvl = band < 0.5 ? q29 : (band < 1.5 ? q27 : q28);
    float env = band < 0.5 ? q10 : (band < 1.5 ? q15 : q16);
    vec2 o = (vec2(fract(h * 7.31), fract(h * 13.7)) - 0.5) * 0.3;
    o.x += 0.1 * sin(q12 * 2.0 + h * 40.0);
    float rad = min(0.19, (0.075 + 0.08 * fract(h * 3.7)) * (0.75 + 0.7 * lvl + 0.9 * env));
    vec2 d = f - o;
    d.y /= 1.0 + 1.1 * q31;
    float dl = length(d);
    float sparkv = (smoothstep(rad, rad * 0.3, dl) + 0.3 * exp(-dl * dl / (rad * rad * 2.5)) * smoothstep(0.5, 0.3, dl)) * step(0.4 + 0.035 * L, fract(h * 5.3));
    float tw = 0.6 + 0.4 * sin(q12 * 6.0 + h * 90.0);
    ch += sparkv * tw * (1.0 - L * 0.085) * (0.35 + 0.7 * lvl + 0.9 * env) * ${BAND3};
  }
  // the glow they rise from
  float glow = exp(-(1.0 - uv.y) * 4.5) * (0.22 + 0.8 * q29 + 0.6 * q10);
  ch += vec3(glow, glow * 0.4, 0.0);
  ${tail(C, 'uv.y * 1.2', '0.25 + uv.y * 0.5')}
}`;

  // -- Helix Engine: three strands (one per band) wind around an axis that yaws and rolls slowly; rungs between two
  //    of them light with the waveform, beads run along. The points are placed in space and projected; the
  //    feedback pushes what was drawn outward, as a glow.
  // a point of strand `k` at `s` (0..1 along the axis): sets a.hx, a.hy (from the centre, shorter side = 1) and
  // a.hp (how near: > 1 in front)
  const helix3 = (sv, k) => [
    `a.ang = (${sv}) * ${TAU} * 2.5 + a.q12 + (${k}) * 2.0944;`,
    `a.ax = ((${sv}) - 0.5) * 2.3;`,
    `a.hr = 0.19 * (1 + 0.55 * a.q10) * (1 + 0.25 * Math.sin((${sv}) * 9 - a.q12 * 0.7));`,
    'a.y3 = a.hr * Math.cos(a.ang); a.z3 = a.hr * Math.sin(a.ang);',
    'a.X = a.ax * Math.cos(a.q14) - a.z3 * Math.sin(a.q14); a.Z = a.ax * Math.sin(a.q14) + a.z3 * Math.cos(a.q14);',
    'a.hp = 1.5 / (1.5 + a.Z);',
    'a.px = a.X * a.hp * 0.5; a.py = a.y3 * a.hp;',
    'a.hx = a.px * Math.cos(a.q11) - a.py * Math.sin(a.q11); a.hy = a.px * Math.sin(a.q11) + a.py * Math.cos(a.q11);',
  ].join('\n');
  const strand = (ch, k, level) => wave({
    ch, base: { samples: 512, smoothing: 0.5 },
    frame: 'a.a = 1;',
    point: [
      helix3('a.sample', k),
      'a.hx += 0.02 * a.value1 * a.hp;',
      `a.a = Math.min(1, (${level}) * Math.min(1, 0.25 + 0.5 * a.hp));`,
      'a.x = 0.5 + a.hx * a.q32; a.y = 0.5 + a.hy * a.q32;',
    ].join('\n'),
  });
  const HELIX_WARP = `shader_body {
  vec2 src = 0.5 + (uv_orig - 0.5) * (0.99 - 0.014 * q10);
  vec3 c = mix(texture(sampler_main, src).xyz, ${BLUR('src')}, 0.25) * vec3(q4, q5, q6);
  ret = max(c - 0.0022, 0.0);
}`;
  const helixComp = (C) => `shader_body {
  vec3 ch = texture(sampler_main, uv).xyz * 1.2 + ${BLUR('uv')} * 0.8;
  float rr = length((uv - 0.5) * aspect.xy / ${SHORT});
  ${tail(C, 'rr * 1.6', '0.5 - rr * 0.6')}
}`;

  // -- Block Tide: a field of square columns under a low flight (q13 is the way flown). Every column belongs to one
  //    band and stands as high as that band is loud; a wave (q12) runs through the field and each onset lifts its
  //    columns along it. The line of sight is walked from cell to cell until it meets a wall or a roof.
  const blockComp = (C) => `
// x: height of the column in this cell, y: its band (0, 1, 2)
vec2 btCol(vec2 c) {
  float h = fract(sin(dot(vec2(c.x, mod(c.y, 256.0)), vec2(127.1, 311.7))) * 43758.5453);
  float band = floor(h * 3.0);
  float lvl = band < 0.5 ? q29 : (band < 1.5 ? q27 : q28);
  float env = band < 0.5 ? q10 : (band < 1.5 ? q15 : q16);
  float h2 = fract(h * 17.3);
  float wv = 0.5 + 0.5 * sin(c.x * 0.7 + c.y * 0.515418 - q12);
  return vec2(0.06 + (0.2 + 1.5 * lvl) * (0.25 + 0.75 * h2) * (0.45 + 0.55 * wv) + 0.8 * env * h2 * wv, band);
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  vec3 ro = vec3(0.5 + 1.2 * sin(q12 * 0.11), 2.7, q13);
  vec3 rd = normalize(vec3(p.x * 1.15 + 1e-4, -p.y * 1.15 - 0.42, 1.0));
  vec3 ch = vec3(0.0);
  float sky = 1.0;
  if (rd.y < -0.01) {
    vec2 cell = floor(ro.xz);
    vec2 stp = sign(rd.xz);
    vec2 tD = abs(1.0 / rd.xz);
    vec2 tM = (cell + max(stp, 0.0) - ro.xz) / rd.xz;
    float t0 = 0.0;
    for (int i = 0; i < 64; i++) {
      vec2 col = btCol(cell);
      float t1 = min(tM.x, tM.y);
      float y0 = ro.y + rd.y * t0, y1 = ro.y + rd.y * t1;
      float th = -1.0, shade = 0.0;
      if (y0 <= col.x && i > 0) {                                  // a wall
        th = t0;
        float yn = y0 / col.x;
        shade = 0.12 + 0.3 * yn * yn + 0.9 * smoothstep(0.035, 0.0, col.x - y0);
      } else if (y1 <= col.x) {                                    // the roof
        th = (col.x - ro.y) / rd.y;
        vec2 f = abs(fract(ro.xz + rd.xz * th) - 0.5);
        shade = 0.55 + 0.9 * smoothstep(0.4, 0.46, max(f.x, f.y));
      }
      if (th >= 0.0) {
        float band = col.y;
        float lvl = band < 0.5 ? q29 : (band < 1.5 ? q27 : q28);
        float env = band < 0.5 ? q10 : (band < 1.5 ? q15 : q16);
        ch = shade * (0.45 + 0.6 * lvl + 0.7 * env) * exp(-th * 0.055) * ${BAND3};
        sky = 0.0;
        break;
      }
      if (tM.x < tM.y) { t0 = tM.x; tM.x += tD.x; cell.x += stp.x; } else { t0 = tM.y; tM.y += tD.y; cell.y += stp.y; }
    }
  }
  float hzg = exp(-abs(rd.y + 0.02) * 14.0);
  ${tail(C, '0.4 - p.y', '0.4 - p.y * 0.5', 'col += (' + C('night') + ' * 0.9 + ' + C('amber') + ' * 0.25 * q8) * hzg * (0.4 + 0.6 * sky);')}
}`;

  // -- Ink Bloom: three inks in water. A noise field is bent by itself twice (q12 is its time, pushed on by every
  //    kick); the low ink fills the wide shapes, the mid one the places where the bending is strongest, and the
  //    high one draws thin veins along one level of the field. The kick opens the whole picture a little.
  const inkComp = (C) => `
float ibHash(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
float ibNoise(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(ibHash(i), ibHash(i + vec2(1.0, 0.0)), f.x), mix(ibHash(i + vec2(0.0, 1.0)), ibHash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float ibFbm(vec2 x) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * ibNoise(x); x = x * 2.03 + vec2(13.1, 7.7); a *= 0.5; }
  return v;
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT} * (2.4 - 0.16 * q10);
  float t = q12;
  vec2 w1 = vec2(ibFbm(p + vec2(0.0, t * 0.6)), ibFbm(p + vec2(5.2, -t * 0.5)));
  vec2 w2 = vec2(ibFbm(p * 1.2 + 3.0 * w1 + vec2(1.7, 9.2) + 0.35 * t), ibFbm(p * 1.2 + 3.0 * w1 + vec2(8.3, 2.8) - 0.3 * t));
  float f = ibFbm(p + (3.2 + 0.9 * q15) * w2);
  float vein = 1.0 - smoothstep(0.0, 0.012 + 0.012 * q16, abs(f - 0.47));
  float vein2 = 1.0 - smoothstep(0.0, 0.008, abs(f - 0.6));
  vec3 ch = vec3(smoothstep(0.46, 0.8, f) * (0.3 + 0.7 * q29 + 0.45 * q10),
                 smoothstep(0.78, 1.25, length(w2) * 1.3) * (0.22 + 0.7 * q27 + 0.5 * q15),
                 (vein + 0.6 * vein2) * (0.3 + 1.0 * q28 + 0.8 * q16));
  ${tail(C, 'w1.x * 1.6 - 0.3', '0.2 + f * 0.6')}
}`;

  // ---- scene families of 1.8.0 ------------------------------------------------------------------------------------
  // All five are drawn in the composite alone (no feedback). The onsets are counted per band (q11, q14, q17 in Arc
  // Storm and Mosaic Glass), so that a hit can pick something new: another path for a discharge, other panes.
  const BAND_LVL = 'float lvl = band < 0.5 ? q29 : (band < 1.5 ? q27 : q28);\n    float env = band < 0.5 ? q10 : (band < 1.5 ? q15 : q16);';
  const STARS = (where, out) => `vec2 sg = uv * aspect.xy * 40.0;
  float sh = fract(sin(dot(floor(sg), vec2(12.9898, 78.233))) * 43758.5453);
  vec2 sp = fract(sg) - 0.5 - (vec2(fract(sh * 7.3), fract(sh * 13.7)) - 0.5) * 0.7;
  float ${out} = (${where}) * step(0.84, sh) * smoothstep(0.1, 0.0, length(sp)) * (0.22 + 0.3 * q28 + 0.8 * q16 * fract(sh * 31.0));`;

  // -- Arc Storm: three electrodes turn around the centre; a discharge burns between each pair (one per band), and
  //    every onset of a band gives its discharge a new path and throws one more outward from its electrode.
  const arcComp = (C) => `
float asH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
float asN(float x) { float i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f); return mix(asH(i), asH(i + 1.0), f) - 0.5; }
// a discharge from a to b: seed picks its path, amp is how far it strays, wide its core
float asArc(vec2 p, vec2 a, vec2 b, float seed, float amp, float wide) {
  vec2 ab = b - a;
  float len = length(ab);
  vec2 dir = ab / len;
  vec2 pa = p - a;
  float s = dot(pa, dir) / len;
  float d = dot(pa, vec2(-dir.y, dir.x));
  float sc = clamp(s, 0.0, 1.0);
  float n = (asN(sc * 5.0 * len + 2.0 + seed * 13.7) + 0.5 * asN(sc * 13.0 * len + seed * 31.3) + 0.22 * asN(sc * 33.0 * len - seed * 7.1)) * amp * sin(sc * 3.14159);
  float dd = abs(d - n);
  return step(0.0, s) * step(s, 1.0) * (smoothstep(wide, wide * 0.25, dd) + 0.4 * exp(-dd * dd / (wide * wide * 60.0)));
}
float asNode(vec2 p, vec2 e, float hit) { vec2 d = p - e; return 0.0005 * (1.0 + 2.0 * hit) / (dot(d, d) + 0.0005); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float a0 = q12 * 0.5;
  float er = 0.33 + 0.03 * q10;
  vec2 e0 = er * vec2(cos(a0), sin(a0)), e1 = er * vec2(cos(a0 + 2.0944), sin(a0 + 2.0944)), e2 = er * vec2(cos(a0 + 4.1888), sin(a0 + 4.1888));
  float fl = 0.03 * sin(q12 * 9.0);                                        // a slow crawl between the hits
  float o0 = a0 + (asH(q11 * 1.7 + 0.3) - 0.5) * 2.6, o1 = a0 + 2.0944 + (asH(q14 * 1.3 + 5.1) - 0.5) * 2.6, o2 = a0 + 4.1888 + (asH(q17 * 1.9 + 9.7) - 0.5) * 2.6;
  vec3 ch = vec3(0.0);
  ch.r = (asArc(p, e0, e1, q11 + fl, 0.06 + 0.09 * q29 + 0.1 * q10, 0.005 + 0.005 * q10) + 0.5 * asArc(p, e0, e1, q11 + 0.5 - fl, 0.12 + 0.1 * q29, 0.0028)) * (0.3 + 0.9 * q29 + 0.8 * q10)
       + asArc(p, e0, 1.3 * vec2(cos(o0), sin(o0)), q11 + 0.25, 0.16, 0.004) * q10 * 1.5 + asNode(p, e0, q10);
  ch.g = (asArc(p, e1, e2, q14 + fl, 0.06 + 0.09 * q27 + 0.1 * q15, 0.0045 + 0.005 * q15) + 0.5 * asArc(p, e1, e2, q14 + 0.5 - fl, 0.12 + 0.1 * q27, 0.0026)) * (0.3 + 0.9 * q27 + 0.8 * q15)
       + asArc(p, e1, 1.3 * vec2(cos(o1), sin(o1)), q14 + 0.25, 0.16, 0.0036) * q15 * 1.5 + asNode(p, e1, q15);
  ch.b = (asArc(p, e2, e0, q17 + fl, 0.05 + 0.09 * q28 + 0.08 * q16, 0.004 + 0.004 * q16) + 0.5 * asArc(p, e2, e0, q17 + 0.5 - fl, 0.11 + 0.1 * q28, 0.0024)) * (0.3 + 1.0 * q28 + 0.8 * q16)
       + asArc(p, e2, 1.3 * vec2(cos(o2), sin(o2)), q17 + 0.25, 0.14, 0.0032) * q16 * 1.5 + asNode(p, e2, q16);
  float rr = length(p);
  ${tail(C, 'rr * 1.4', '0.5 - rr * 0.5')}
}`;

  // -- Orbit Garden: nine orbits around a sun, seen from above at a slant. Three bodies per band; each draws a
  //    trail along its orbit and is pushed on by the onsets of its band (q11, q14, q17 are the three phases).
  const orbitComp = (C) => {
    const body = `float band = mod(k, 3.0);
    ${BAND_LVL}
    float rk = 0.35 + 0.22 * k;
    float phi = (band < 0.5 ? q11 : (band < 1.5 ? q14 : q17)) * (1.6 / (1.0 + 0.45 * k)) + k * 2.4;`;
    return `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float cr = cos(0.14), sr = sin(0.14);
  p = vec2(p.x * cr - p.y * sr, p.x * sr + p.y * cr);
  float tilt = 0.44 + 0.1 * sin(q12 * 0.6);
  vec3 ro = 3.9 * vec3(0.0, sin(tilt), -cos(tilt));
  vec3 fw3 = -normalize(ro);
  vec3 up = vec3(0.0, cos(tilt), sin(tilt));
  vec3 rd = normalize(fw3 + vec3(p.x, 0.0, 0.0) - p.y * up);
  vec3 ch = vec3(0.0);
  float tp = -ro.y / min(rd.y, -0.001);
  vec2 w = ro.xz + rd.xz * tp;
  float orad = length(w), th = atan(w.y, w.x);
  float fwr = fwidth(orad);
  {
    float k = clamp(floor((orad - 0.35) / 0.22 + 0.5), 0.0, 8.0);
    ${body}
    float da = mod(phi - th, ${TAU});
    float wd = 0.004 + 0.006 * lvl + 0.007 * env;
    float line = (1.0 - smoothstep(wd, wd + fwr, abs(orad - rk))) * clamp(1.4 - fwr * 30.0, 0.0, 1.0) * step(rd.y, -0.001);
    ch = line * (0.1 + (0.5 + 1.0 * lvl + 0.8 * env) * exp(-da * (1.2 - 0.6 * min(1.0, lvl)))) * ${BAND3};
  }
  for (int i = 0; i < 9; i++) {
    float k = float(i);
    ${body}
    vec3 v = vec3(rk * cos(phi), 0.0, rk * sin(phi)) - ro;
    float z = dot(v, fw3);
    vec2 s = vec2(v.x, -dot(v, up)) / z;
    float size = (0.05 + 0.03 * fract(k * 0.618) + 0.045 * lvl + 0.05 * env) / z;
    float d = length(p - s);
    ch += (smoothstep(size, size * 0.6, d) + 0.5 * exp(-d * d / (size * size * 5.0))) * (0.5 + 0.8 * lvl + 0.9 * env) * ${BAND3};
  }
  float d0 = dot(p, p);
  float sun = exp(-d0 / (0.0016 * (1.0 + 1.2 * q10))) * (0.7 + 0.8 * q29 + 0.8 * q10) + 0.0012 * (0.5 + q29 + q10) / (d0 + 0.004);
  ch += vec3(1.0, 0.75, 0.3) * sun;
  ${STARS('1.0', 'star')}
  ${tail(C, 'orad * 0.45', '0.45 - p.y * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;
  };

  // -- Mosaic Glass: panes of glass between dark leads, slowly shifting. Every pane belongs to one band and is lit
  //    by it, with a slant of its own; a wave of light runs across, and every onset lights other panes of its band.
  const mosaicComp = (C) => {
    const site = `vec2 h = mgH(n + g);
      vec2 r = g + 0.5 + 0.38 * sin(q12 * 1.5 + 6.2831 * h) - f;`;
    return `
vec2 mgH(vec2 c) { return fract(sin(vec2(dot(c, vec2(127.1, 311.7)), dot(c, vec2(269.5, 183.3)))) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ca = cos(q13), sa = sin(q13);
  vec2 x = vec2(p.x * ca - p.y * sa, p.x * sa + p.y * ca) * (5.0 - 0.3 * q10) + vec2(q12 * 0.3, 0.0);
  vec2 n = floor(x), f = fract(x);
  vec2 mg = vec2(0.0), mr = vec2(0.0);
  float md = 8.0;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 g = vec2(float(i), float(j));
      ${site}
      float d = dot(r, r);
      if (d < md) { md = d; mr = r; mg = g; }
    }
  }
  float ed = 8.0;                                                           // distance to the nearest lead
  for (int j = -2; j <= 2; j++) {
    for (int i = -2; i <= 2; i++) {
      vec2 g = mg + vec2(float(i), float(j));
      ${site}
      vec2 dr = r - mr;
      if (dot(dr, dr) > 0.00001) ed = min(ed, dot(0.5 * (mr + r), normalize(dr)));
    }
  }
  vec2 id = n + mg;
  vec2 hc = mgH(id);
  float band = floor(hc.x * 3.0);
  ${BAND_LVL}
  float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  float flare = env * step(0.5, fract(hc.y * 7.0 + cnt * 0.381));
  float ta = hc.y * 6.2831;
  float fac = clamp(0.65 + 0.9 * dot(-mr, vec2(cos(ta), sin(ta))), 0.15, 1.5);
  float sweep = 0.5 + 0.5 * sin(dot(id, vec2(0.8, 0.5)) - q12 * 5.0);
  float lead = smoothstep(0.02, 0.045, ed);
  float bevel = smoothstep(0.13, 0.05, ed) * lead;
  float lit = lead * (fac * (0.1 + 0.8 * lvl * (0.35 + 0.65 * sweep) + 1.1 * flare) + bevel * (0.2 + 0.5 * lvl + 0.8 * flare));
  vec3 ch = lit * ${BAND3};
  ${tail(C, 'hc.y', '0.25 + 0.4 * hc.x')}
}`;
  };

  // -- Mercury Pool: nine drops (three per band) drift and melt into each other. Each swells with its band and its
  //    onsets; where they merge the colours mix by their shares. They are lit like rounded bodies, and level lines
  //    run outward around them (q13), pushed on by the kick.
  const mercuryComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float ay = aspect.y / ${SHORT};
  vec3 fb = vec3(0.0);
  vec2 gr = vec2(0.0);
  for (int i = 0; i < 9; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float h = fract(k * 0.618 + 0.1);
    vec2 c = vec2(0.4 * ax * sin(q12 * (0.5 + 0.37 * h) + k * 2.1), 0.36 * ay * sin(q12 * (0.43 + 0.29 * fract(h * 5.3)) + k * 1.3));
    float rr = (0.075 + 0.035 * h) * (0.75 + 0.6 * lvl + 0.5 * env);
    vec2 d = p - c;
    float d2 = dot(d, d) + 1e-5;
    float v = rr * rr / d2;
    fb += v * ${BAND3};
    gr -= 2.0 * v / d2 * d;
  }
  float F = fb.x + fb.y + fb.z;
  float gl = length(gr) + 1e-4;
  float dist = (F - 1.0) / gl;                                              // > 0 inside: about the way to the edge
  float inside = smoothstep(0.0, 0.003, dist);
  float sl = 1.0 - smoothstep(0.0, 0.07, dist);                             // steep at the edge, flat in the middle
  vec3 nrm = normalize(vec3(-gr / gl * sl, 1.0 - 0.85 * sl));
  vec3 lgt = normalize(vec3(-0.5, -0.6, 0.62));
  float diff = max(dot(nrm, lgt), 0.0);
  float spec = pow(max(dot(nrm, normalize(lgt + vec3(0.0, 0.0, 1.0))), 0.0), 48.0);
  float rim = 1.0 - smoothstep(0.0, 0.01, abs(dist));
  vec3 share = fb * fb;
  share /= max(share.x + share.y + share.z, 1e-6);                          // the strongest band owns the spot
  vec3 lv = vec3(0.4 + 0.9 * q29 + 0.6 * q10, 0.4 + 0.9 * q27 + 0.6 * q15, 0.4 + 1.0 * q28 + 0.6 * q16);
  vec3 ch = share * lv * (inside * (0.1 + 0.5 * diff) + 0.8 * rim + (1.0 - inside) * 0.3 * smoothstep(0.25, 1.0, F)) + vec3(0.3) * spec * inside;
  float a = log2(max(F, 1e-4)) * 1.6 + q13;
  float fa = fwidth(a);
  float lines = (1.0 - smoothstep(0.02, 0.02 + fa, abs(fract(a) - 0.5))) * clamp(1.4 - fa * 2.5, 0.0, 1.0) * (1.0 - inside) * smoothstep(0.02, 0.12, F);
  ch.b += lines * (0.1 + 0.45 * q28 + 0.5 * q16);
  ch.r += lines * 0.25 * q10;
  ${tail(C, 'share.y + 0.3', '0.3 + 0.3 * F')}
}`;

  // -- Wire Globe: a globe of latitude and longitude lines, turning. A band of light runs from pole to pole with the
  //    kick (q11) and one around the globe with the snare (q14); the knots where lines cross sparkle with the hats
  //    (q17 counts them). Three rings, one per band, lie around it.
  const globeComp = (C) => `
float wgLine(float a, float w) {
  float fa = fwidth(a);
  return (1.0 - smoothstep(w, w + fa, abs(fract(a + 0.5) - 0.5))) * clamp(1.4 - fa * 2.2, 0.0, 1.0);
}
// what a point of the unit sphere shows: x the latitude lines, y the longitude lines, z the knots
vec3 wgFace(vec3 n) {
  float ct = cos(0.45), st = sin(0.45);
  n = vec3(n.x, n.y * ct - n.z * st, n.y * st + n.z * ct);
  float cy = cos(q12), sy = sin(q12);
  n = vec3(n.x * cy + n.z * sy, n.y, n.z * cy - n.x * sy);
  float lat = asin(clamp(n.y, -1.0, 1.0)), lon = atan(n.z, n.x);
  float a = lat * 3.8197, b = lon * 3.8197 + 0.5;
  float la = wgLine(a, 0.045), lo = wgLine(b, 0.045) * smoothstep(1.5, 1.3, abs(lat));
  float pl = exp(-pow(lat - 1.5 * sin(q11), 2.0) * 26.0);
  float pm = exp(-pow(sin(0.5 * (lon - q14)), 2.0) * 34.0);
  float hk = fract(sin(dot(floor(vec2(a, b) + 0.5), vec2(12.9898, 78.233))) * 43758.5453);
  float knot = (1.0 - smoothstep(0.06, 0.16, length(vec2(fract(a + 0.5) - 0.5, (fract(b + 0.5) - 0.5) * cos(lat))))) * clamp(1.4 - fwidth(a) * 2.2, 0.0, 1.0);
  return vec3(la * (0.22 + 0.6 * q29 + 1.3 * pl * (0.4 + q10)), lo * (0.2 + 0.6 * q27 + 1.3 * pm * (0.4 + q15)),
              knot * (0.25 + 0.7 * q28 + 2.2 * q16 * step(0.55, fract(hk + q17 * 0.381))));
}
// a ring around the centre in the plane with normal m, seen along z: x = the line, y = 1 where it is in front
vec2 wgRing(vec2 q, vec3 m, float size, float w) {
  float z = -(m.x * q.x + m.y * q.y) / m.z;
  float r = length(vec3(q, z));
  float fr = fwidth(r);
  return vec2((1.0 - smoothstep(w, w + fr, abs(r - size))) * clamp(1.4 - fr * 40.0, 0.0, 1.0), step(z, 0.0));
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  vec2 q = vec2(p.x, -p.y);
  float R = 0.3 * (1.0 + 0.1 * q10);
  float r2 = dot(q, q);
  float on = 1.0 - smoothstep(R * R * 0.985, R * R, r2);
  float z = sqrt(max(R * R - r2, 0.0));
  vec3 ch = on * (wgFace(vec3(q, -z) / R) + 0.3 * wgFace(vec3(q, z) / R));
  ch.r += exp(-r2 / (R * R * 0.3)) * (0.1 + 0.45 * q29 + 0.5 * q10);
  float limb = 1.0 - smoothstep(0.0, 0.004, abs(sqrt(r2) - R));
  ch += vec3(0.25, 0.25, 0.4) * limb;
  float sang = atan(q.y, q.x);
  vec2 g0 = wgRing(q, normalize(vec3(0.1 * sin(q12 * 0.4), 1.0, 0.27)), 0.74, 0.004 + 0.005 * q10);
  vec2 g1 = wgRing(q, normalize(vec3(0.3 * sin(q12 * 0.3), 1.0, 0.5)), 0.45, 0.0035 + 0.004 * q15);
  vec2 g2 = wgRing(q, normalize(vec3(1.0, 0.35 * cos(q12 * 0.23), 0.5)), 0.4, 0.003 + 0.004 * q16);
  float hid = 1.0 - 0.85 * on;                                              // the part of a ring behind the globe
  ch.r += g0.x * mix(hid, 1.0, g0.y) * (0.3 + 0.8 * q29 + 0.8 * q10) * (0.5 + 0.5 * exp(-pow(sin(0.5 * (sang - q11)), 2.0) * 10.0));
  ch.g += g1.x * mix(hid, 1.0, g1.y) * (0.3 + 0.8 * q27 + 0.8 * q15) * (0.4 + 0.9 * exp(-pow(sin(0.5 * (sang + q14)), 2.0) * 14.0));
  ch.b += g2.x * mix(hid, 1.0, g2.y) * (0.3 + 0.9 * q28 + 0.8 * q16) * (0.4 + 0.9 * exp(-pow(sin(0.5 * (sang - q12 * 3.0)), 2.0) * 14.0));
  ${STARS('1.0 - on', 'star')}
  float rr = sqrt(r2);
  ${tail(C, 'rr * 1.3', '0.5 - rr * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // ---- scene families of 1.9.0 ------------------------------------------------------------------------------------
  // The first six; the many others of 1.9.0 follow below them, grouped by theme (f01 .. f10).
  const BAND_CNT = 'float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);';

  // -- Clockwork Rings: thirteen rings of segments, turning against each other. Every onset of a band turns its
  //    rings on by one segment (q11, q14, q17: the eased counts); the louder a band, the more of its segments light.
  const clockComp = (C) => `
float ckH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float r = length(p), th = atan(p.y, p.x);
  float kf = (r - 0.07) / 0.065;
  float k = floor(kf), fr = fract(kf);
  vec3 ch = vec3(0.0);
  if (k >= 0.0 && k < 13.0) {
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float g = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
    float nseg = 6.0 + 2.0 * k;
    float a = th * nseg / ${TAU} + (mod(k, 2.0) < 0.5 ? 1.0 : -1.0) * (g + q12 * (0.4 + 0.1 * k));
    float sid = mod(floor(a), nseg), fa = fract(a);
    float arc = ${TAU} * r / nseg;                                            // the length of a segment
    float ea = min(fa, 1.0 - fa) * arc, er = min(fr, 1.0 - fr) * 0.065;     // distance to its borders
    float body = smoothstep(0.004, 0.004 + px, ea) * smoothstep(0.004, 0.004 + px, er);
    float rim = 1.0 - smoothstep(0.008, 0.008 + 2.0 * px, min(ea, er));
    float h = ckH(vec2(k, sid));
    float on = smoothstep(h * 0.9, h * 0.9 + 0.15, 0.12 + lvl);
    float flare = env * step(0.6, fract(h * 5.3 + floor(g + 0.5) * 0.381));
    ch = body * (0.06 + 0.3 * rim * (0.3 + lvl) + on * (0.3 + 0.7 * lvl) + 1.2 * flare) * ${BAND3};
  }
  ch.r += exp(-r * r / (0.0016 * (1.0 + q10))) * (0.5 + q29 + q10);
  ${tail(C, 'r * 1.3', '0.5 - r * 0.5')}
}`;

  // -- Echo Ridges: six ridges behind each other under a moon, drifting past at different speeds (q13). Every
  //    ridge belongs to one band and rises with it; its crest lights on the onsets.
  const ridgeComp = (C) => `
float erH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
float erN(float x) { float i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f); return mix(erH(i), erH(i + 1.0), f); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.y) + 1e-5;
  float md = length(p - vec2(0.0, -0.2));
  float mr = 0.13 * (1.0 + 0.08 * q10);
  vec3 ch = vec3(0.4 + 0.5 * q29 + 0.5 * q10, 0.3 + 0.3 * q27, 0.25) * (1.0 - smoothstep(mr, mr + 2.0 * px, md))
          + vec3(1.0, 0.35, 0.25) * 0.012 * (0.4 + q29 + q10) / (md * md + 0.03);
  float cover = 0.0;
  for (int i = 0; i < 6; i++) {
    float L = float(i);
    float band = mod(L, 3.0);
    ${BAND_LVL}
    float x = p.x * (2.6 - 0.22 * L) + q13 * (0.25 + 0.2 * L) + L * 37.0;
    float n = erN(x) * 0.6 + erN(x * 2.3 + 11.0) * 0.28 + erN(x * 5.7 + 5.0) * 0.12;
    float top = -0.14 + 0.115 * L - (0.09 + 0.03 * L) * (0.45 + 1.2 * lvl + 0.5 * env) * n + 0.005 * env * sin(x * 60.0 + q12 * 20.0);
    float e = p.y - top;
    float inl = smoothstep(0.0, px, e);
    float wd = 0.003 + 0.004 * env + 0.002 * lvl;
    vec3 c = ((1.0 - smoothstep(wd, wd + px, e)) * (0.5 + 0.9 * lvl + 0.8 * env) + exp(-e * 10.0) * (0.1 + 0.3 * lvl)) * ${BAND3};
    ch = mix(ch, c, inl);
    cover = max(cover, inl);
  }
  ${STARS('1.0 - cover', 'star')}
  ${tail(C, '0.5 + p.y', '0.4 - p.y * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Hex Hive: a field of hexagons. Rings of light run outward from the centre with the kick (q11), a wave runs
  //    across with the snare (q14), single cells flash with the hats (q17 counts them); a lit cell grows.
  const hexComp = (C) => `
vec4 hvHex(vec2 p) {
  vec2 s = vec2(1.0, 1.7320508);
  vec4 hc = floor(vec4(p, p - vec2(0.5, 1.0)) / s.xyxy) + 0.5;
  vec4 h = vec4(p - hc.xy * s, p - (hc.zw + 0.5) * s);
  return dot(h.xy, h.xy) < dot(h.zw, h.zw) ? vec4(h.xy, hc.xy) : vec4(h.zw, hc.zw + 0.5);
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = 8.0 * (fwidth(p.x) + 1e-5);
  vec2 g = p * 8.0;
  vec4 hx = hvHex(g);
  vec2 l = abs(hx.xy);
  float d = max(dot(l, vec2(0.5, 0.8660254)), l.x);                          // 0 in the middle of a cell, 0.5 at its edge
  vec2 cw = (g - hx.xy) / 8.0;
  float h = fract(sin(dot(hx.zw, vec2(127.1, 311.7))) * 43758.5453);
  float w1 = pow(0.5 + 0.5 * sin(length(cw) * 10.0 - q11), 6.0);
  float w2 = pow(0.5 + 0.5 * sin(dot(cw, vec2(0.8, 0.6)) * 9.0 + q14), 6.0);
  float w3 = step(0.62, fract(h * 7.0 + q17 * 0.381));
  vec3 lit = vec3(w1 * (0.22 + 0.8 * q29 + 0.9 * q10), w2 * (0.18 + 0.8 * q27 + 0.9 * q15), w3 * (0.1 + 0.6 * q28 + 1.3 * q16));
  float sz = 0.3 + 0.11 * clamp(lit.x + lit.y + lit.z, 0.0, 1.5);
  float face = 1.0 - smoothstep(sz - px, sz, d);
  float rim = face * smoothstep(sz - 0.07, sz - 0.02, d);
  vec3 ch = lit * (face * (0.3 + 0.3 * (1.0 - d / sz)) + 0.6 * rim) + vec3(0.04, 0.04, 0.08) * face;
  float rr = length(p);
  ${tail(C, 'rr * 1.2', '0.45 - rr * 0.4')}
}`;

  // -- Laser Fan: three lamps below the picture (one per band), each with a fan of five beams in haze. The fans
  //    swing on with the onsets of their band (q11, q14, q17) and open with its level.
  const laserComp = (C) => `
float lfBeam(vec2 p, vec2 e, float a, float seed) {
  vec2 dir = vec2(sin(a), -cos(a));
  vec2 pe = p - e;
  float al = dot(pe, dir);
  float dp = abs(pe.x * dir.y - pe.y * dir.x);
  float w = 0.0025 + 0.004 * max(al, 0.0);
  return step(0.0, al) * (smoothstep(w, w * 0.3, dp) + 0.3 * exp(-dp / (w * 5.0))) * exp(-al * 0.8) * (0.7 + 0.3 * sin(al * 13.0 - q12 * 8.0 + seed));
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT}, ay = aspect.y / ${SHORT};
  vec3 ch = vec3(0.0);
  for (int b = 0; b < 3; b++) {
    float band = float(b);
    ${BAND_LVL}
    ${BAND_CNT}
    vec2 e = vec2((band - 1.0) * 0.6 * ax, 0.5 * ay + 0.02);
    float sweep = 0.55 * sin(cnt * 0.7 + band * 2.1) - (band - 1.0) * 0.25;
    float spread = 0.07 + 0.2 * lvl + 0.14 * env;
    float acc = 0.0;
    for (int j = 0; j < 5; j++) {
      float fj = float(j) - 2.0;
      acc += lfBeam(p, e, sweep + fj * spread, fj * 1.7 + band);
    }
    vec2 d = p - e;
    ch += (acc * (0.35 + 0.9 * lvl + 0.8 * env) + 0.002 * (1.0 + 2.0 * env) / (dot(d, d) + 0.002)) * ${BAND3};
  }
  ${tail(C, '0.5 - p.y', '0.3 + p.y * 0.5')}
}`;

  // -- Shard Crown: two rings of crystal shards around a cut stone, turning against each other (q12). Every shard
  //    belongs to one band and is as long as that band is loud; each onset pushes other shards of its band out
  //    (q11, q14, q17 count) and lights their tips. A shard is a blade with two faces, a bright ridge and rim, a
  //    darker foot and a halo; the far ring is bigger, dimmer and soft. (1.12.9: before, the shards were flat
  //    two-tone wedges round a white disc.)
  const shardComp = (C) => `
float scH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
vec3 scRing(vec2 p, float N, float turn, float scale, float px, float soft) {
  float r = length(p), th = atan(p.y, p.x);
  float a = th * N / ${TAU} + turn;
  float id = mod(floor(a), N);
  float f = fract(a) - 0.5;
  float band = mod(id, 3.0);
  ${BAND_LVL}
  ${BAND_CNT}
  float h = scH(id + N * 3.0), h2 = step(0.5, fract(h * 7.0 + cnt * 0.381));
  float len = scale * (0.13 + (0.08 + 0.42 * h) * (0.3 + 1.1 * lvl) + 0.22 * env * h2);
  float r0 = 0.06 * scale;
  float t = (r - r0) / (len - r0);
  float cell = ${TAU} * max(r, 0.01) / N;
  float d = abs(f) * cell;
  // the blade: as wide as its place in the ring allows at the foot, widest at the shoulder, a point at the tip
  float wd = min(0.44 * cell, scale * (0.014 + 0.016 * h) * min(1.0, (1.0 - t) / 0.7));
  float edge = wd - d;
  float aa = px + soft;
  float body = smoothstep(0.0, aa, edge) * smoothstep(0.0, 0.06, t) * step(t, 1.0);
  float face = f > 0.0 ? 1.0 : 0.42;
  float foot = 0.55 + 0.45 * smoothstep(0.12, 0.3, t);
  float ridge = exp(-d / (0.0012 * scale + soft)) * 0.7;
  float rim = (1.0 - smoothstep(0.0, 0.0025 * scale + soft, edge)) * 0.5;
  float sheen = 0.25 * pow(0.5 + 0.5 * sin(t * 9.0 - q12 * 6.0 + h * 40.0), 6.0);
  float tip = exp(-pow((t - 0.97) / 0.06, 2.0)) * (0.3 + 1.6 * env * h2);
  float lit = body * (face * foot * (0.3 + 0.7 * t) + ridge + rim + sheen + tip) * (0.35 + 0.8 * lvl + 0.9 * env * h2);
  float halo = (1.0 - body) * exp(-max(-edge, 0.0) / (0.012 * scale)) * smoothstep(0.0, 0.15, t) * smoothstep(1.15, 0.9, t) * (0.02 + 0.09 * lvl + 0.22 * env * h2);
  return (lit + halo) * ${BAND3};
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float rr = length(p), ga = atan(p.y, p.x);
  vec3 front = scRing(p, 36.0, q12, 1.0, px, 0.0);
  vec3 back = scRing(p, 24.0, 0.5 - q12 * 0.6, 1.75, px, 0.004);
  vec3 ch = back * 0.3 * (1.0 - clamp(dot(front, vec3(1.5)), 0.0, 1.0)) + front;
  // the ground: faint rays turning slowly behind the crown, and stars
  ch.x += 0.05 * pow(0.5 + 0.5 * sin(ga * 9.0 - q12 * 1.5), 3.0) * exp(-rr * 1.2) * (0.6 + q29);
  ${STARS('1.0 - clamp(dot(front + back, vec3(4.0)), 0.0, 1.0)', 'star')}
  ch.z += star;
  // the stone at the centre: six faces, lit in turn by the kicks; dim at rest, a flare on the kick
  float gt = ga + q12 * 0.8;
  float gi = floor(gt / 1.0471976);
  float hx = rr * cos(gt - (gi + 0.5) * 1.0471976);
  float gs = 0.052 + 0.01 * q10;
  float gem = smoothstep(gs, gs - px * 1.5, hx);
  float gface = 0.25 + 0.75 * scH(gi + 7.0 * mod(floor(q11), 16.0));
  float gcut = 0.6 + 0.4 * smoothstep(0.0, gs, rr * 1.6);
  float grim = gem * smoothstep(gs - 0.006, gs, hx);
  ch = ch * (1.0 - gem) + vec3(1.0, 0.55, 0.45) * gem * (gface * gcut * (0.22 + 0.3 * q29 + 0.55 * q10) + grim * (0.35 + 0.5 * q10));
  ch += vec3(0.6, 0.3, 0.2) * exp(-rr * rr / 0.006) * (0.06 + 0.15 * q29 + 0.45 * q10) * (1.0 - gem);
  ${tail(C, 'rr * 1.5', '0.5 - rr * 0.5')}
}`;

  // -- Harp Strings: 32 strings across the picture, each belonging to one band. They swing as wide as their band is
  //    loud (q13 is the swing), in one to four bellies; every onset plucks other strings of its band.
  const harpComp = (C) => `
float hsH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float s = (p.x / ax + 0.5) * 32.0;
  float ps = 32.0 / ax * (fwidth(p.x) + 1e-5);
  vec3 ch = vec3(0.0);
  for (int j = -1; j <= 1; j++) {
    float i = floor(s) + float(j);
    float band = mod(i + 300.0, 3.0);
    ${BAND_LVL}
    ${BAND_CNT}
    float h = hsH(i + 7.0);
    float pluck = env * step(0.45, fract(h * 7.0 + cnt * 0.381));
    float belly = sin(3.14159 * uv.y * (1.0 + floor(h * 4.0)));
    float amp = (0.04 + 0.45 * lvl + 0.7 * pluck) * (0.4 + 0.6 * fract(h * 3.3)) * abs(belly);
    float off = s - (i + 0.5);
    float dist = abs(off - amp * sign(belly) * sin(q13 * (0.6 + 0.5 * fract(h * 9.1)) + h * 40.0));
    float w = 0.035 + 0.03 * lvl;
    ch += ((1.0 - smoothstep(w, w + ps, dist)) * (0.45 + 0.7 * lvl + 0.9 * pluck)
         + (1.0 - smoothstep(amp, amp + ps, abs(off))) * 0.14 * (lvl + pluck)
         + exp(-dist * dist * 22.0) * (0.08 + 0.2 * lvl + 0.3 * pluck)) * ${BAND3};
  }
  ${tail(C, 'uv.y', '0.3 + 0.3 * uv.y')}
}`;

  // -- eight more of 1.9.0: fairground, toys and journeys ----------------------------------------------------------
  const SEG = (name) => `float ${name}(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }`;
  const HASH2 = (name) => `float ${name}(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }`;
  const HASH1 = (name) => `float ${name}(float n) { return fract(sin(n * 127.1) * 43758.5453); }`;

  // -- Ferris Wheel: a wheel turning (q12) with twelve cabins, one band each; the bulbs on its rim run as a chase
  //    that steps on with the hats (q17 counts them).
  const ferrisComp = (C) => `
${SEG('fwSeg')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  vec2 c = vec2(0.0, -0.03);
  vec2 q = p - c;
  float r = length(q), th = atan(q.y, q.x);
  float R = 0.36;
  vec3 ch = vec3(0.0);
  float sa = (th - q12) * 12.0 / ${TAU};
  float spoke = (1.0 - smoothstep(0.002, 0.002 + px, abs(fract(sa + 0.5) - 0.5) * ${TAU} / 12.0 * r)) * step(r, R);
  float rings = (1.0 - smoothstep(0.003, 0.003 + px, abs(r - R))) + (1.0 - smoothstep(0.002, 0.002 + px, abs(r - R * 0.9))) + (1.0 - smoothstep(0.002, 0.002 + px, abs(r - R * 0.45)));
  float legs = 1.0 - smoothstep(0.004, 0.004 + px, min(fwSeg(p, c, vec2(-0.22, 0.6)), fwSeg(p, c, vec2(0.22, 0.6))));
  ch.g = (spoke * 0.6 + rings) * (0.25 + 0.7 * q27 + 0.6 * q15) + legs * 0.2;
  float ba = (th - q12) * 48.0 / ${TAU};
  float bulb = 1.0 - smoothstep(0.006, 0.006 + px, length(vec2((fract(ba) - 0.5) * ${TAU} / 48.0 * R, r - R * 0.95)));
  ch.b = bulb * (0.2 + 0.5 * q28 + (0.6 + 1.2 * q16) * step(mod(floor(ba) + q17, 4.0), 0.5));
  for (int i = 0; i < 12; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float a = q12 + k * ${TAU} / 12.0;
    vec2 d = p - c - R * vec2(cos(a), sin(a)) - vec2(0.0, 0.035);
    float size = 0.022 + 0.014 * lvl + 0.014 * env;
    ch += ((1.0 - smoothstep(size, size + px, max(abs(d.x), abs(d.y) * 1.2))) * (0.4 + 0.8 * lvl + 0.8 * env) + 0.3 * exp(-dot(d, d) / (size * size * 6.0)) * (lvl + env)) * ${BAND3};
  }
  ch.r += exp(-r * r / (0.001 * (1.0 + q10))) * (0.5 + q29 + q10);
  ${STARS('1.0', 'star')}
  ${tail(C, 'r * 1.4', '0.45 - p.y * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Bounce Line: twelve balls in a row over a mirroring floor, one band each. They bounce as high as their band
  //    is loud; the onsets of the band drive the bounce on (q11, q14, q17).
  const bounceComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float flr = 0.28;
  vec3 ch = vec3(0.1, 0.1, 0.2) * (1.0 - smoothstep(0.0015, 0.0015 + px, abs(p.y - flr)));
  for (int i = 0; i < 12; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    ${BAND_CNT}
    float x = (k - 5.5) * ax * 0.078;
    float bh = (0.16 + 0.5 * lvl + 0.1 * env) * abs(sin(cnt * 0.5 + k * 0.52));
    float rb = 0.026 + 0.01 * env;
    vec2 d = p - vec2(x, flr - rb - bh);
    float dl = length(d);
    float ball = (1.0 - smoothstep(rb, rb + px, dl)) * (0.5 + 0.5 * clamp(dot(normalize(vec3(d / rb, 0.6)), normalize(vec3(-0.5, -0.6, 0.6))), 0.0, 1.0));
    float mir = (1.0 - smoothstep(rb, rb + px, length(vec2(d.x, p.y - (flr + rb + bh))))) * 0.3 * exp(-bh * 5.0);
    float col = exp(-d.x * d.x / (rb * rb * 0.4)) * step(0.0, d.y) * step(p.y, flr) * 0.12;
    float foot = exp(-d.x * d.x / 0.0015) * exp(-abs(p.y - flr) * 70.0) * clamp(1.0 - bh * 3.0, 0.0, 1.0);
    ch += (ball + mir + col + foot + 0.2 * exp(-dl * dl / (rb * rb * 5.0)) * env) * (0.4 + 0.8 * lvl + 0.8 * env) * ${BAND3};
  }
  ${tail(C, '0.5 - p.y', '0.3 + p.y * 0.5')}
}`;

  // -- Pendulum Wave: fifteen pendulums of growing length under a bar, one band each. They swing (q13) as wide as
  //    their band is loud, and drift in and out of step with each other.
  const pendComp = (C) => `
${SEG('pwSeg')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float top = -0.42;
  vec3 ch = vec3(0.12, 0.12, 0.2) * (1.0 - smoothstep(0.003, 0.003 + px, abs(p.y - top)));
  for (int i = 0; i < 15; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float L = 0.34 + 0.028 * k;
    float A = min(0.9, 0.12 + 0.5 * lvl + 0.15 * env);
    float a = A * sin(q13 * (1.0 + 0.05 * k));
    vec2 piv = vec2((k - 7.0) * ax * 0.06, top);
    vec2 bob = piv + L * vec2(sin(a), cos(a));
    vec2 d = p - bob, pp = p - piv;
    float rb = 0.016 + 0.01 * lvl + 0.012 * env;
    float str = 1.0 - smoothstep(0.0012, 0.0012 + px, pwSeg(p, piv, bob));
    float ball = 1.0 - smoothstep(rb, rb + px, length(d));
    float arc = (1.0 - smoothstep(0.001, 0.001 + px, abs(length(pp) - L))) * step(abs(atan(pp.x, pp.y)), A);
    ch += (str * 0.3 + ball * (0.5 + 0.8 * lvl + 0.8 * env) + arc * 0.25 * (0.3 + lvl) + 0.25 * exp(-dot(d, d) / (rb * rb * 5.0)) * (lvl + env)) * ${BAND3};
  }
  ${tail(C, '0.5 + p.y', '0.35 + p.y * 0.4')}
}`;

  // -- Pinwheel Field: rows of pinwheels, each belonging to one band and turned by it (q11, q14, q17), some one way
  //    and some the other.
  const pinComp = (C) => `
${HASH2('pfH')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = 5.0 * (fwidth(p.x) + 1e-5);
  vec2 g = p * 5.0 + vec2(0.5 * step(1.0, mod(floor(p.y * 5.0), 2.0)), 0.0);
  vec2 id = floor(g), l = fract(g) - 0.5;
  float h = pfH(id);
  float band = floor(h * 3.0);
  ${BAND_LVL}
  ${BAND_CNT}
  float r = length(l);
  float f = fract((atan(l.y, l.x) + cnt * (0.6 + 0.8 * fract(h * 7.3)) * (fract(h * 3.1) < 0.5 ? 1.0 : -1.0)) * 4.0 / ${TAU});
  float blade = smoothstep(0.0, px, 0.42 * (0.3 + 0.7 * f) - r);
  float hub = 1.0 - smoothstep(0.04, 0.04 + px, r);
  vec3 ch = (blade * (0.3 + 0.7 * f) * (0.3 + 0.9 * lvl + 0.7 * env) + hub * 0.5) * ${BAND3};
  ${tail(C, 'h', '0.3 + 0.3 * fract(h * 5.0)')}
}`;

  // -- Dance Floor: a floor of lit tiles running into the distance, each tile one band's; a wave of light runs over
  //    it (q12) and every onset lights other tiles (q11, q14, q17 count). Three lights swing from above.
  const floorComp = (C) => `
${HASH2('dfH')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT}, ay = aspect.y / ${SHORT};
  float e = p.y + 0.06;
  vec3 ch = vec3(0.0);
  if (e > 0.004) {
    float t = 0.3 / e;
    vec2 w = vec2(p.x * t, t) * 3.0;
    vec2 id = floor(w), f = fract(w);
    float h = dfH(id);
    float band = floor(h * 3.0);
    ${BAND_LVL}
    ${BAND_CNT}
    float sweep = pow(0.5 + 0.5 * sin(id.y * 0.9 + id.x * 0.4 - q12 * 3.0), 3.0);
    float bw = 0.04 + 0.03 * t;
    float tile = smoothstep(bw, bw + 0.03 + 0.03 * t, min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y)));
    ch = tile * (0.06 + 0.7 * lvl * sweep + 1.2 * env * step(0.55, fract(h * 7.0 + cnt * 0.381))) * exp(-t * 0.09) * clamp(1.6 - t * 0.06, 0.0, 1.0) * ${BAND3};
  }
  for (int b = 0; b < 3; b++) {
    float band = float(b);
    ${BAND_LVL}
    float a = 0.5 * sin(q12 * (1.3 + 0.4 * band) + band * 2.0) - (band - 1.0) * 0.3;
    vec2 dir = vec2(sin(a), cos(a));
    vec2 ps = p - vec2((band - 1.0) * 0.5 * ax, -0.5 * ay - 0.05);
    float al = dot(ps, dir);
    float wd = 0.02 + 0.12 * al;
    float dp = ps.x * dir.y - ps.y * dir.x;
    ch += exp(-dp * dp / (wd * wd)) * step(0.0, al) * exp(-al * 1.2) * (0.12 + 0.6 * lvl + 0.5 * env) * (e > 0.0 ? 0.5 : 1.0) * ${BAND3};
  }
  float hzg = exp(-abs(e) * 30.0);
  ${tail(C, '0.5 - p.y', '0.4 - p.y * 0.4', 'col += ' + C('night') + ' * 0.8 * hzg;')}
}`;

  // -- Bubble Tubes: nine tubes of liquid, one band each. The liquid stands as high as the band is loud, and
  //    bubbles rise in it, driven on by the band's onsets (q11, q14, q17).
  const tubeComp = (C) => `
${HASH2('btH')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float s = (p.x / ax + 0.5) * 9.0;
  float px = 9.0 / ax * (fwidth(p.x) + 1e-5);
  float i = floor(s), fx = fract(s) - 0.5;
  float band = mod(i, 3.0);
  ${BAND_LVL}
  ${BAND_CNT}
  float inside = 1.0 - smoothstep(0.36, 0.36 + px, abs(fx));
  float glass = 1.0 - smoothstep(0.012, 0.012 + px, abs(abs(fx) - 0.36));
  float v = 1.0 - uv.y;
  float level = 0.3 + 0.6 * min(1.0, lvl) + 0.1 * env;
  float liquid = inside * (1.0 - smoothstep(level, level + 0.004, v));
  float top = inside * (1.0 - smoothstep(0.0, 0.006, abs(v - level)));
  float gy = p.y * 9.0 / ax + cnt * (1.0 + 0.2 * mod(i, 4.0));
  float h = btH(vec2(i, mod(floor(gy), 512.0)));
  vec2 bd = vec2(fx, fract(gy) - 0.5) - vec2((fract(h * 7.3) - 0.5) * 0.4 + 0.05 * sin(q12 * 3.0 + h * 30.0), (fract(h * 3.7) - 0.5) * 0.3);
  float rb = 0.06 + 0.1 * fract(h * 11.3) + 0.03 * env;
  float bub = ((1.0 - smoothstep(0.012, 0.012 + px, abs(length(bd) - rb))) + 0.5 * (1.0 - smoothstep(rb * 0.25, rb * 0.25 + px, length(bd + rb * 0.4)))) * step(0.35, h);
  vec3 ch = (liquid * (0.14 + 0.25 * v + bub * (0.5 + 0.6 * lvl + 0.6 * env)) + top * (0.6 + env) + glass * 0.25) * ${BAND3};
  ${tail(C, 'uv.y', '0.3 + 0.3 * uv.y')}
}`;

  // -- Rail Rush: a ride along tracks into the night (q13 is the way travelled, q12 bends the line). The rails
  //    carry the lows, the sleepers the mids (a light runs along them with the snare, q14); lamps pass on both
  //    sides, one band each.
  const railComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float e = p.y + 0.08;
  float bend = 0.5 * sin(q12 * 0.7);
  vec3 ch = vec3(0.0);
  if (e > 0.003) {
    float t = 0.32 / e;
    float x = p.x * t - bend * t * t * 0.02;
    float z = t + q13;
    float pw = t * px, pz = 0.32 / (e * e) * px;
    float fade = exp(-t * 0.06);
    float xr = mod(x + 1.5, 3.0) - 1.5;
    float rail = 1.0 - smoothstep(0.035, 0.035 + pw, abs(abs(xr) - 0.45));
    float sleeper = (1.0 - smoothstep(0.15, 0.15 + pz * 4.0, abs(fract(z * 4.0) - 0.5))) * step(abs(xr), 0.65) * clamp(1.2 - pz * 8.0, 0.0, 1.0);
    ch.r = rail * (0.4 + 0.9 * q29 + 0.8 * q10) * fade;
    ch.g = sleeper * (0.12 + 0.6 * q27 + 0.6 * q15) * (0.4 + 0.6 * pow(0.5 + 0.5 * sin(z * 0.8 - q14), 2.0)) * fade;
  }
  for (int i = 0; i < 8; i++) {
    float zk = float(i) * 5.0 + 5.0 - mod(q13, 5.0);
    float band = mod(floor(q13 / 5.0) + float(i), 3.0);
    ${BAND_LVL}
    float y0 = -0.08 + 0.32 / zk, y1 = -0.08 - 0.58 / zk;
    for (int j = 0; j < 2; j++) {
      float sx = ((float(j) * 2.0 - 1.0) * 1.5 + bend * zk * zk * 0.02) / zk;
      float post = (1.0 - smoothstep(0.012 / zk, 0.012 / zk + px, abs(p.x - sx))) * step(y1, p.y) * step(p.y, y0);
      vec2 d = p - vec2(sx, y1);
      ch += (post * 0.12 + exp(-dot(d, d) * zk * zk / 0.004) * (0.5 + 0.9 * lvl + 0.9 * env)) * exp(-zk * 0.05) * step(0.5, zk) * ${BAND3};
    }
  }
  float hzg = exp(-abs(e) * 24.0);
  ${STARS('1.0 - step(0.0, e)', 'star')}
  ${tail(C, '0.5 - p.y', '0.4 - p.y * 0.5', 'col += ' + C('night') + ' * 0.9 * hzg + ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // ---- 1.9.0, f01: space ----------------------------------------
  // ---- space and astronomy (f01) --------------------------------------------------------------------------------
  // Eight scenes drawn in the composite alone. q12 is each scene's own time; q11/q14/q17 are phases or onset counts
  // of the three bands, as noted per scene.
  const f01Noise = (pre) => `
float ${pre}H(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
float ${pre}N(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(${pre}H(i), ${pre}H(i + vec2(1.0, 0.0)), f.x), mix(${pre}H(i + vec2(0.0, 1.0)), ${pre}H(i + vec2(1.0, 1.0)), f.x), f.y);
}
float ${pre}F(vec2 x) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * ${pre}N(x); x = x * 2.03 + vec2(13.1, 7.7); a *= 0.5; }
  return v;
}`;
  const f01StarTail = (C, lowMix, groundMix) => tail(C, lowMix, groundMix, 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));');

  // -- Nebula Drift: three clouds of gas (one per band) folded through each other, with dark dust lanes in front.
  //    The kick pushes the drift on; the highs light the thin bright filaments.
  const f01NebulaComp = (C) => `${f01Noise('nb')}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT} * (2.1 - 0.12 * q10);
  float t = q12;
  vec2 w = vec2(nbF(p + vec2(t * 0.4, 0.0)), nbF(p + vec2(3.1, -t * 0.3)));
  float a = nbF(p * 1.2 + 2.6 * w + vec2(0.0, t * 0.2));
  float b = nbF(p * 1.6 - 2.2 * w + vec2(7.0, -t * 0.25));
  float c = nbF(p * 2.6 + 3.0 * w.yx + vec2(11.0, t * 0.3));
  float fil = 1.0 - smoothstep(0.0, 0.03 + 0.03 * q16, abs(c - 0.5));
  float dust = 0.3 + 0.7 * smoothstep(0.32, 0.6, nbF(p * 1.9 + 3.5 * w + 20.0));
  vec3 ch = vec3(smoothstep(0.4, 0.8, a) * (0.3 + 0.8 * q29 + 0.5 * q10),
                 smoothstep(0.44, 0.82, b) * (0.25 + 0.8 * q27 + 0.5 * q15),
                 fil * smoothstep(0.35, 0.6, a + b - 0.4) * (0.25 + 0.9 * q28 + 0.7 * q16)) * dust;
  ${STARS('dust', 'star')}
  ${f01StarTail(C, 'w.x * 1.6 - 0.3', '0.2 + a * 0.5')}
}`;

  // -- Comet Run: three comets, one per band, on looping paths (q11, q14, q17 are how far along). The tail streams
  //    behind the head and grows with the band; an onset throws the comet forward and flares the head.
  const f01CometComp = (C) => `
float cmH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT}, ay = aspect.y / ${SHORT};
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 3; i++) {
    float band = float(i);
    ${BAND_LVL}
    float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
    float fx = 0.9 + 0.2 * band, fy = 1.3 - 0.15 * band;
    vec2 amp = vec2(0.4 * ax, 0.34 * ay);
    vec2 hd = amp * vec2(sin(ph * fx + band * 2.1), sin(ph * fy + band * 1.7));
    vec2 vel = amp * vec2(fx * cos(ph * fx + band * 2.1), fy * cos(ph * fy + band * 1.7));
    vec2 back = -vel / max(length(vel), 1e-3);
    vec2 pe = p - hd;
    float al = dot(pe, back);
    float dp = pe.x * back.y - pe.y * back.x;
    float w = 0.007 + (0.07 + 0.05 * lvl) * max(al, 0.0);
    float grain = 0.65 + 0.35 * sin(dp / w * 9.0 + cmH(band) * 20.0 + al * 30.0 - q12 * 20.0);
    float dustT = step(0.0, al) * exp(-dp * dp / (w * w)) * exp(-al * (4.2 - 2.6 * min(1.0, lvl + 0.5 * env))) * grain;
    float ion = step(0.0, al) * (1.0 - smoothstep(0.0, 0.003 + 0.004 * al, abs(dp + 0.12 * al))) * exp(-al * (2.4 - 1.2 * min(1.0, lvl)));
    float d2 = dot(pe, pe);
    float head = 0.0005 * (1.0 + 2.5 * env) / (d2 + 0.0004) + (1.0 - smoothstep(0.004, 0.009 + 0.006 * env, sqrt(d2)));
    ch += (dustT * (0.5 + 1.0 * lvl + 0.8 * env) + 0.5 * ion * (0.4 + lvl) + head * (0.5 + 0.6 * lvl + 0.8 * env)) * ${BAND3};
  }
  ${STARS('1.0', 'star')}
  ${f01StarTail(C, '0.5 + p.x', '0.45 - p.y * 0.4')}
}`;

  // -- Pulsar Beam: a spinning star. Two beams sweep around (q12 is the angle; the snare kicks the spin), every
  //    kick sends a shell outward (q11), and the lines of its magnetic field light with the highs.
  const f01PulsarComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float r = length(p), th = atan(p.y, p.x);
  float s = sin(th - q12), c = cos(th - q12);
  float wide = 0.006 + 0.012 * q27 + 0.012 * q15;
  float beam = exp(-s * s / wide) * exp(-r * (1.9 - 0.9 * min(1.0, q27 + q15)));
  float shell = pow(0.5 + 0.5 * sin(r * 20.0 - q11), 12.0) * exp(-r * 2.2);
  float k = r / (c * c + 0.002);                                            // the field line through this point
  float a = log2(max(k, 1e-4)) * 2.2;
  float fa = fwidth(a);
  float field = (1.0 - smoothstep(0.03, 0.03 + fa, abs(fract(a) - 0.5))) * clamp(1.4 - fa * 2.5, 0.0, 1.0) * exp(-r * 2.4) * smoothstep(0.03, 0.08, r);
  float core = 0.0006 * (1.0 + 1.5 * q10) / (r * r + 0.0005);
  vec3 ch = vec3(shell * (0.3 + 0.9 * q29 + 1.0 * q10) + core, beam * (0.5 + 0.9 * q27 + 0.8 * q15) + core * 0.7, field * (0.3 + 1.0 * q28 + 0.9 * q16) + core);
  ${STARS('1.0', 'star')}
  ${f01StarTail(C, 'r * 1.5', '0.5 - r * 0.5')}
}`;

  // -- Event Horizon: a black hole with a disc of gas around it, seen at a slant. The far side of the disc is bent
  //    over the top of the shadow as a halo. The inner disc belongs to the highs, the middle to the mids, the outer
  //    part to the lows; q12 is the turn of the disc, pushed by the kick.
  const f01HorizonComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float r = length(p);
  float Rs = 0.105 * (1.0 + 0.04 * q10);
  float px = fwidth(p.x) + 1e-5;
  vec2 q = vec2(p.x, p.y / 0.26);
  float dr = length(q), da = atan(q.y, q.x);
  float zone = (dr - 0.2) / 0.62;                                           // 0 inner edge .. 1 outer edge
  float inDisc = smoothstep(0.0, 0.04, zone) * (1.0 - smoothstep(0.85, 1.0, zone));
  float streak = 0.5 + 0.5 * sin(da * 3.0 + log(max(dr, 0.01)) * 9.0 - q12 * 2.0);
  float groove = 0.6 + 0.4 * sin(dr * 90.0 + 2.0 * sin(da * 2.0 - q12));
  float dop = 1.0 - 0.45 * q.x / max(dr, 0.01);                             // the side turning toward us is brighter
  vec3 zn = vec3(smoothstep(0.45, 0.9, zone), 1.0 - smoothstep(0.0, 0.35, abs(zone - 0.42)), 1.0 - smoothstep(0.0, 0.4, zone));
  vec3 lv = vec3(0.3 + 0.9 * q29 + 0.7 * q10, 0.3 + 0.9 * q27 + 0.7 * q15, 0.35 + 1.0 * q28 + 0.7 * q16);
  float hole = 1.0 - smoothstep(Rs - px, Rs + px, r);
  float far = step(p.y, 0.0);                                               // the upper half is the far side
  vec3 ch = zn * lv * inDisc * (0.35 + 0.65 * streak) * groove * dop * (1.0 - hole * far);
  float bend = exp(-pow((r - Rs * 1.55) / (0.022 + 0.02 * q10), 2.0)) * (0.55 + 0.45 * (-p.y / max(r, 0.01)));
  ch += lv * vec3(0.5, 0.8, 0.6) * bend * (0.5 + 0.5 * sin(atan(p.y, p.x) * 2.0 + q12 * 2.0) * 0.4) * (1.0 - inDisc * (1.0 - far));
  ch += vec3(0.6, 0.7, 1.0) * 0.0025 / (abs(r - Rs * 1.06) + 0.0025) * (0.5 + 0.5 * q28) * (1.0 - inDisc * (1.0 - far) * 0.8);
  ch *= 1.0 - hole * (1.0 - (1.0 - far) * inDisc);
  ${STARS('smoothstep(Rs * 1.6, Rs * 3.0, r) * (1.0 - inDisc)', 'star')}
  ${f01StarTail(C, 'dr * 1.3', '0.45 - r * 0.5')}
}`;

  // -- Star Chart: stars on a loose grid, joined by lines into figures. Each line belongs to a band; with every
  //    onset (q11, q14, q17 count them) other lines of that band light up. The stars twinkle with the highs.
  const f01ChartComp = (C) => {
    // every star wanders round its place at a pace of its own
    const star = (c) => `(${c} + 0.5 + 0.36 * sin(q12 * (0.6 + 0.8 * scH2(${c} + 5.0).x) + 6.2831 * scH2(${c})))`;
    return `
vec2 scH2(vec2 c) { return fract(sin(vec2(dot(c, vec2(127.1, 311.7)), dot(c, vec2(269.5, 183.3)))) * 43758.5453); }
float scSeg(vec2 x, vec2 a, vec2 b) {
  vec2 pa = x - a, ba = b - a;
  return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0));
}
// one line from the star of cell c toward its neighbour at c + o: its band's channel, lit
vec3 scLine(vec2 x, vec2 c, vec2 o, float salt, float pxl) {
  float h = fract(sin(dot(c + o * 3.7, vec2(41.3, 289.1)) + salt) * 43758.5453);
  float band = floor(fract(h * 5.3) * 3.0);
  ${BAND_LVL}
  float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  float there = step(0.42, h);
  float on = step(0.5, fract(h * 7.0 + cnt * 0.381));
  vec2 sa = ${star('c')}, sb = ${star('(c + o)')};
  vec2 pa = x - sa, ba = sb - sa;
  float t = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
  float d = length(pa - ba * t);
  float line = 1.0 - smoothstep(0.012 + 0.012 * on * env, 0.012 + 0.012 * on * env + pxl, d);
  // a bead of light runs along every line, from star to star (q30), faster on the kick
  float bt = t - fract(q30 * (0.6 + 0.8 * fract(h * 11.0)) + h * 3.0);
  float bead = exp(-bt * bt * 90.0) * exp(-d * d * 500.0) * (0.5 + 1.0 * lvl + 1.2 * env);
  return there * (line * (0.1 + 0.45 * lvl + 1.2 * on * env + 0.35 * on) + 0.25 * on * env * exp(-d * d * 300.0) + bead) * ${BAND3};
}
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float pxl = 5.5 * (fwidth(p.x) + 1e-5);
  float cr = cos(q13), sr = sin(q13);
  vec2 x = vec2(p.x * cr - p.y * sr, p.x * sr + p.y * cr) * 5.5 * (1.0 + 0.12 * sin(q12 * 0.21) - 0.1 * q10) + vec2(q12 * 0.15, 0.6 * sin(q12 * 0.13));   // the chart turns, drifts, breathes, and jumps closer on the kick
  vec2 n = floor(x);
  vec3 ch = vec3(0.0);
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 c = n + vec2(float(i), float(j));
      ch += scLine(x, c, vec2(1.0, 0.0), 1.0, pxl) + scLine(x, c, vec2(0.0, 1.0), 2.0, pxl);
      vec2 h = scH2(c + 17.0);
      float d = length(x - ${star('c')});
      float sz = 0.035 + 0.05 * h.x;
      float tw = 0.5 + 0.5 * q28 + 1.2 * q16 * step(0.5, fract(h.y * 9.0 + q17 * 0.381));
      ch += vec3(0.8, 0.9, 1.0) * ((1.0 - smoothstep(sz, sz + pxl, d)) + 0.3 * sz * sz / (d * d + sz * sz * 0.3)) * (0.35 + 0.5 * tw);
      // a ring runs out from some stars of a band on its onset (other stars each time)
      float band = floor(fract(h.x * 7.7) * 3.0);
      ${BAND_LVL}
      float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
      float rr0 = (1.0 - env) * 0.55;
      ch += (1.0 - smoothstep(0.012, 0.012 + pxl, abs(d - rr0))) * env * env * 1.4 * step(0.55, fract(h.y * 5.0 + cnt * 0.381)) * ${BAND3};
    }
  }
  ${STARS('1.0', 'star')}
  ${f01StarTail(C, '0.5 + p.x * 0.6', '0.4 - p.y * 0.4')}
}`;
  };

  // -- Meteor Shower: streaks fall slantwise in five depths, the near ones long and fast. Every meteor belongs to a
  //    band: its trail grows with the band and its head flares on the onset; q13 is the fall.
  const f01MeteorComp = (C) => `
float msH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ca = cos(0.62), sa = sin(0.62);
  float u = p.x * sa + p.y * ca, v = p.x * ca - p.y * sa;                  // u: the way they fall, v: across
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float L = float(i);
    float n = 5.0 + 3.5 * L;
    float col = floor(v * n + L * 3.3);
    float h = msH(vec2(col, L * 7.0));
    float band = floor(h * 3.0);
    ${BAND_LVL}
    float sp = (1.5 - 0.22 * L) * (0.6 + 0.8 * fract(h * 9.7));
    float turn = h * 5.0 + q13 * sp;
    float h2 = msH(vec2(col + floor(turn) * 13.0, L * 7.0 + 3.0));              // each pass has its own lane and gap
    float uh = fract(turn) * 3.2 - 1.5;
    float dv = (fract(v * n + L * 3.3) - 0.5 - 0.3 * (h2 - 0.5)) / n;
    float du = uh - u;
    float len = (0.28 + 0.5 * lvl + 0.3 * env) * (1.0 - 0.13 * L);
    float w = (0.0022 + 0.002 * env) * (1.0 - 0.1 * L);
    float trail = step(0.0, du) * exp(-du / len * 3.0) * (1.0 - smoothstep(w * (1.0 - 0.7 * min(1.0, du / len)), w * 1.6, abs(dv)));
    float d2 = du * du + dv * dv;
    float head = 0.00012 * (1.0 + 3.0 * env) / (d2 + 0.00012);
    ch += step(0.35, h2) * (trail * (0.5 + 0.9 * lvl + 0.9 * env) + head * (0.4 + 0.6 * lvl + 0.8 * env)) * (1.0 - 0.12 * L) * ${BAND3};
  }
  ${STARS('1.0', 'star')}
  ${f01StarTail(C, '0.5 - v', '0.4 - p.y * 0.5')}
}`;

  // -- Ringed Giant: a banded planet with a wide ring. The planet's stripes drift (q12); the ring is split into
  //    three zones, one per band, and each onset sends a wave of light outward through its zone (q11, q14, q17).
  const f01GiantComp = (C) => `shader_body {
  vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  vec2 q = vec2(p.x, -p.y);
  float px = fwidth(p.x) + 1e-5;
  float R = 0.19 * (1.0 + 0.03 * q10);
  vec3 m = normalize(vec3(0.3, 0.9, 0.36));                                 // the axis, tipped toward the viewer
  vec3 e1 = normalize(cross(m, vec3(0.0, 0.0, 1.0))), e2 = cross(m, e1);
  vec3 lgt = normalize(vec3(-0.65, 0.35, -0.68));
  float r2 = dot(q, q);
  float on = 1.0 - smoothstep(R - px, R + px, sqrt(r2));
  vec3 n = vec3(q, -sqrt(max(R * R - r2, 0.0))) / R;
  float lat = asin(clamp(dot(n, m), -1.0, 1.0));
  float lon = atan(dot(n, e2), dot(n, e1)) + q12;
  float st = 0.5 + 0.5 * sin(lat * 10.0 + 0.5 * sin(lon * 3.0) + 0.3 * sin(lon * 7.0 - lat * 5.0));
  float storm = exp(-(pow(sin(0.5 * (lon - 1.0)), 2.0) * 60.0 + pow(lat + 0.35, 2.0) * 90.0));
  float day = clamp(dot(n, lgt) * 1.3 + 0.25, 0.03, 1.0);
  // a body colour of its own under the stripes; the bands only tint it (full-strength stripes pumping with the music were harsh)
  vec3 ch = on * day * (vec3(0.3, 0.2, 0.2) + vec3(st * (0.16 + 0.28 * q29 + 0.12 * q10), (1.0 - st) * (0.13 + 0.28 * q27 + 0.12 * q15) + storm * (0.35 + 0.5 * q15), 0.06 + 0.2 * q28 + 0.4 * pow(1.0 - clamp(-n.z, 0.0, 1.0), 3.0)));
  // the ring: where the line of sight meets the plane across the axis
  float zr = -(m.x * q.x + m.y * q.y) / m.z;
  vec3 rp = vec3(q, zr);
  float rr = length(rp) / R;
  float zone = (rr - 1.4) / 1.25;
  float inRing = smoothstep(0.0, 0.02, zone) * (1.0 - smoothstep(0.98, 1.0, zone)) * (1.0 - 0.85 * smoothstep(0.02, 0.0, abs(zone - 0.36)) ) * (1.0 - 0.85 * smoothstep(0.02, 0.0, abs(zone - 0.7)));
  float fz = fwidth(zone);
  float groove = mix(0.75, 0.55 + 0.45 * sin(zone * 150.0), clamp(1.0 - fz * 60.0, 0.0, 1.0));
  vec3 zn = vec3(step(0.7, zone), step(0.36, zone) * (1.0 - step(0.7, zone)), 1.0 - step(0.36, zone));
  vec3 wv = vec3(pow(0.5 + 0.5 * sin(zone * 22.0 - q11), 4.0), pow(0.5 + 0.5 * sin(zone * 22.0 - q14), 4.0), pow(0.5 + 0.5 * sin(zone * 22.0 - q17), 4.0));
  vec3 lv = vec3(0.3 + 0.8 * q29 + 0.8 * q10, 0.3 + 0.8 * q27 + 0.8 * q15, 0.3 + 0.9 * q28 + 0.8 * q16);
  float shadow = 1.0 - 0.9 * step(0.0, dot(rp, -lgt)) * (1.0 - smoothstep(R * 0.92, R * 1.02, length(rp - dot(rp, lgt) * lgt)));   // the planet's shadow on the ring
  float front = step(zr, 0.0);
  vec3 ring = zn * lv * (0.35 + 0.9 * wv) * groove * inRing * shadow;
  ch = mix(ch, ring, inRing * mix(1.0 - on, 1.0, front) * 0.92) + ring * 0.08 * (1.0 - on);
  ${STARS('(1.0 - on) * (1.0 - inRing)', 'star')}
  ${f01StarTail(C, 'rr * 0.4', '0.45 - p.y * 0.4')}
}`;

  // ---- 1.9.0, f02: water and weather ----------------------------------------
  // f02: water and weather. All eight are drawn in the composite alone (no feedback).
  const f02P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};`;
  const f02H2 = (pre) => `float ${pre}H(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }`;
  const f02Noise = (pre) => `${f02H2(pre)}
float ${pre}N(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(${pre}H(i), ${pre}H(i + vec2(1.0, 0.0)), f.x), mix(${pre}H(i + vec2(0.0, 1.0)), ${pre}H(i + vec2(1.0, 1.0)), f.x), f.y);
}
float ${pre}F(vec2 x) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * ${pre}N(x); x = x * 2.03 + vec2(13.1, 7.7); a *= 0.5; }
  return v;
}`;

  // -- Rain Glass: rain on a window pane at night. Behind the glass, lights out of focus. On it, drops in three
  //    sizes run down, and small still droplets cling to it; a drop belongs to one band, swells with it and its rim
  //    lights on the band's onset. q13 is the way run.
  //    The look (owner, 2026-12-24: the scene "looks like semen" - it was filled balls, each with a thin tapering
  //    tail that wiggled and travelled with it): water, not balls. A drop is a lens: it shows the lights behind
  //    the glass upside down and small, with a rim of light on its lower edge and a glint; the rest of it is
  //    clear. Behind a running drop stays a rivulet, as on a real pane (compared with photographs, 2026-12-24):
  //    a long thread of water, most of the drop's width (the drop is the swelling at its end), that lies where the drop ran - straight runs and jogs to the side, fixed on the
  //    glass, the drop follows them - and swells and narrows along its way. Drops and droplets are not quite
  //    round.
  const f02RainComp = (C) => `
${f02H2('rg')}
// the lights behind the glass: big discs out of focus and a second, finer set
vec3 rgLights(vec2 p) {
  vec3 acc = vec3(0.0);
  for (int i = 0; i < 2; i++) {
    float k = float(i);
    vec2 bg = p * (2.2 + 2.3 * k) + vec2(q12 * (0.05 + 0.04 * k) + 5.7 * k, 3.1 * k);
    float bh = rgH(floor(bg) + 31.0 + 17.0 * k);
    float bd = length(fract(bg) - 0.5 - (vec2(fract(bh * 7.3), fract(bh * 13.7)) - 0.5) * 0.3);
    float band = floor(bh * 3.0);
    ${BAND_LVL}
    acc += smoothstep(0.34, 0.2 + 0.08 * k, bd) * (0.1 + 0.3 * lvl + 0.25 * env) * (1.0 - 0.45 * k)
      * step(0.3 + 0.2 * k, fract(bh * 5.3)) * ${BAND3};
  }
  return acc;
}
// a value 0..1 that wanders along t: it holds, then moves on
float rgP(float t, float seed) {
  return mix(rgH(vec2(floor(t), seed)), rgH(vec2(floor(t) + 1.0, seed)), smoothstep(0.2, 0.8, fract(t)));
}
// what a drop shows: d = the offset from its middle over its radius (y down), sd = how far out (1 = its edge),
// at = where the lights it bends are, bandc and lit = its band and how much of it is there
vec3 rgLens(vec2 d, float sd, vec2 at, vec3 bandc, float lit) {
  vec3 col = rgLights(at) * 1.4 + bandc * 0.03;
  col += bandc * smoothstep(0.6, 0.98, sd) * (0.12 + 0.88 * clamp(0.5 + 0.6 * d.y, 0.0, 1.0)) * lit;
  col += (bandc * 0.5 + 0.3) * smoothstep(0.3, 0.1, length(d + vec2(0.3, 0.4))) * (0.5 + 0.5 * lit);
  return col;
}
// the running drops of one size: xyz = their light, w = how much of the glass behind they cover
vec4 rgLayer(vec2 p, float n, float tt, float seed) {
  vec2 g = vec2(p.x * n + seed * 7.3, p.y * n * 0.35);
  float gy = g.y;                                                   // the place on the glass
  float cx = floor(g.x);
  float hc = rgH(vec2(cx, seed));
  g.y -= tt * (0.5 + 0.8 * hc) + hc * 17.0;
  float row = floor(g.y);
  float h = rgH(vec2(cx + seed * 13.0, mod(row, 512.0)));
  float band = floor(h * 3.0);
  ${BAND_LVL}
  vec3 bandc = ${BAND3};
  float fy = fract(g.y);
  // the way the water takes down this strip of glass: straight runs and jogs to the side, the same for every drop
  float ps = hc * 61.0 + seed * 9.0;
  float ox = (rgP(gy * 1.6, ps) - 0.5) * 0.3 + (rgP(gy * 5.3, ps + 3.0) - 0.5) * 0.1;
  float dx = fract(g.x) - 0.5 - ox;
  float dy = (fy - 0.78) / 0.35;
  float s = 0.1 + 0.07 * fract(h * 3.7) + 0.05 * lvl + 0.06 * env;
  float lit = min(1.3, 0.3 + 0.6 * lvl + 0.7 * env);
  // the drop, where the way is at its own height: taller than wide, a little lopsided
  float gc = gy - (fy - 0.78);
  float hx = fract(g.x) - 0.5 - (rgP(gc * 1.6, ps) - 0.5) * 0.3 - (rgP(gc * 5.3, ps + 3.0) - 0.5) * 0.1;
  float sd = length(vec2(hx * 1.2, dy * (dy < 0.0 ? 0.5 : 0.85))) / s * (1.0 + 0.08 * sin(2.0 * atan(dy, hx) + h * 40.0));
  float m = smoothstep(1.0, 0.85, sd);
  vec3 col = rgLens(vec2(hx, dy) / s, sd, p - vec2(hx, dy) * (7.0 / n), bandc, lit);
  // the rivulet it leaves: a long thread of water up the glass that swells and narrows on its way. It bends the
  // lights behind it sideways; its edges and a line along it take the band's light
  float up = clamp(fy / 0.78, 0.0, 1.0);
  float tw = s * (0.5 + 0.22 * up) * (0.5 + 0.5 * rgP(gy * 7.0, ps + 7.0));
  float u = dx / tw;
  float tm = smoothstep(1.0, 0.8, abs(u)) * step(fy, 0.78) * smoothstep(0.0, 0.2, up);
  vec3 tcol = rgLights(p - vec2(dx * 9.0 / n, 0.0)) * 1.3 + bandc * (0.03
    + (smoothstep(0.5, 0.95, abs(u)) * 0.35 + smoothstep(0.35, 0.0, abs(u + 0.35)) * 0.25) * lit * (0.4 + 0.6 * up));
  float there = step(0.58, fract(h * 5.3));
  return there * vec4(m * col + (1.0 - m) * tm * tcol, m + (1.0 - m) * tm * 0.85);
}
// the still droplets
vec4 rgStill(vec2 p) {
  vec2 g = p * 15.0;
  float h = rgH(floor(g) + 71.0);
  float band = floor(h * 3.0);
  ${BAND_LVL}
  vec2 d = fract(g) - 0.5 - (vec2(fract(h * 7.3), fract(h * 13.7)) - 0.5) * 0.5;
  float s = 0.05 + 0.17 * fract(h * 3.7) * fract(h * 3.7);
  d *= vec2(0.85 + 0.4 * fract(h * 9.1), 0.7 + 0.3 * fract(h * 11.3));
  d.y *= d.y < 0.0 ? 1.0 : 0.8 + 0.4 * fract(h * 17.9);
  float sd = length(d) / s * (1.0 + 0.1 * sin(2.0 * atan(d.y, d.x) + h * 40.0));
  float m = smoothstep(1.0, 0.8, sd) * step(0.4, fract(h * 5.3));
  return m * vec4(rgLens(d / s, sd, p - d * 0.45, ${BAND3}, 0.25 + 0.6 * lvl + 0.6 * env), 1.0);
}
shader_body {
  ${f02P}
  vec3 ch = rgLights(p);
  vec4 l = rgStill(p);
  ch = ch * (1.0 - l.w) + l.xyz * 0.8;
  l = rgLayer(p, 12.0, q13 * 0.6, 3.0);
  ch = ch * (1.0 - l.w) + l.xyz * 0.7;
  l = rgLayer(p, 7.5, q13 * 0.8, 2.0);
  ch = ch * (1.0 - l.w) + l.xyz * 0.85;
  l = rgLayer(p, 4.5, q13, 1.0);
  ch = ch * (1.0 - l.w) + l.xyz;
  ${tail(C, 'uv.y', '0.3 + 0.3 * uv.y')}
}`;

  // -- Snow Flurry: snow falls in six layers; the near flakes are six-armed stars that turn, the far ones dots. The
  //    snare sends gusts across (q14), the music's level sets the fall (q13); a drift lies at the bottom.
  const f02SnowComp = (C) => `
${f02H2('sf')}
shader_body {
  ${f02P}
  float px = fwidth(p.x) + 1e-5;
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 6; i++) {
    float L = float(i);
    float n = 3.0 + L * 2.2;
    float sp = 1.0 / (1.0 + L * 0.5);
    vec2 g = p * n + vec2(L * 17.3 - q14 * sp * n * 0.2 + 0.4 * sin(q12 * 0.7 + L), -q13 * sp * n * 0.25 + L * 9.1);
    vec2 c = floor(g);
    vec2 f = fract(g) - 0.5;
    float h = sfH(mod(c, 256.0) + L * 31.0);
    float band = floor(h * 3.0);
    ${BAND_LVL}
    vec2 o = (vec2(fract(h * 7.31), fract(h * 13.7)) - 0.5) * 0.4;
    o.x += 0.1 * sin(q12 * 1.5 + h * 40.0);
    vec2 d = f - o;
    float dl = length(d);
    float s = min(0.2, (0.09 + 0.07 * fract(h * 3.7)) * (0.8 + 0.5 * lvl + 0.7 * env));
    float turn = atan(d.y, d.x) + q12 * (fract(h * 9.0) - 0.5) * 3.0 + h * 6.0;
    float arm = pow(abs(cos(turn * 3.0)), 8.0);
    float edge = L < 2.5 ? s * (0.28 + 0.72 * arm) : s * 0.55;
    float flake = smoothstep(edge, edge * 0.6, dl) + 0.25 * exp(-dl * dl / (s * s * 1.5));
    flake *= step(0.35 + 0.04 * L, fract(h * 5.3));
    float tw = 0.7 + 0.3 * sin(q12 * 5.0 + h * 90.0);
    ch += flake * tw * (1.0 - L * 0.1) * (0.35 + 0.7 * lvl + 0.9 * env) * ${BAND3};
  }
  float yb = 0.5 * aspect.y / ${SHORT} - 0.09 - 0.03 * sin(p.x * 3.0 + 1.0) - 0.015 * sin(p.x * 7.0 + q12 * 0.3);
  float bank = smoothstep(0.0, px * 1.5, p.y - yb);
  vec3 bc = vec3(0.15 + 0.5 * q29 + 0.5 * q10, 0.12 + 0.4 * q27 + 0.3 * q15, 0.2 + 0.4 * q28) * (0.25 + 0.75 * exp(-(p.y - yb) * 16.0));
  ch = mix(ch, bc, bank);
  ${tail(C, 'uv.y * 1.2', '0.35 + 0.3 * uv.y')}
}`;

  // -- Cloud Deck: a flight above a sea of clouds toward a low sun. The billows are lit from the sun's side; the lows
  //    fill them, the mids light their sunward edges, the highs draw wisps between them and streaks in the sky.
  const f02CloudComp = (C) => `
${f02Noise('cd')}
shader_body {
  vec2 p = (uv - vec2(0.5, 0.4)) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float sky = 1.0 - smoothstep(0.0, 0.004, p.y);
  float t = 0.5 / max(p.y, 0.004);
  vec2 w = vec2(p.x * t, t) * 0.55 + vec2(q12 * 0.3, q13);
  float f = cdF(w);
  float f2 = cdF(w + vec2(0.0, 0.16));
  float dens = smoothstep(0.38 - 0.1 * q29, 0.7, f);
  float lit = clamp((f - f2) * 7.0 + 0.45, 0.0, 1.0);
  float wisp = smoothstep(0.55, 0.78, cdN(w * 6.0 + vec2(-q12, q13 * 2.0))) * (1.0 - dens) * clamp(1.5 - t * 0.2, 0.0, 1.0);
  float fade = exp(-t * 0.07) * (1.0 - sky);
  vec3 ch = vec3(dens * (0.25 + 0.6 * lit) * (0.4 + 0.9 * q29 + 0.6 * q10), dens * pow(lit, 3.0) * (0.3 + 1.0 * q27 + 0.8 * q15),
                 wisp * (0.2 + 0.8 * q28 + 0.8 * q16)) * fade;
  vec2 sc = vec2(0.25 * sin(q12 * 0.1), -0.035);
  float ds = length(p - sc);
  float sr = 0.065 * (1.0 + 0.12 * q10);
  float disc = 1.0 - smoothstep(sr, sr + 1.5 * px, ds);
  float cirrus = smoothstep(0.5, 0.8, cdN(vec2(p.x * 3.0 + q12 * 0.25, p.y * 16.0 + 4.0)));
  ch += sky * (vec3(1.0, 0.65, 0.25) * (disc * (0.7 + 0.6 * q29) + 0.01 * (0.4 + q29 + q10) / (ds * ds + 0.02)) + vec3(0.0, 0.1, 0.5) * cirrus * (0.2 + 0.7 * q28 + 0.5 * q16));
  float hzg = exp(-abs(p.y) * 22.0);
  ${tail(C, '0.5 - p.y * 1.5', '0.45 - p.y * 0.6', 'col += (' + C('night') + ' * 0.7 + ' + C('amber') + ' * 0.3 * q8) * hzg;')}
}`;

  // -- Moon Swell: open sea at night. Three trains of waves, one per band, run toward the viewer and are pushed on
  //    by their onsets (q11, q14, q17); the moon lays a road of light on the water that the waves break up.
  const f02SwellComp = (C) => `
float msCrest(float a, float sharp) { return pow(0.5 + 0.5 * sin(a), sharp) * clamp(1.3 - fwidth(a) * 0.7, 0.0, 1.0); }
shader_body {
  vec2 p = (uv - vec2(0.5, 0.42)) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float sea = smoothstep(0.0, 0.003, p.y);
  float t = 0.6 / max(p.y, 0.003);
  vec2 w = vec2(p.x * t, t);
  float a1 = dot(w, vec2(0.25, 1.0)) * 1.1 + q11;
  float a2 = dot(w, vec2(-0.5, 1.0)) * 2.6 + q14;
  float a3 = dot(w, vec2(0.9, 0.7)) * 6.5 + q17;
  float a4 = dot(w, vec2(-0.8, 0.9)) * 9.0 + q17 * 1.3;
  float c1 = msCrest(a1, 5.0), c2 = msCrest(a2, 7.0), c3 = msCrest(a3, 4.0) * msCrest(a4, 4.0);
  float slope = cos(a1) * (0.5 + q29) + 0.6 * cos(a2) * (0.4 + q27) + 0.3 * cos(a3);
  float road = exp(-pow((p.x + 0.03 * slope) / (0.035 + 0.5 * p.y), 2.0));
  float fade = exp(-t * 0.045) * sea;
  vec3 ch = vec3(c1 * (0.3 + 0.9 * q29 + 0.7 * q10), c2 * (0.25 + 0.9 * q27 + 0.7 * q15), c3 * 2.0 * (0.3 + q28 + 0.8 * q16)) * fade * (0.45 + 1.4 * road);
  ch += vec3(0.5, 0.45, 0.6) * road * sea * (0.2 + 0.5 * max(slope, 0.0)) * exp(-t * 0.02) * (0.4 + 0.6 * q29);
  float dm = length(p - vec2(0.0, -0.2));
  float mr = 0.06 * (1.0 + 0.08 * q10);
  ch += (1.0 - sea) * vec3(0.5, 0.5, 0.65) * ((1.0 - smoothstep(mr, mr + 1.5 * px, dm)) * (0.4 + 0.25 * q29 + 0.25 * q10) + 0.004 * (0.4 + q29) / (dm * dm + 0.02));
  ${STARS('1.0 - sea', 'star')}
  float hzg = exp(-abs(p.y) * 30.0);
  ${tail(C, '0.5 - p.y * 1.5', '0.45 - p.y * 0.6', 'col += ' + C('night') + ' * 0.6 * hzg + ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Maelstrom: water turning into a pit. Three sets of spiral arms (two, three and five, one set per band) wind
  //    inward and are pushed round by their onsets (q11, q14, q17); flecks of foam ride along, and the eye in the
  //    middle opens with the kick.
  const f02MaelComp = (C) => `
${f02H2('ml')}
shader_body {
  ${f02P}
  float r = length(p) + 1e-4, th = atan(p.y, p.x);
  float u = log(r);
  float a1 = 2.0 * th + 7.0 * u - q11;
  float a2 = 3.0 * th + 12.0 * u - q14;
  float a3 = 5.0 * th + 22.0 * u - q17;
  float fine = clamp(r * 9.0, 0.0, 1.0);
  float foam = 0.6 + 0.4 * sin(31.0 * u + 3.0 * th + q12 * 2.0) * sin(8.0 * th - 17.0 * u - q12);
  vec3 ch = vec3((pow(0.5 + 0.5 * sin(a1), 3.0) + 0.6 * (1.0 - smoothstep(0.02, 0.1, abs(sin(0.5 * a1))))) * (0.3 + 0.9 * q29 + 0.7 * q10),
                 (pow(0.5 + 0.5 * sin(a2), 5.0) + 0.6 * (1.0 - smoothstep(0.03, 0.12, abs(sin(0.5 * a2))))) * (0.25 + 0.9 * q27 + 0.8 * q15),
                 pow(0.5 + 0.5 * sin(a3), 9.0) * fine * (0.3 + q28 + 0.9 * q16)) * foam;
  float eye = 0.05 + 0.025 * q10;
  float pit = smoothstep(eye, 0.32, r);
  ch *= pit * (0.45 + 0.55 * pit);
  ch += vec3(0.6, 0.25, 0.5) * (1.0 - smoothstep(0.0, 0.01, abs(r - eye))) * (0.4 + q10);
  vec2 fg = vec2(u * 5.0, (th + 2.2 * u - q12 * 0.5) / ${TAU} * 30.0);
  float fh = mlH(vec2(floor(fg.x), mod(floor(fg.y), 30.0)));
  vec2 ff = fract(fg) - 0.5 - (vec2(fract(fh * 7.3), fract(fh * 13.7)) - 0.5) * 0.6;
  float fleck = smoothstep(0.16, 0.06, length(ff)) * step(0.6, fh) * fine;
  ch.b += fleck * (0.3 + 0.8 * q28 + 1.2 * q16 * fract(fh * 31.0));
  ${tail(C, 'r * 1.5', '0.2 + r * 0.5')}
}`;

  // -- Fog Lanterns: six lanterns over still water in drifting fog, two per band. Each glows with its band; the fog
  //    spreads the glow and hides the lamp itself, and the water below carries each light as a shimmering column.
  const f02FogComp = (C) => `
${f02Noise('fl')}
shader_body {
  ${f02P}
  float ax = aspect.x / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float wl = 0.2;                                                            // the waterline
  float fog1 = flF(vec2(p.x * 1.3 + q12 * 0.5, p.y * 4.0 + 3.0));
  float fog2 = flF(vec2(p.x * 2.1 - q12 * 0.8 + 9.0, p.y * 6.0 - q12 * 0.1));
  float fog = smoothstep(0.42, 0.85, 0.6 * fog1 + 0.5 * fog2 + 0.1 * q10);
  float water = smoothstep(wl, wl + 0.004, p.y);
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 6; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float h = fract(k * 0.618 + 0.2);
    vec2 c = vec2((k - 2.5) / 3.0 * 0.5 * ax + 0.03 * sin(q12 * 0.9 + k * 2.0), -0.14 + 0.26 * (h - 0.5) + 0.02 * sin(q12 * 1.3 + k));
    vec2 d = p - c;
    float d2 = dot(d, d), dl = sqrt(d2);
    float sz = 0.022 * (1.0 + 0.3 * lvl + 0.5 * env);
    float core = 1.0 - smoothstep(sz, sz + 1.5 * px, dl);
    float ring = 1.0 - smoothstep(0.0, 0.0035, abs(dl - sz * 1.7));
    float glow = (0.004 + 0.012 * lvl + 0.014 * env) / (d2 + 0.008) * (0.2 + 0.8 * fog);
    float lamp = ((core * (0.8 + lvl + env) + 0.5 * ring * (0.4 + env)) * (1.0 - 0.35 * fog) + 0.5 * glow) * (1.0 - water);
    float my = p.y - (2.0 * wl - c.y);
    float col2 = exp(-d.x * d.x / (0.0004 + 0.003 * max(my + 0.3, 0.0) * (0.3 + lvl))) * exp(-abs(my) * 3.5) * (0.5 + 0.5 * sin(p.y * 150.0 + q12 * 8.0 + k * 2.0 + 30.0 * d.x));
    ch += (lamp + water * col2 * (0.4 + 0.9 * lvl + 0.8 * env)) * ${BAND3};
  }
  ch += fog * vec3(0.025, 0.02, 0.04) * (1.0 - 0.5 * water);
  ch.b += smoothstep(0.55, 0.8, fog2) * 0.2 * (q28 + q16) * (1.0 - water);
  float hzg = exp(-abs(p.y - wl) * 40.0);
  ${tail(C, 'uv.y', '0.4 - p.y * 0.4', 'col += ' + C('night') + ' * 0.5 * hzg;')}
}`;

  // -- Cascade: a waterfall in two steps at night (owner, 2027-01-01: "should look more like a waterfall"; it was
  //    coloured dabs under a bright bar). A dark cliff with firs on its edge; the river comes over the lip as one
  //    white body of water, breaks on a ledge and goes down wider into a pool that mirrors it. What makes it fall:
  //    every pattern is a function of the time the water has been falling (sqrt of the depth) minus the run q13, so it
  //    starts slowly at each lip, speeds up and is drawn out into strands. The lows widen the water, each kick sends
  //    a surge down both steps (q11: its age) and throws up mist, the mids and the snare light the strands and the
  //    mist in colour, the highs glitter as spray and on the pool.
  const f02FallComp = (C) => `
${f02Noise('wf')}
// the body of water at x after falling for \`f\`: 0 a gap .. 1 white
float wfBody(float x, float f, float run) {
  float t = f - run;
  float w = x + 0.012 * (wfN(vec2(x * 14.0, t * 2.0)) - 0.5);
  float a = wfN(vec2(w * 17.0, t * 2.1)), b = wfN(vec2(w * 48.0 + 9.0, t * 3.4)), c = wfN(vec2(w * 120.0 + 31.0, t * 5.5));
  float s = wfN(vec2(w * 70.0, 3.5));
  return 0.36 * a + 0.3 * b + 0.18 * c + 0.16 * s;
}
shader_body {
  ${f02P}
  float tall = max(1.0, aspect.y / ${SHORT});
  vec2 q = vec2(p.x, p.y / mix(1.0, tall, 0.7));
  float px = fwidth(q.y) + 1e-5;
  float loud = min(1.0, q29 + 0.4 * q10);
  float lip = -0.29 + 0.016 * wfN(vec2(q.x * 9.0, 2.0));
  float ledge = 0.02 + 0.07 * (wfN(vec2(q.x * 7.0 + 4.0, 8.0)) - 0.4);
  float pool = 0.32;

  // sky, and firs on the edge of the cliff
  vec3 col = mix(${C('night')}, ${C('blue')}, 0.1 + 0.22 * smoothstep(-0.5, -0.25, q.y));
  vec2 sc = floor(p * 60.0);
  float st = wfH(sc);
  col += ${C('white')} * step(0.975, st) * smoothstep(0.25, 0.0, length(fract(p * 60.0) - 0.5)) * (0.25 + 0.6 * q28 * fract(st * 91.0));
  float away = smoothstep(0.16, 0.75, abs(q.x - 0.01));
  float edge = lip - 0.005 - 0.1 * away - 0.03 * wfN(vec2(q.x * 6.0, 5.0)) * smoothstep(0.2, 0.3, abs(q.x));
  float firs = 0.0;
  for (int i = 0; i < 2; i++) {
    float k = float(i);
    float n = 15.0 + 9.0 * k;
    float c = floor(q.x * n + 0.37 * k);
    float u = fract(q.x * n + 0.37 * k) - 0.5;
    float h = (0.05 + 0.06 * wfH(vec2(c, 7.0 + k))) * smoothstep(0.24, 0.34, abs((c + 0.5 - 0.37 * k) / n));
    float up = (edge + 0.015 - q.y) / max(h, 1e-3);                 // 0 at the foot .. 1 at the tip
    float wide = (1.0 - up) * (0.3 + 0.16 * abs(fract(up * 5.0) - 0.5) * 2.0);
    firs = max(firs, (1.0 - smoothstep(wide - 0.05, wide + 0.05, abs(u))) * step(0.0, up) * step(up, 1.0) * step(0.01, h));
  }
  col = mix(col, ${C('ink')} * 0.35, firs);

  // the cliff: rock in blocks, lit from the water
  float cliff = smoothstep(edge - px, edge + px, q.y);
  vec2 rk = vec2(q.x * 7.0, q.y * 4.5);
  float r0 = wfF(rk), r1 = wfF(rk + vec2(0.12 * sign(q.x), -0.16));
  float lay = q.y * 13.0 + 1.6 * wfN(vec2(q.x * 5.0, 3.0)) + 0.5 * wfN(q * 26.0), row = floor(lay);      // layers of rock, split across
  float split = q.x * (5.0 + 4.0 * wfH(vec2(row, 1.0))) + wfH(vec2(row, 2.0)) * 9.0 + 0.3 * wfN(q * 22.0 + 7.0);
  float crack = min(smoothstep(0.0, 0.16, fract(lay)), smoothstep(0.0, 0.05, abs(fract(split) - 0.5)));
  r0 = mix(r0, wfH(vec2(row, floor(split + 0.5))), 0.4);
  float face = clamp(0.3 + 2.2 * (r0 - r1) + 0.35 * (1.0 - smoothstep(0.1, 0.4, fract(lay))), 0.0, 1.0);
  float near = exp(-max(abs(q.x) - 0.2, 0.0) * 4.0);
  vec3 rock = mix(${C('night')} * 0.6, mix(${C('blue')}, ${C('violet')}, r0) * 0.5, face * (0.18 + 0.6 * near * (0.5 + 0.5 * loud))) * (0.55 + 0.45 * crack);
  col = mix(col, rock, cliff);

  // the two steps of the water
  float d1 = max(q.y - lip, 0.0), d2 = max(q.y - ledge, 0.0);
  float f1 = sqrt(d1) * 1.7, f2 = 0.35 + sqrt(d2) * 1.7;
  float side = sign(q.x);
  float w1 = 0.15 + 0.05 * loud + 0.05 * d1 + 0.035 * (wfN(vec2(side * 3.0 + 9.0, (f1 - q13) * 3.0)) - 0.5) + 0.022 * (wfN(vec2(side * 5.3, q.y * 17.0)) - 0.5) + 0.02 * (wfN(vec2(side * 3.7 + 20.0, (f1 - q13) * 9.0)) - 0.5);
  float w2 = 0.27 + 0.07 * loud + 0.08 * d2 + 0.04 * (wfN(vec2(side * 7.0 + 9.0, (f2 - q13) * 3.0)) - 0.5) + 0.022 * (wfN(vec2(side * 2.3, q.y * 17.0)) - 0.5) + 0.02 * (wfN(vec2(side * 4.7 + 20.0, (f2 - q13) * 9.0)) - 0.5);
  float b1 = wfBody(q.x, f1, q13), b2 = wfBody(q.x + 3.0, f2, q13);
  // rocks that stand out of the ledge part the lower step; loud music covers them
  float part = smoothstep(0.66 + 0.16 * loud, 0.74 + 0.16 * loud, wfN(vec2(q.x * 11.0 + 1.5, 4.0)) + 0.1 * (b2 - 0.5));
  float in1 = smoothstep(lip - px, lip + px, q.y) * (1.0 - smoothstep(w1 - 0.025, w1, abs(q.x))) * (1.0 - smoothstep(ledge - 0.004, ledge + 0.01, q.y));
  float in2 = smoothstep(ledge - 0.004, ledge + 0.008, q.y) * (1.0 - smoothstep(w2 - 0.03, w2, abs(q.x))) * (1.0 - smoothstep(pool, pool + 0.008, q.y)) * (1.0 - part);
  float body = in1 > in2 ? b1 : b2, in12 = max(in1, in2);
  float age = q11 * 1.7;
  float surge = (in1 > in2 ? exp(-dot((f1 - age) * 5.0, (f1 - age) * 5.0)) : exp(-dot((f2 + 0.55 - age) * 5.0, (f2 + 0.55 - age) * 5.0))) * exp(-q11 * 0.9);
  float white = smoothstep(0.36, 0.72, body + 0.14 * surge + 0.05 * loud);
  vec3 wet = mix(${C('blue')} * 0.45, ${C('cyan')} * 0.75, smoothstep(0.25, 0.55, body));
  vec3 water = mix(wet, mix(${C('cyan')}, ${C('white')}, 0.88), white * (0.72 + 0.25 * loud + 0.3 * surge));
  water = mix(water, ${C('magenta')}, smoothstep(0.5, 0.7, wfN(vec2(q.x * 30.0 + 50.0, (f1 - q13) * 1.5))) * (0.1 + 0.25 * q27 + 0.35 * q15) * (1.0 - 0.5 * white));
  // the smooth, dark bend at each lip, before the water breaks up
  water = mix(water, mix(${C('blue')}, ${C('cyan')}, 0.55), 0.75 * exp(-d1 * 45.0) * in1);
  col = mix(col, water, in12 * (0.72 + 0.28 * white));
  col += ${C('cyan')} * 0.5 * (1.0 - smoothstep(0.0, 0.004 + px, abs(q.y - lip))) * (1.0 - smoothstep(w1 - 0.03, w1, abs(q.x)));

  // foam where the water strikes the ledge
  float fo = wfF(vec2(q.x * 20.0, (q.y - ledge) * 24.0 + q13 * 1.6));
  float foam1 = exp(-abs(q.y - ledge + 0.006) * (52.0 - 20.0 * q10)) * (1.0 - smoothstep(w1 - 0.02, w1 + 0.09, abs(q.x)));
  col = mix(col, mix(${C('cyan')}, ${C('white')}, 0.75), clamp(foam1 * smoothstep(0.22, 0.6, fo + 0.25 * foam1) * 0.95, 0.0, 1.0));

  // the pool: the falls mirrored in it, broken up by rings that run out from their foot
  float dp = q.y - pool;
  float inPool = smoothstep(0.0, 0.004, dp);
  float z = 1.0 / (max(dp, 0.0) + 0.05);
  float rip = wfN(vec2(q.x * z * 1.6 + 0.37 * z, z * 1.5 + q13 * 1.4)) * 0.6 + wfN(vec2(q.x * z * 4.0 + 7.0, z * 3.5 + q13 * 2.2)) * 0.4;
  float mx = q.x + (rip - 0.5) * 0.14;
  float mir = (1.0 - smoothstep(w2 - 0.1, w2 + 0.08, abs(mx))) * exp(-max(dp, 0.0) * 5.5);
  vec3 pc = mix(${C('night')}, ${C('blue')}, 0.16 + 0.25 * rip * near);
  pc += mix(${C('blue')}, ${C('cyan')}, rip) * mir * (0.35 + 0.35 * loud) * (0.4 + 1.0 * rip);
  pc += ${C('white')} * smoothstep(0.7, 0.86, rip) * (0.1 + 0.25 * mir + 0.5 * q16 * near + 0.2 * q28);
  pc = mix(pc, mix(${C('cyan')}, ${C('white')}, 0.7), exp(-max(dp, 0.0) * 30.0) * smoothstep(0.3, 0.6, rip + 0.25) * (1.0 - smoothstep(w2, w2 + 0.1, abs(q.x))) * 0.85);
  col = mix(col, pc, inPool);

  // boulders in the pool and at its banks
  for (int i = 0; i < 7; i++) {
    float k = float(i);
    float s = i < 4 ? -1.0 : 1.0;
    vec2 c = vec2(s * (0.36 + 0.14 * mod(k, 4.0) + 0.05 * wfH(vec2(k, 1.0))), pool + 0.01 + 0.07 * wfH(vec2(k, 2.0)) + 0.025 * mod(k, 4.0));
    vec2 v = (q - c) / (vec2(0.085, 0.05) * (0.8 + 0.7 * wfH(vec2(k, 3.0))));
    float e = length(v) + 0.3 * (wfN(q * 22.0 + k * 9.0) - 0.5);
    float on = (1.0 - smoothstep(0.96, 1.02, e)) * (1.0 - smoothstep(0.35, 0.5, v.y));
    float lit = clamp(0.25 - 0.55 * v.y - 0.45 * s * v.x, 0.0, 1.0);
    col = mix(col, mix(${C('night')} * 0.5, mix(${C('blue')}, ${C('cyan')}, 0.3) * 0.55, lit * lit * (0.5 + 0.5 * loud)) * (0.7 + 0.5 * wfN(q * 60.0)), on);
  }

  // mist: it billows up from the foot of the falls, higher on the kick, and drifts off
  float mi = wfF(vec2(q.x * 4.5 + 0.25 * q12, q.y * 5.5 + q13 * 0.45));
  float high = 0.055 + 0.05 * loud + 0.06 * q10;
  float my = q.y < pool ? exp(-(pool - q.y) / high) : exp(-dp * 16.0);
  float mist = my * smoothstep(0.2, 0.7, mi + 0.25 * my) * (1.0 - smoothstep(w2 - 0.05, w2 + 0.3, abs(q.x)));
  vec3 mc = mix(mix(${C('blue')}, ${C('white')}, 0.6), ${C('magenta')}, 0.12 + 0.3 * q15);
  col = mix(col, mc, clamp(mist * 0.85, 0.0, 0.85));

  // spray: drops thrown up from the foot
  for (int i = 0; i < 18; i++) {
    float k = float(i);
    float ph = q12 * (1.6 + wfH(vec2(k, 11.0))) + wfH(vec2(k, 12.0));
    float n = floor(ph); ph -= n;
    vec2 c = vec2((wfH(vec2(k, n)) - 0.5) * 2.0 * w2, pool);
    c += vec2((wfH(vec2(n, k + 40.0)) - 0.5) * 0.16 * ph, -4.0 * (0.05 + 0.1 * wfH(vec2(n + 5.0, k))) * ph * (1.0 - ph));
    col += ${C('white')} * smoothstep(0.0045, 0.0015, length(q - c)) * (0.25 + 0.5 * q28 + 0.8 * q16) * (1.0 - ph);
  }
  col += ${C('amber')} * q8 * 0.12 * mist;
  ret = mix(clamp(col, 0.0, 1.0), ${C('white')}, q9);
}`;

  // -- Frost Fern: ice crystals on a dark pane, each a six-armed fern with side branches. A crystal belongs to one
  //    band and grows as far as that band is loud, with a spurt on its onset; the hats set the pane glittering.
  const f02FrostComp = (C) => `
${f02H2('ff')}
// distance to one arm of a fern (folded: q.x along the spine, q.y >= 0)
float ffArm(vec2 q, float len) {
  float d = q.x < len ? abs(q.y) : length(q - vec2(len, 0.0));
  float pd = len / 5.0;
  for (int j = 0; j < 3; j++) {
    float xk = (floor(q.x / pd) - float(j) + 0.5) * pd;
    if (xk > 0.0 && xk < len) {
      vec2 v = q - vec2(xk, 0.0);
      vec2 r = vec2(v.x * 0.5 + v.y * 0.8660254, -v.x * 0.8660254 + v.y * 0.5);
      float bl = 0.55 * (len - xk);
      d = min(d, r.x < 0.0 ? length(r) : (r.x < bl ? abs(r.y) : length(r - vec2(bl, 0.0))));
    }
  }
  return d;
}
shader_body {
  ${f02P}
  float px = fwidth(p.x) + 1e-5;
  vec2 g = p * 2.3;
  g.x += 0.5 * mod(floor(g.y), 2.0);
  vec2 cid = floor(g);
  float h = ffH(cid + 5.0);
  float band = mod(cid.x + cid.y * 2.0 + 300.0, 3.0);
  ${BAND_LVL}
  vec2 d = (fract(g) - 0.5 - (vec2(fract(h * 7.31), fract(h * 13.7)) - 0.5) * 0.16) / 2.3;
  float r = length(d);
  float turn = atan(d.y, d.x) + h * 6.0 + q12 * (fract(h * 5.0) - 0.5);
  turn = mod(turn, 1.0471976) - 0.5235988;
  vec2 q = r * vec2(cos(turn), abs(sin(turn)));
  float len = min(0.17, 0.07 + 0.04 * fract(h * 3.3) + 0.09 * lvl + 0.06 * env);
  float dist = ffArm(q, len);
  float w = 0.0018 + 0.002 * lvl;
  float line = 1.0 - smoothstep(w, w + px, dist);
  float glow = exp(-dist * dist / 0.00012);
  float hub = 1.0 - smoothstep(0.007, 0.007 + px, r);
  vec3 ch = ((line + hub) * (0.5 + 0.8 * lvl + 0.8 * env) + glow * 0.3 * (0.3 + lvl + env)) * ${BAND3};
  vec2 sg2 = p * 46.0;
  float sh2 = ffH(floor(sg2));
  float spark = smoothstep(0.12, 0.0, length(fract(sg2) - 0.5 - (vec2(fract(sh2 * 7.3), fract(sh2 * 13.7)) - 0.5) * 0.7)) * step(0.8, sh2);
  ch.b += spark * (0.12 + 0.4 * q28 + 1.3 * q16 * step(0.5, fract(sh2 * 31.0 + q17 * 0.381)));
  ${tail(C, 'h', '0.3 + 0.3 * uv.y')}
}`;

  // ---- 1.9.0, f03: architecture ----------------------------------------
  // ---- architecture and cities (f03) --------------------------------------------------------------------------------
  // Eight scenes drawn in the composite alone. p: from the centre, shorter side = 1, y down; px: one pixel in p.
  const f03P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};\n  float px = fwidth(p.x) + 1e-5;`;
  const f03Cnt = 'float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);';
  // the onsets counted per band (q11, q14, q17), so that a hit can pick other windows, panes, coffers
  const f03Counts = 'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64; a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;';

  // -- Night Skyline: three rows of houses, the far ones tall and dim. Every window belongs to one band: the louder
  //    the band, the more of its windows are lit, and each onset lights other ones. The town drifts past (q13).
  const f03SkylineComp = (C) => `
float skH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
float skH2(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  ${f03P}
  float yy = 0.5 * aspect.y / ${SHORT} - p.y;                               // up from the lower edge
  vec3 ch = vec3(0.3 + 0.6 * q29 + 0.4 * q10, 0.0, 0.1 + 0.3 * q28) * exp(-yy * 3.5) * 0.5;
  float cover = 0.0;
  for (int i = 0; i < 3; i++) {
    float L = float(i);
    float w = 0.09 + 0.035 * L;
    float x = p.x / w + q13 * (0.3 + 0.3 * L) + L * 17.0;
    float cell = floor(x), fx = fract(x);
    float h = skH(cell + L * 91.0), h2 = skH(cell * 1.7 + L * 13.0);
    float h0 = (0.36 - 0.12 * L) + (0.42 - 0.1 * L) * h;                    // the height at rest: which rows of windows the house has
    float height = (0.36 - 0.12 * L) + (0.42 - 0.1 * L) * h * (1.0 + 0.05 * q10);
    float body = smoothstep(0.05, 0.05 + px / w, fx) * smoothstep(0.05, 0.05 + px / w, 1.0 - fx) * smoothstep(0.0, px, height - yy);
    float ncol = 3.0 + floor(h2 * 3.0);
    float fh = 0.03 + 0.006 * L;
    float wx = (fx - 0.05) / 0.9 * ncol, wy = yy / fh;
    float hw = skH2(vec2(cell * 7.0 + floor(wx), floor(wy) + L * 50.0));
    float band = floor(hw * 3.0);
    ${BAND_LVL}
    ${f03Cnt}
    float on = step(fract(hw * 17.3), 0.1 + 0.75 * lvl);
    float flare = env * step(0.6, fract(hw * 7.0 + cnt * 0.381));
    float win = smoothstep(0.2, 0.3, fract(wx)) * smoothstep(0.2, 0.3, 1.0 - fract(wx)) * smoothstep(0.25, 0.35, fract(wy)) * smoothstep(0.2, 0.3, 1.0 - fract(wy)) * step(floor(wy) + 1.5, h0 / fh);   // whole rows only: no sliver of a row under the roof
    vec3 c = win * (on * (0.35 + 0.6 * lvl) + 1.1 * flare) * (0.5 + 0.25 * L) * ${BAND3} + vec3(0.02, 0.02, 0.035) * L;
    // a light on some roofs, blinking with the hats
    vec2 bd = vec2((fx - 0.5) * w, yy - height - 0.012);
    ch.z += (1.0 - body) * (1.0 - smoothstep(0.003, 0.006, length(bd))) * step(0.6, h2) * (0.3 + 2.0 * q16);
    ch = mix(ch, c, body);
    cover = max(cover, body);
  }
  ${STARS('1.0 - cover', 'star')}
  ${tail(C, 'yy * 1.2', '0.5 - yy * 0.4', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Arch Corridor: a walk through a row of walls, each with an arched opening (q13 is the way walked). The arch
  //    of every wall glows in its band; on the floor a pool of light lies under each one.
  const f03ArchComp = (C) => `
float acArch(vec2 q) {                                                      // < 0 inside the opening
  q.x = abs(q.x);
  return q.y > 0.9 ? length(q - vec2(0.0, 0.9)) - 0.6 : q.x - 0.6;
}
shader_body {
  ${f03P}
  p.x += 0.04 * sin(q12 * 0.7);
  float fr = fract(q13), base = floor(q13);
  float zf = p.y > 0.002 ? 0.55 / p.y : 1000.0;                             // where the line of sight meets the floor
  vec3 ch = vec3(0.0);
  float acc = 0.0;
  for (int k = 0; k < 18; k++) {
    float z = (float(k) + 1.0 - fr) * 0.9;
    if (zf < z) break;
    vec2 q = vec2(p.x * z, 0.55 - p.y * z);
    float d = acArch(q);
    float pw = px * z;
    float a = smoothstep(-pw, pw, d);
    if (a > 0.0) {
      float band = mod(float(k) + base, 3.0);
      ${BAND_LVL}
      float ring = 1.0 - smoothstep(0.1, 0.1 + 2.0 * pw, d);
      float course = 0.5 + 0.5 * step(0.5, fract(q.y * 5.0));
      vec3 c = (ring * (0.3 + 0.9 * lvl + 0.9 * env) + (1.0 - ring) * 0.07 * course * (0.4 + lvl)) * exp(-z * 0.16) * ${BAND3};
      ch += (1.0 - acc) * a * c;
      acc += (1.0 - acc) * a;
      if (acc > 0.995) break;
    }
  }
  if (zf < 900.0 && acc < 0.995) {
    float zi = zf / 0.9 + fr;
    float idx = floor(zi + 0.5);
    float band = mod(idx - 1.0 + base, 3.0);
    ${BAND_LVL}
    float dz = zi - idx;
    float xr = p.x * zf;
    float pool = exp(-dz * dz * 14.0) * (1.0 - smoothstep(0.45, 0.75, abs(xr)));
    float tiles = mod(floor(xr * 2.5) + floor(zi * 4.0), 2.0) * exp(-zf * 0.35);
    ch += (1.0 - acc) * (pool * (0.25 + 0.9 * lvl + 0.8 * env) + tiles * 0.06) * exp(-zf * 0.16) * ${BAND3};
  }
  float far = exp(-dot(p - vec2(0.0, 0.0), p) * 60.0) * (0.1 + 0.3 * q29);
  ch += vec3(far, far * 0.5, far);
  ${tail(C, '0.5 - p.y', '0.4 - p.y * 0.4')}
}`;

  // -- Rose Window: a round window of two rings of petal panes and a ring of roundels, turning slowly. Every pane
  //    is lit by one band, a wave of light runs round, and each onset lights other panes of its band.
  const f03RoseComp = (C) => `
// one ring of panes: x = how much of a pane shows here (0 on the leads), y = its number
vec2 rwRing(float r, float th, float r0, float r1, float N, float off, float px) {
  float a = th * N / ${TAU} + off;
  float f = abs(fract(a) - 0.5);
  float t = clamp((r - r0) / (r1 - r0), 0.0, 1.0);
  float e = (0.44 * sqrt(sin(3.14159 * t)) - f) * ${TAU} * r / N;
  return vec2(smoothstep(0.003, 0.003 + px, e) * (0.5 + 0.5 * smoothstep(0.0, 0.03, e)) * step(r0, r) * step(r, r1), mod(floor(a), N));
}
shader_body {
  ${f03P}
  float r = length(p), th = atan(p.y, p.x) + q12 * 0.15;
  vec2 A = rwRing(r, th, 0.07, 0.23, 8.0, 0.0, px);
  vec2 B = rwRing(r, th, 0.235, 0.39, 16.0, 0.5, px);
  float aC = th * 16.0 / ${TAU};
  float eC = 0.036 - length(vec2((fract(aC) - 0.5) * ${TAU} * r / 16.0, r - 0.435));
  vec2 Cc = vec2(smoothstep(0.0, px, eC) * (0.55 + 0.45 * smoothstep(0.0, 0.02, eC)), mod(floor(aC), 16.0));
  float m = A.x + B.x + Cc.x;
  float id = A.x > 0.0 ? A.y : (B.x > 0.0 ? B.y + 8.0 : Cc.y + 24.0);
  float h = fract(sin(id * 127.1) * 43758.5453);
  float band = mod(id, 3.0);
  ${BAND_LVL}
  ${f03Cnt}
  float sweep = 0.5 + 0.5 * sin(id * 0.7854 - q13);
  float flare = env * step(0.5, fract(h * 7.0 + cnt * 0.381));
  vec3 ch = m * (0.12 + 0.8 * lvl * (0.35 + 0.65 * sweep) + 1.1 * flare) * ${BAND3};
  float boss = 1.0 - smoothstep(0.055, 0.055 + px, r);
  ch += boss * vec3(0.5 + q29 + q10, 0.4 + 0.5 * q27, 0.2);
  float rim = 1.0 - smoothstep(0.004, 0.004 + px, abs(r - 0.487));
  ch += rim * vec3(0.15, 0.15, 0.3) * (1.0 + q28);
  // the light it throws past its rim
  float spill = exp(-max(r - 0.49, 0.0) * 5.0) * step(0.49, r) * 0.22 * (0.6 + 0.4 * sin(th * 8.0 + q12 * 2.0));
  ch += spill * vec3(q29 + q10, q27 + q15, q28 + q16);
  ${tail(C, 'r * 2.0', '0.5 - r * 0.5')}
}`;

  // -- Cable Bridge: a suspension bridge seen from the side, over water. The hangers are strings, each of one
  //    band: they light and swing with it. A pulse runs along the main cable with every kick (q11), lights drive
  //    over the deck (q14), and the water below shows it all again.
  const f03BridgeComp = (C) => `
float bcCable(float x) {
  float ax = abs(x);
  return ax < 0.55 ? -0.28 + 0.36 * (1.0 - ax * ax / 0.3025) : -0.28 + (ax - 0.55) * 0.8;
}
vec3 bcScene(vec2 p, float px) {
  vec3 ch = vec3(0.0);
  float deck = 0.16;
  float sl = abs(p.x) < 0.55 ? 2.38 * p.x : 0.8;
  float dc = abs(p.y - bcCable(p.x)) / sqrt(1.0 + sl * sl);
  float pulse = exp(-pow(fract(abs(p.x) * 0.9 - q11) - 0.5, 2.0) * 50.0);
  float cab = (1.0 - smoothstep(0.004, 0.004 + px, dc)) * step(p.y, deck + 0.01);
  ch.x += cab * (0.3 + 0.7 * q29 + 1.6 * pulse * (0.3 + q10));
  float i = floor(p.x / 0.05 + 0.5);
  float xi = i * 0.05;
  float top = bcCable(xi);
  float t = clamp((p.y - top) / max(deck - top, 0.001), 0.0, 1.0);
  float band = mod(i + 300.0, 3.0);
  ${BAND_LVL}
  float h = fract(sin(i * 127.1) * 43758.5453);
  float dsp = (0.002 + 0.008 * lvl + 0.012 * env) * sin(3.14159 * t) * sin(q13 * (0.7 + 0.6 * h) + h * 40.0);
  float hang = (1.0 - smoothstep(0.0015, 0.0015 + px, abs(p.x - xi - dsp))) * step(top, p.y) * step(p.y, deck) * step(abs(xi), 1.09) * step(0.01, abs(abs(xi) - 0.55));
  ch += hang * (0.25 + 0.9 * lvl + 0.9 * env) * ${BAND3};
  // the towers: two thin legs with cross-ties, drawn as lines like the cables (not as filled blocks)
  float tx = abs(abs(p.x) - 0.55);
  float legs = 1.0 - smoothstep(0.003, 0.003 + px, abs(tx - 0.014));
  float ties = (1.0 - smoothstep(0.002, 0.002 + px, abs(fract(p.y * 7.0 + 0.3) - 0.5) / 7.0)) * step(tx, 0.014);
  float tower = max(legs, ties) * step(-0.31, p.y) * step(p.y, 0.3);
  ch.x += tower * (0.3 + 0.6 * q29 + 1.2 * (0.3 + q10) * exp(-pow(fract(p.y * 1.4 + q11) - 0.5, 2.0) * 40.0));
  float dk = 1.0 - smoothstep(0.006, 0.006 + px, abs(p.y - deck - 0.006));
  float car = pow(0.5 + 0.5 * sin(p.x * 30.0 - q14), 20.0);
  ch += dk * (vec3(0.12, 0.25 + 0.5 * q27, 0.12) + vec3(0.0, 0.0, 1.0) * car * (0.3 + q28 + q16));
  return ch;
}
shader_body {
  ${f03P}
  float water = 0.3;
  float dy = p.y - water;
  vec3 ch = dy < 0.0 ? bcScene(p, px)
    : bcScene(vec2(p.x + 0.01 * sin(dy * 90.0 + q12 * 4.0) * (0.4 + q29), water - dy * 2.6), px * 2.6) * 0.45 * exp(-dy * 3.0);
  float hzg = exp(-abs(dy) * 30.0) * 0.25;
  ch += vec3(hzg * (0.3 + q29), 0.0, hzg);
  ${STARS('step(dy, 0.0)', 'star')}
  ${tail(C, '0.5 - p.y', '0.45 - p.y * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Tower Lights: three towers seen from the street, their lines running to one point above. Every column of
  //    windows is a level meter of one band; a wave of light climbs the fronts with every kick (q11), and the
  //    hats and the snare light single windows.
  const f03TowerComp = (C) => `
float twH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
// a front: u across (0..1), hgt up it; pu and pf are a pixel in u and in floors
vec3 twFacade(float u, float hgt, float seed, float ncol, float pu, float pf) {
  float inside = step(0.0, u) * step(u, 1.0);
  float cx = u * ncol, fy = hgt * 7.0 + q13;
  float colm = floor(cx), flo = floor(fy);
  float band = mod(colm + seed, 3.0);
  ${BAND_LVL}
  ${f03Cnt}
  float hc = twH(vec2(colm, seed)), hw = twH(vec2(colm + seed * 9.0, flo));
  float meter = 0.75 + (0.4 + 3.2 * lvl) * (0.6 + 0.4 * hc);
  float on = 1.0 - smoothstep(meter - 0.15, meter, hgt);
  float wave = exp(-pow(hgt - (0.7 + 4.0 * fract(q11)), 2.0) * 3.0);
  float sparkle = env * step(0.7, fract(hw * 7.0 + cnt * 0.381));
  float win = smoothstep(0.18, 0.18 + pu * ncol, fract(cx)) * smoothstep(0.18, 0.18 + pu * ncol, 1.0 - fract(cx))
            * smoothstep(0.22, 0.22 + pf, fract(fy)) * smoothstep(0.22, 0.22 + pf, 1.0 - fract(fy)) * clamp(1.5 - pf * 2.5, 0.0, 1.0);
  return inside * win * (0.05 * step(0.7, hw) + on * (0.3 + 0.6 * lvl) + wave * (0.3 + 0.8 * q10) + sparkle) * ${BAND3};
}
shader_body {
  ${f03P}
  p.x += 0.03 * sin(q12 * 0.6);
  float t = p.y + 0.78;                                                     // 0 at the point all lines run to
  float hgt = 1.0 / max(t, 0.05);
  float u = p.x / t;
  float pf = fwidth(hgt * 7.0), pu = px / t;
  vec3 ch = twFacade(u + 0.5, hgt, 0.0, 9.0, pu, pf);
  ch += 0.45 * twFacade((u + 1.25) / 0.7, hgt * 1.3, 4.0, 6.0, pu / 0.7, pf * 1.3);
  ch += 0.45 * twFacade((u - 0.85) / 0.6, hgt * 1.5, 7.0, 5.0, pu / 0.6, pf * 1.5);
  float edge = 1.0 - smoothstep(0.004, 0.004 + pu, abs(abs(u) - 0.5));
  ch.z += edge * (0.25 + 0.6 * q28);
  float cov = clamp(step(abs(u), 0.5) + step(-1.25, u) * step(u, -0.55) + step(0.85, u) * step(u, 1.45), 0.0, 1.0);
  ch += (1.0 - cov) * vec3(0.25 + 0.5 * q29, 0.0, 0.15) * exp(-max(0.5 - p.y, 0.0) * 4.0) * 0.4;
  ${STARS('1.0 - cov', 'star')}
  ${tail(C, '0.5 - p.y', '0.45 - p.y * 0.4', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Lamp Avenue: a drive down a wet road at night, lamps on both sides (q13 is the way driven). Each lamp
  //    belongs to one band and glows with it; the road shows them again as streaks. Down the middle run arrowheads, a wave of light and studs (see there).
  const f03LampComp = (C) => `shader_body {
  ${f03P}
  float hz = -0.06;
  p.x += 0.03 * sin(q12 * 0.5);
  float fr = fract(q13), base = floor(q13);
  float side = p.x < 0.0 ? 0.0 : 1.0;
  float sx = side * 2.0 - 1.0;
  vec3 ch = vec3(0.0);
  for (int k = 0; k < 12; k++) {
    float z = (float(k) + 1.0 - fr) * 0.8 + 0.25;
    float band = mod(float(k) + base + side, 3.0);
    ${BAND_LVL}
    vec2 lp = vec2(sx / z, hz - 0.65 / z);
    vec2 d = p - lp;
    float s = (0.022 + 0.02 * lvl + 0.03 * env) / z;
    float d2 = dot(d, d);
    float glow = exp(-d2 / (s * s)) + 0.25 * s * s / (d2 + s * s * 0.5);
    float footY = hz + 0.35 / z;
    float pole = (1.0 - smoothstep(0.004 / z, 0.004 / z + px, abs(d.x))) * step(lp.y, p.y) * step(p.y, footY) * 0.25;
    float refl = exp(-d.x * d.x / (s * s * 0.6)) * step(footY, p.y) * exp(-(p.y - footY) * 6.0) * 0.5;
    ch += (glow * (0.5 + 0.9 * lvl + env) + pole * (0.3 + lvl) + refl * (0.3 + lvl + env)) * exp(-z * 0.18) * ${BAND3};
  }
  if (p.y > hz + 0.002) {
    float zr = 0.35 / (p.y - hz);
    float xr = p.x * zr;
    // the middle of the road: arrowheads pointing down the road (mid band; they widen with the kick), a wave of
    // light that every kick sends away along them (q11), and studs on both lane lines that the hats light, other
    // ones every time (q17)
    float rway = zr / 0.8 + q13;
    float wc = rway * 1.5, ci = floor(wc);
    float ax = abs(xr), chw = 0.11 * (1.0 + 0.35 * q10);
    float ct = fract(wc) + ax * 3.2;
    float cw = fwidth(ct) + 1e-4;
    float chev = smoothstep(0.42 - cw, 0.42, ct) * (1.0 - smoothstep(0.62, 0.62 + cw, ct)) * (1.0 - smoothstep(chw, chw + px * zr, ax));
    float wav = exp(-pow(fract(ci * 0.125 - q11) - 0.5, 2.0) * 45.0);
    float si = floor(rway * 3.0);
    vec2 sd = vec2(ax - 0.4, (fract(rway * 3.0) - 0.5) * 0.2667);
    float stud = 1.0 - smoothstep(0.018, 0.018 + px * zr, length(sd));
    float sth = fract(sin((si + 37.0 * step(0.0, xr)) * 127.1) * 43758.5453);
    float edge = 1.0 - smoothstep(0.02, 0.02 + px * zr, abs(ax - 0.8));
    float fog = exp(-zr * 0.25);
    ch += vec3(chev * wav * (0.5 + 0.8 * q29 + 1.4 * q10), chev * (0.22 + 0.6 * q27 + 0.5 * q15), stud * (0.12 + 0.3 * q28 + 1.6 * q16 * step(0.55, fract(sth * 7.0 + q17 * 0.381)))) * fog
        + vec3(0.15, 0.0, 0.3) * edge * (0.4 + q29) * exp(-zr * 0.2);
  }
  float hzg = exp(-abs(p.y - hz) * 22.0);
  ch += vec3(0.1 + 0.4 * q29 + 0.3 * q10, 0.0, 0.15) * hzg * 0.6;
  ${STARS('step(p.y, hz)', 'star')}
  ${tail(C, '0.5 - p.y', '0.45 - p.y * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Stairwell: a look down a square stairwell. Flight after flight turns a little further (q13 is the way down,
  //    q12 turns the whole well); each flight has the colour of one band, and its steps light with it.
  const f03StairComp = (C) => `shader_body {
  ${f03P}
  float fr = fract(q13), base = floor(q13);
  vec3 ch = vec3(0.0);
  for (int k = 0; k < 22; k++) {
    float n = float(k) + base;
    float s = 1.15 * pow(0.8, float(k) - fr);
    float an = mod(n * 0.14, 1.5707963) + q12;
    float ca = cos(an), sa = sin(an);
    vec2 q = vec2(p.x * ca - p.y * sa, p.x * sa + p.y * ca);
    vec2 aq = abs(q);
    float d = max(aq.x, aq.y) - s;
    float band = mod(n, 3.0);
    ${BAND_LVL}
    float wd = 0.0025 + 0.004 * s;
    float rail = 1.0 - smoothstep(wd, wd + px, abs(d));
    float along = (aq.x > aq.y ? q.y : q.x) / s;
    float pa = px / s * 5.0;
    float tread = step(-0.12 * s, d) * step(d, 0.0) * smoothstep(0.5 - pa, 0.5, abs(fract(along * 5.0) - 0.5) * 2.0);
    ch += (rail * (0.4 + 0.9 * lvl + 0.9 * env) + tread * (0.03 + 0.22 * lvl + 0.45 * env)) * (0.2 + 0.8 * smoothstep(0.0, 0.5, s)) * ${BAND3};
  }
  float well = exp(-dot(p, p) * 90.0) * (0.15 + 0.6 * q29 + 0.6 * q10);
  ch += vec3(well, well * 0.6, well * 0.3);
  float rr = length(p);
  ${tail(C, 'rr * 1.5', '0.5 - rr * 0.5')}
}`;

  // -- Coffered Dome: a look up into a dome of sunk panels around an open eye. Rings of light run outward from
  //    the eye with the kick (q11), a beam turns round with the snare (q14), single panels glint with the hats.
  const f03DomeComp = (C) => `shader_body {
  ${f03P}
  float r = max(length(p), 1e-4), th = atan(p.y, p.x) + q12 * 0.08;
  float m = log(r / 0.075) / 0.27763;                                       // ring number: each 1.32 times the last
  float ring = floor(m), fm = fract(m);
  float a = th * 24.0 / ${TAU};
  float cid = mod(floor(a), 24.0), fa = fract(a);
  float e = min(min(fa, 1.0 - fa) * 0.82, min(fm, 1.0 - fm));               // 0 on the ribs
  float pe = px / (0.27 * r);
  float h = fract(sin(dot(vec2(ring, cid), vec2(127.1, 311.7))) * 43758.5453);
  float band = mod(ring + cid + 30.0, 3.0);
  ${BAND_LVL}
  float wave = pow(0.5 + 0.5 * sin(m * 1.3 - q11), 4.0);
  float sweep = pow(0.5 + 0.5 * sin(th * 2.0 + q14), 6.0);
  float glint = env * step(0.6, fract(h * 7.0 + q17 * 0.381));
  float s1 = smoothstep(0.08, 0.08 + pe, e), s2 = smoothstep(0.17, 0.17 + pe, e), s3 = smoothstep(0.26, 0.26 + pe, e);
  float depth = 0.14 * s1 + 0.26 * s2 + 0.5 * s3;
  float lit = 0.07 + lvl * (0.15 + 0.75 * (band < 0.5 ? wave : (band < 1.5 ? sweep : 0.6))) + (band < 0.5 ? 0.5 * wave * q10 : 0.0) + glint;
  float inDome = step(0.0, m);
  vec3 ch = inDome * (depth * lit * ${BAND3} + (1.0 - s1) * vec3(0.06, 0.06, 0.1) * (1.0 + q28)) * exp(-r * 0.9);
  // the eye: dim at rest; it opens and flares with the kick
  float er = 0.045 + 0.025 * q10;
  float eye = 1.0 - smoothstep(er, er + px, r);
  ch += eye * vec3(0.16 + 0.2 * q29 + 0.9 * q10, 0.12 + 0.15 * q27 + 0.5 * q10, 0.1 + 0.2 * q10);
  ch += vec3(0.5, 0.3, 0.15) * (0.1 + 0.3 * q29 + 1.2 * q10) * 0.006 / (r * r + 0.02);
  ${tail(C, 'r * 1.4', '0.5 - r * 0.5')}
}`;

  // ---- 1.9.0, f04: geometry ----------------------------------------
  // ---- geometry and tilings: eight scenes drawn in the composite alone ------------------------------------------
  const f04P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;`;                                          // p: shorter side = 1; px: a pixel in p

  // -- Truchet Run: square tiles with two quarter arcs each, joined into wandering tracks of three lanes (low in
  //    the middle, mid and high beside it). Pulses run along the lanes (q13, q14, q17); a kick turns some tiles (q11).
  const f04TruchetComp = (C) => `
float trH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  ${f04P}
  float sc = 6.0;
  float pg = px * sc;
  vec2 g = p * sc + vec2(q12 * 0.25, q12 * 0.11);
  vec2 id = floor(g), f = fract(g);
  float h = trH(id);
  float flip = step(0.5, fract(h + q11 * 0.381 * step(0.55, fract(h * 9.0))));
  f.x = mix(f.x, 1.0 - f.x, flip);
  float d1 = length(f), d2 = length(f - 1.0);
  float near = step(abs(d2 - 0.5), abs(d1 - 0.5));                           // 1: the arc around (1, 1)
  float sd = abs(mix(d1, d2, near) - 0.5);
  vec2 fc = mix(f, 1.0 - f, near);
  float t = atan(fc.y, fc.x) / 1.5707963;
  float par = mod(id.x + id.y, 2.0);
  float rev = mod(par + flip + near, 2.0);
  t = mix(t, 1.0 - t, rev);
  float lr = 1.0 - smoothstep(0.03 + 0.03 * q10, 0.03 + 0.03 * q10 + pg, sd);
  float lg = 1.0 - smoothstep(0.018 + 0.015 * q15, 0.018 + 0.015 * q15 + pg, abs(sd - 0.115));
  float lb = 1.0 - smoothstep(0.012 + 0.012 * q16, 0.012 + 0.012 * q16 + pg, abs(sd - 0.2));
  float dr = pow(0.5 + 0.5 * sin(t * 6.2831853 - q13), 4.0);
  float dg = pow(0.5 + 0.5 * sin(t * 12.566371 + q14), 4.0);
  float db = pow(0.5 + 0.5 * sin(t * 18.849556 - q17), 3.0);
  vec3 ch = vec3(lr * (0.16 + 0.35 * q29 + (0.5 + 0.8 * q29 + 0.8 * q10) * dr),
                 lg * (0.14 + 0.35 * q27 + (0.5 + 0.8 * q27 + 0.8 * q15) * dg),
                 lb * (0.14 + 0.4 * q28 + (0.5 + 0.9 * q28 + 0.9 * q16) * db));
  ch += vec3(0.5, 0.2, 0.0) * exp(-sd * sd * 60.0) * 0.25 * q10;
  ${tail(C, 'h', '0.3 + 0.3 * h')}
}`;

  // -- Spiral Lathe: six spiral arms, the bands in turn, cut into cells that travel outward (q11, q14, q17); the
  //    louder a band, the more of its cells are lit. The whole turns (q12).
  const f04SpiralComp = (C) => `
float slH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
shader_body {
  ${f04P}
  float r = max(length(p), 1e-3), th = atan(p.y, p.x);
  float lg = log(r);
  float s = (6.0 * th + 9.0 * lg) / 6.2831853 + q12;
  float band = mod(floor(s), 3.0);
  float f = fract(s);
  ${BAND_LVL}
  float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  float fs = 1.72 / r * px;
  float tt = lg * 9.0 - ph;
  float ft = fract(tt);
  float fp = 9.0 / r * px;
  float arm = smoothstep(0.1, 0.1 + fs, f) * smoothstep(0.1, 0.1 + fs, 1.0 - f);
  float cell = smoothstep(0.08, 0.08 + fp, ft) * smoothstep(0.08, 0.08 + fp, 1.0 - ft);
  float h = slH(mod(floor(tt), 512.0) + band * 17.0);
  float on = smoothstep(h * 0.85, h * 0.85 + 0.12, 0.12 + lvl);
  float edge = min((min(f, 1.0 - f) - 0.1) * r / 1.72, (min(ft, 1.0 - ft) - 0.08) * r / 9.0);
  float rim = 1.0 - smoothstep(0.004, 0.004 + 2.0 * px, edge);
  float fade = smoothstep(0.015, 0.06, r) * clamp(1.5 - fs * 3.0, 0.0, 1.0);
  vec3 ch = arm * cell * fade * (0.07 + 0.2 * rim * (0.5 + lvl) + on * (0.3 + 0.7 * lvl) + 0.9 * env * step(0.5, h)) * ${BAND3};
  ch += vec3(1.0, 0.5, 0.3) * exp(-r * r / (0.002 * (1.0 + q10))) * (0.28 + 0.42 * q29 + 0.45 * q10);
  ${tail(C, 'r * 1.5', '0.5 - r * 0.5')}
}`;

  // -- Poly Cage: a cube inside an octahedron, both of wire, turning against each other (q12, q13). The edges of
  //    the cube are sorted by direction into the three bands, those of the octahedron by the pair of axes they join.
  const f04CageComp = (C) => `
vec3 pcTurn(vec3 v, float a, float b) {
  float ca = cos(a), sa = sin(a), cb = cos(b), sb = sin(b);
  v = vec3(v.x * ca + v.z * sa, v.y, v.z * ca - v.x * sa);
  return vec3(v.x, v.y * cb - v.z * sb, v.y * sb + v.z * cb);
}
// x: distance to the edge A-B on the screen, y: how near it is (about 0.7 far .. 1.4 near)
vec2 pcEdge(vec2 p, vec3 A, vec3 B) {
  float za = 0.95 / (3.0 + A.z), zb = 0.95 / (3.0 + B.z);
  vec2 a = A.xy * za, b = B.xy * zb;
  vec2 pa = p - a, ba = b - a;
  float hh = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
  return vec2(length(pa - ba * hh), mix(za, zb, hh) * 3.2);
}
float pcLine(vec2 e, float w, float px) {
  return ((1.0 - smoothstep(w * e.y, w * e.y + px, e.x)) + 0.3 * exp(-e.x * e.x / (w * w * 14.0))) * clamp(e.y * e.y * 0.9, 0.0, 1.5);
}
shader_body {
  ${f04P}
  vec3 ch = vec3(0.0);
  float cs = 0.62 * (1.0 + 0.16 * q10);
  for (int i = 0; i < 12; i++) {
    float fi = float(i);
    float band = floor(fi / 4.0);
    float j = fi - band * 4.0;
    float s1 = mod(j, 2.0) * 2.0 - 1.0, s2 = floor(j / 2.0) * 2.0 - 1.0;
    ${BAND_LVL}
    vec3 A = band < 0.5 ? vec3(-1.0, s1, s2) : (band < 1.5 ? vec3(s1, -1.0, s2) : vec3(s1, s2, -1.0));
    vec3 B = band < 0.5 ? vec3(1.0, s1, s2) : (band < 1.5 ? vec3(s1, 1.0, s2) : vec3(s1, s2, 1.0));
    vec2 e = pcEdge(p, pcTurn(A * cs, q12, q13), pcTurn(B * cs, q12, q13));
    ch += pcLine(e, 0.003 + 0.0025 * lvl + 0.003 * env, px) * (0.4 + 0.8 * lvl + 0.8 * env) * ${BAND3};
    // the octahedron
    vec3 U = band < 0.5 ? vec3(s1, 0.0, 0.0) : (band < 1.5 ? vec3(0.0, s1, 0.0) : vec3(0.0, 0.0, s1));
    vec3 V = band < 0.5 ? vec3(0.0, s2, 0.0) : (band < 1.5 ? vec3(0.0, 0.0, s2) : vec3(s2, 0.0, 0.0));
    float os = 1.45 + 0.25 * lvl;
    e = pcEdge(p, pcTurn(U * os, -q12 * 0.7 + 1.0, q13 * 1.3), pcTurn(V * os, -q12 * 0.7 + 1.0, q13 * 1.3));
    ch += pcLine(e, 0.0024 + 0.003 * env, px) * (0.4 + 0.7 * lvl + 0.8 * env) * ${BAND3}.zxy;
  }
  float rr = length(p);
  ch.r += exp(-rr * rr * 14.0) * (0.05 + 0.2 * q29 + 0.25 * q10);
  ${STARS('1.0', 'star')}
  ${tail(C, 'rr * 1.4', '0.5 - rr * 0.5', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Polygon Whirl: fifteen pentagons, one inside the other, each turned a little further than the last (q13 is
  //    the turn from one to the next: it swings, and a kick winds it up). They take the bands in turn.
  const f04WhirlComp = (C) => `shader_body {
  ${f04P}
  float r = length(p), th = atan(p.y, p.x);
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 15; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float a = mod(th - k * q13 - q12, 1.2566371) - 0.6283185;
    float rho = r * cos(a) / 0.809017;
    float size = (0.05 + 0.056 * k) * (1.0 + 0.1 * lvl + 0.08 * env);
    float d = abs(rho - size);
    float w = 0.0025 + 0.004 * lvl + 0.005 * env;
    ch += ((1.0 - smoothstep(w, w + px, d)) + 0.3 * exp(-d * d / (w * w * 22.0))) * (0.35 + 0.8 * lvl + 0.8 * env) * ${BAND3};
  }
  ${tail(C, 'r * 1.4', '0.5 - r * 0.5')}
}`;

  // -- Fold Tree: a tree on a hill at night that forks in two at every joint, up to nine times. The plane is folded
  //    at every joint but the first two, so four branches per level are enough for all 511; each fork has its own angles (eased in away
  //    from the fold, so the picture has no seams), which keeps the two sides different. It grows with the loudness
  //    of the track (q1: how many levels stand, the last one part grown). Every kick sends a light from the root out
  //    to the tips (q11, q14, q17: the age of the last three in seconds) and gives the tree a push (q13). The nearest
  //    branch alone gives the colour: added up, the many twigs of the crown turned white.
  const f04TreeComp = (C) => `
${f02Noise('ft')}
float ftPulse(float s, float age) { float d = (s - age * 3.4) / 0.2; return exp(-min(d * d, 40.0)) * exp(-age * 0.8); }
// one layer of leaves in the air: x how bright, y its number
vec2 ftLeaf(vec2 p, float n, float k) {
  vec2 g = vec2(p.x + 0.03 * sin(p.y * 9.0 + q12 * 1.3 + k * 2.0) - q3 * 0.35, p.y - q3) * n;
  vec2 c = floor(g);
  float h = ftH(c + k * 17.0);
  vec2 l = fract(g) - 0.5 - 0.5 * (vec2(fract(h * 37.0), fract(h * 91.0)) - 0.5);
  float a = q12 * (1.0 + 2.0 * fract(h * 53.0)) + h * 40.0;
  l = vec2(l.x * cos(a) - l.y * sin(a), l.x * sin(a) + l.y * cos(a));
  l.y *= 2.2;
  return vec2(step(0.84, h) * smoothstep(0.13, 0.06, length(l)), fract(h * 71.0));
}
shader_body {
  ${f04P}
  float tall = max(1.0, aspect.y / ${SHORT});
  float wide = smoothstep(1.0, 1.35, aspect.x / ${SHORT});
  float base = 0.41 + 0.2 * (tall - 1.0);
  float sc = mix(4.5, 3.75, wide);
  vec2 q = vec2(p.x, base - p.y) * sc;
  float up = max(q.y, 0.0);
  q.x -= (0.022 * sin(q12 * 0.9) + 0.012 * sin(q12 * 2.1 + q.y) + 0.05 * q13) * min(up * up, 9.0);      // wind and kicks bend it
  q += 0.3 * (vec2(ftN(q * 1.3 + 3.0), ftN(q * 1.3 + 11.0)) - 0.5) * smoothstep(0.1, 1.2, up);          // crooked wood

  vec2 q0 = q;
  float best = 9.0, lev = 0.0, path = 0.0, across = 1.0, tip = 9.0, tid = 0.0;
  for (int j = 0; j < 4; j++) {                                              // the four limbs, each on its own: folded, they cut each other off where they cross
    float m = float(j);
    float sa0 = m < 1.5 ? -1.0 : 1.0, sa1 = mod(m, 2.0) < 0.5 ? -1.0 : 1.0;
    float scl = 1.0, run = 0.0, id = 1.0;
    q = q0;
    for (int i = 0; i < 9; i++) {
      float k = float(i);
      float len = clamp(q1 - k, 0.0, 1.0);
      if (len > 0.0) {
        float t = clamp(q.y, 0.0, len);
        float d = length(vec2(q.x, q.y - t)) / scl;
        float w = max(0.085 * exp(-0.43 * (k + t)) + 0.05 * exp(-up * 9.0), px * sc * 0.55);
        if (d - w < best) { best = d - w; lev = k + t; path = run + t / scl; across = d / w; }
        if (k > 3.0) { float e = length(q - vec2(0.0, len)) / scl; if (e < tip) { tip = e; tid = id; } }
      }
      q.y -= 1.0;
      float own = step(k, 1.5);                                                 // the first two forks: the limb says which side
      float side = own > 0.5 ? (k < 0.5 ? sa0 : sa1) : (q.x < 0.0 ? -1.0 : 1.0);
      float off = max(own, smoothstep(0.0, 1.2, abs(q.x)));      // eased in over a wide stretch: a narrow one smears the twigs
      id = id * 2.0 + step(0.0, side);
      q.x *= side;
      float an = 0.43 + 0.05 * sin(q12 * 0.7 + k * 0.9) + 0.035 * q13 * side * off + ((k < 1.5 ? 0.46 : 0.26) * (ftH(vec2(id, 3.0)) - 0.5) + 0.06 * side * sin(k * 2.3 + 1.0)) * off;
      float ca = cos(an), sa = sin(an);
      q = vec2(q.x * ca - q.y * sa, q.x * sa + q.y * ca) * 1.42;
      run += 1.0 / scl;
      scl *= 1.42;
    }
  }

  // the sky: stars, and light behind the crown that breathes with the lows
  vec2 mc = vec2(p.x, p.y - base + 0.52);
  float halo = exp(-dot(mc, mc) * 5.0);
  vec3 col = mix(${C('night')}, ${C('ink')}, clamp(0.5 + p.y, 0.0, 1.0));
  col += mix(${C('blue')}, ${C('violet')}, halo) * halo * (0.12 + 0.16 * q29 + 0.1 * q10);
  ${STARS('1.0', 'star')}
  col += ${C('white')} * star * (1.0 - 0.7 * halo);

  // the hill, lit from the foot of the tree by every kick
  float hill = base - 0.012 + 0.16 * p.x * p.x + 0.012 * (ftN(vec2(p.x * 7.0, 2.0)) - 0.5) - 0.01 * ftN(vec2(p.x * 90.0, 5.0));
  float land = smoothstep(hill - px, hill + px, p.y);
  vec2 ft = vec2(p.x, (p.y - base) * 2.2);
  float lit = exp(-length(ft) * 5.0) * (0.2 + 0.3 * q29 + 0.8 * q10);
  col = mix(col, ${C('night')} * 0.5 + ${C('blue')} * lit * (0.5 + 0.5 * ftN(p * vec2(45.0, 110.0))), land);

  // the wood: from blue at the root over violet and magenta to cyan at the tips
  float f = lev / 9.0;
  vec3 wood = mix(${C('blue')}, ${C('violet')}, smoothstep(0.0, 0.25, f));
  wood = mix(wood, ${C('magenta')}, smoothstep(0.22, 0.5, f));
  wood = mix(wood, ${C('cyan')}, smoothstep(0.55, 0.95, f));
  float band = f < 0.3 ? 0.0 : (f < 0.62 ? 1.0 : 2.0);
  ${BAND_LVL}
  float pulse = min(1.3, ftPulse(path, q11) + ftPulse(path, q14) + ftPulse(path, q17));
  float body = 1.0 - smoothstep(-px * sc * 0.5, px * sc * 0.5, best);
  body *= 1.0 - land;
  float shade = 0.55 + 0.45 * sqrt(max(0.0, 1.0 - across * across));
  float glow = exp(-max(best, 0.0) * mix(9.0, 30.0, f)) * (1.0 - land);
  float on = 0.38 + 0.4 * lvl + 0.25 * env;
  vec3 hot = mix(wood, ${C('white')}, 0.55);
  col += wood * glow * (0.1 + 0.14 * lvl) + hot * glow * 0.45 * pulse;
  col = mix(col, wood * on * shade + hot * pulse * 0.9, body);

  // the leaves on the tips: each hat lights others
  float th = ftH(vec2(tid, 7.0)), spark = step(0.55, fract(th * 13.0 + q2 * 0.381)) * q16;
  float tr = 0.012 + 0.01 * th + 0.012 * spark;
  vec3 leaf = mix(${C('cyan')}, ${C('magenta')}, step(0.6, th));
  float lf = 1.0 - smoothstep(tr - px * sc * 0.5, tr + px * sc * 0.5, tip);
  col = mix(col, leaf * (0.45 + 0.4 * q28) + ${C('white')} * spark * 0.8, lf * 0.85);
  col += leaf * exp(-tip * 26.0) * (0.05 + 0.6 * spark);

  // leaves the wind takes along
  for (int i = 0; i < 2; i++) {
    float k = float(i);
    vec2 l = ftLeaf(p, 9.0 + 5.0 * k, k);
    col += mix(${C('cyan')}, ${C('magenta')}, step(0.6, l.y)) * l.x * (0.2 + 0.35 * q28 + 0.5 * q16) * (1.0 - 0.4 * k) * (1.0 - land) * smoothstep(-0.5, -0.1, p.y);
  }
  ret = mix(col, ${C('white')}, q9);
}`;

  // -- Tumbling Blocks: a wall of cubes seen corner-on. Each of the three faces of a cube shows one band; a wave
  //    of light runs across the wall (q13), and every onset lights other cubes (q11, q14, q17 count them).
  const f04BlocksComp = (C) => `
vec4 tbHex(vec2 p) {
  vec2 s = vec2(1.0, 1.7320508);
  vec4 hc = floor(vec4(p, p - vec2(0.5, 1.0)) / s.xyxy) + 0.5;
  vec4 h = vec4(p - hc.xy * s, p - (hc.zw + 0.5) * s);
  return dot(h.xy, h.xy) < dot(h.zw, h.zw) ? vec4(h.xy, hc.xy) : vec4(h.zw, hc.zw + 0.5);
}
float tbSpoke(vec2 l, float a) { vec2 u = vec2(cos(a), sin(a)); return dot(l, u) > 0.0 ? abs(l.x * u.y - l.y * u.x) : length(l); }
shader_body {
  ${f04P}
  float sc = 6.5 - 0.3 * q10;
  float pg = px * sc;
  vec2 g = p * sc + vec2(q12 * 0.3, 0.0);
  vec4 hx = tbHex(g);
  vec2 l = hx.xy;
  float a = atan(l.y, l.x);
  float band = floor(mod(a - 0.5235988 + 6.2831853, 6.2831853) / 2.0943951);
  ${BAND_LVL}
  float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  vec2 la = abs(l);
  float hd = 0.5 - max(dot(la, vec2(0.5, 0.8660254)), la.x);               // distance to the border of the cube
  float sp = min(min(tbSpoke(l, 0.5235988), tbSpoke(l, 2.6179939)), tbSpoke(l, 4.712389));
  float e = min(hd, sp);
  float h = fract(sin(dot(hx.zw, vec2(127.1, 311.7))) * 43758.5453);
  float flare = env * step(0.55, fract(h * 7.0 + cnt * 0.381 + band * 0.3));
  float wavev = 0.5 + 0.5 * sin(dot(hx.zw, vec2(0.9, 0.55)) - q13);
  float face = smoothstep(0.015, 0.015 + pg, e);
  float bev = 1.0 - smoothstep(0.03, 0.12, e);
  float tone = band < 0.5 ? 0.55 : (band < 1.5 ? 0.8 : 1.0);                // three faces, three lights
  vec3 ch = face * tone * (0.1 + (0.2 + 0.8 * lvl) * (0.25 + 0.75 * wavev) + 1.1 * flare + bev * (0.12 + 0.3 * lvl + 0.5 * flare)) * ${BAND3};
  ${tail(C, 'h', '0.25 + 0.4 * h')}
}`;

  // -- Chevron Drift: zigzag stripes moving down, the bands in turn; each stripe is as wide as its band is loud. A
  //    second, finer set moves the other way behind them (q13, q14 are the two ways gone, q12 bends the zigzag).
  const f04ChevronComp = (C) => `
// x: how much of the stripe shows here, y: its band
vec2 cdSet(vec2 p, float n, float zig, float amp, float way, float px, float wide) {
  float z = abs(fract(p.x * zig + 0.25) - 0.5) * 2.0 - 0.5;
  float v = p.y * n + z * amp - way;
  float band = mod(floor(v), 3.0);
  ${BAND_LVL}
  float hw = clamp(wide * (0.3 + 1.0 * lvl + 0.6 * env), 0.03, 0.44);
  float fv = n * px * (1.0 + 2.0 * amp * zig / n);
  float f = abs(fract(v) - 0.5);
  return vec2((1.0 - smoothstep(hw, hw + fv, f)) * (0.55 + 0.45 * (1.0 - f / hw)) * (0.35 + 0.8 * lvl + 0.8 * env), band);
}
shader_body {
  ${f04P}
  float bend = 2.2 + 0.8 * sin(q12);
  vec2 s1 = cdSet(p, 9.0, 1.5, bend, q13, px, 0.3);
  vec2 s2 = cdSet(p + vec2(0.17, 0.0), 21.0, 3.0, -bend * 1.3, -q14, px, 0.22);
  float band = s1.y;
  vec3 ch = s1.x * ${BAND3};
  band = s2.y;
  ch += 0.4 * s2.x * (1.0 - 0.7 * clamp(s1.x * 2.0, 0.0, 1.0)) * ${BAND3}.yzx;
  ${tail(C, '0.5 + p.x', '0.4 - p.y * 0.4')}
}`;

  // ---- 1.9.0, f05: machines and instruments ----------------------------------------
  // ---- machines and instruments (all drawn in the composite alone) ------------------------------------------------
  const f05P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};
  float ay = aspect.y / ${SHORT};`;
  // the same, zoomed out on a narrow screen so that three things side by side still fit
  const f05PZ = `${f05P}
  float zk = clamp(ax / 1.6, 0.62, 1.0);
  p /= zk;
  float px = (fwidth(p.x) + 1e-5);`;

  // -- Speaker Wall: a wall of speaker cabinets, large cones for the lows, small ones for the highs (owner,
  //    2027-01-01: "boring" - it stood still). Its rows slide past each other (q12; every second kick shoves them on)
  //    and the light wanders round. A cone jumps forward with its band and its onsets; each onset sends a wave out
  //    of every cone of the band (q11, q14, q17: the time since), over the cone and on across the wall, where it
  //    lights the holes of the grille and runs through the waves of the neighbours. Every cabinet has a level meter.
  const f05SpeakerComp = (C) => `shader_body {
  ${f05P}
  float px = (fwidth(p.x) + 1e-5) * 2.4;
  vec2 g = p * 2.4 + 0.5;
  float row0 = floor(g.y);
  vec3 ch = vec3(0.0), wv = vec3(0.0);
  float cover = 0.0, solid = 0.0;
  vec2 ld = vec2(cos(q13), sin(q13));
  for (int j = -1; j <= 1; j++) {
    float row = row0 + float(j);
    float way = mod(row, 2.0) < 0.5 ? 1.0 : -1.0;
    float gx = g.x + way * q12 * (0.8 + 0.4 * fract(sin(row * 12.9) * 43.7));
    for (int i = -1; i <= 1; i++) {
      vec2 id = vec2(floor(gx) + float(i), row);
      vec2 f = vec2(gx - id.x, g.y - id.y) - 0.5;
      float band = mod(id.x + 2.0 * row + 3000.0, 3.0);
      ${BAND_LVL}
      vec3 bc = ${BAND3};
      float age = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
      float R = band < 0.5 ? 0.41 : (band < 1.5 ? 0.33 : 0.23);
      float push = 0.7 * env + 0.3 * lvl;
      float d = length(f);
      // the wave: a front and two weaker ones behind it
      float wr = R * 0.25 + age * 1.9;
      float fade = exp(-age * 2.6) * (0.5 + 0.7 * lvl);
      wv += bc * fade * (exp(-dot((d - wr) * 13.0, (d - wr) * 13.0)) + 0.55 * exp(-dot((d - wr + 0.17) * 15.0, (d - wr + 0.17) * 15.0)) + 0.3 * exp(-dot((d - wr + 0.34) * 17.0, (d - wr + 0.34) * 17.0)));
      if (i == 0 && j == 0) {
        // the cabinet: a panel with a seam, four screws, a level meter down its left side
        vec2 a = abs(f);
        float seam = 1.0 - smoothstep(0.004, 0.004 + px, 0.5 - max(a.x, a.y));
        float bevel = smoothstep(0.035, 0.0, 0.5 - max(a.x, a.y));
        ch += vec3(0.05, 0.03, 0.05) * (1.0 - seam) * (0.5 + bevel * (0.8 + 1.2 * dot(normalize(f + 1e-4), -ld)));
        float scr = length(a - 0.445);
        ch += bc * (1.0 - smoothstep(0.014, 0.014 + px, scr)) * (0.2 + 0.5 * env);
        float seg = (0.36 - f.y) / 0.72 * 12.0;
        float on = step(floor(seg) + 0.5, 12.0 * min(1.0, 0.75 * lvl + 0.5 * env));
        float led = step(0.0, seg) * step(seg, 12.0) * (1.0 - smoothstep(0.3, 0.3 + px * 16.0, abs(fract(seg) - 0.5))) * (1.0 - smoothstep(0.012, 0.012 + px, abs(f.x + 0.455)));
        ch += led * (bc * (0.06 + 0.9 * on) + vec3(0.5) * on * step(9.0, seg));
        // the cone: it comes toward the viewer, so it grows, the dome more than the rim, and leans off the light
        float r = d / (R * (1.0 + 0.1 * push));
        vec2 fc = f + ld * 0.03 * push;
        float rc = length(fc) / (R * (1.0 + 0.55 * push));
        float body = 1.0 - smoothstep(1.0 - px / R, 1.0, r);
        float sur = smoothstep(0.8, 0.83, r) * body;
        float cap = 1.0 - smoothstep(0.27, 0.27 + px / R, rc);
        float cone = (1.0 - smoothstep(0.8, 0.83, r)) * (1.0 - cap);
        float lgt = 0.5 + 0.5 * dot(normalize(fc + 1e-4), -ld);
        float dome = clamp(1.0 - length(fc / (R * (1.0 + 0.55 * push)) / 0.27 + ld * 0.45), 0.0, 1.0);
        float rib = 0.5 + 0.5 * sin(r * 46.0);
        float v = sur * (0.14 + 0.34 * sin((r - 0.8) / 0.2 * 3.14159)) * (0.4 + 0.5 * lgt + push)
                + cone * (0.05 + (0.42 * (1.0 - lgt) + 0.07 * rib) * (0.3 + lvl + env)) * smoothstep(0.1, 0.8, r + 0.3)
                + cap * (0.14 + 0.25 * lgt + 0.9 * dome) * (0.4 + 0.8 * lvl + 1.0 * env)
                + (1.0 - smoothstep(0.0, 0.03, abs(r - 1.0))) * 0.45 * (0.3 + lvl + env);
        ch = mix(ch, v * bc, body);
        ch += vec3(1.0) * cap * dome * dome * (0.25 + 0.5 * env);
        solid = body; cover = cap;
      }
    }
  }
  // the grille between the cones: its holes light where a wave passes
  vec2 hg = p * 46.0;
  hg.x += 0.5 * mod(floor(hg.y), 2.0);
  float hole = 1.0 - smoothstep(0.2, 0.2 + fwidth(p.x) * 60.0, length(fract(hg) - 0.5));
  ch += (1.0 - solid) * (wv * (0.1 + 1.5 * hole) + hole * vec3(0.03, 0.02, 0.05));
  ch += solid * (1.0 - cover) * wv * 0.55;
  ${tail(C, '0.5 + 0.4 * p.y', '0.3 + 0.2 * solid')}
}`;

  // -- Piston Row: a row of cylinders. Each piston belongs to one band; it runs up and down with the phase of its
  //    band (pushed on by the onsets) and as far as the band is loud. Above the piston the chamber lights on a hit.
  const f05PistonComp = (C) => `shader_body {
  ${f05P}
  float N = 14.0;
  float s = (p.x / ax + 0.5) * N;
  float i = floor(s);
  float fx = fract(s) - 0.5;
  float pxs = N / ax * (fwidth(p.x) + 1e-5);
  float py = fwidth(p.y) + 1e-5;
  float band = mod(i, 3.0);
  ${BAND_LVL}
  float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  float strokev = 0.5 + 0.5 * sin(ph + i * 0.9);
  float top = 0.3 * ay - (0.1 + 0.62 * ay * strokev * (0.25 + 0.75 * min(1.0, lvl * 1.2)) + 0.1 * env);
  float headH = 0.1;
  float wall = (1.0 - smoothstep(0.41, 0.41 + pxs, abs(fx))) * smoothstep(0.37 - pxs, 0.37, abs(fx));
  float inC = 1.0 - smoothstep(0.35, 0.35 + pxs, abs(fx));
  float e = p.y - top;
  float head = inC * smoothstep(0.0, py, e) * (1.0 - smoothstep(headH, headH + py, e));
  float groove = 1.0 - 0.6 * (1.0 - smoothstep(0.006, 0.006 + py, abs(e - 0.025))) - 0.6 * (1.0 - smoothstep(0.006, 0.006 + py, abs(e - 0.05)));
  float rod = (1.0 - smoothstep(0.09, 0.09 + pxs, abs(fx))) * smoothstep(headH, headH + py, e);
  float chamber = inC * (1.0 - smoothstep(0.0, py, e));
  float glow = chamber * exp(e * 7.0) * (0.12 + 1.4 * env + 0.3 * lvl);
  float round = 0.5 + 0.5 * cos(fx * 4.0);
  float v = wall * (0.14 + 0.25 * lvl) + head * round * groove * (0.35 + 0.6 * lvl + 0.7 * env) + rod * (0.5 + 0.5 * cos(fx * 16.0)) * (0.16 + 0.25 * lvl) + glow;
  vec3 ch = v * ${BAND3};
  ${tail(C, 'uv.y', '0.45 - p.y * 0.4')}
}`;

  // -- Tape Reels: two reels with three windows each turn (q11, q14); the tape runs from one over two rollers and
  //    three heads to the other. The left reel is the lows, the right one the mids, tape and heads the highs.
  const f05ReelComp = (C) => `
float trSeg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }
// x: the reel itself, y: the tape wound on it
vec2 trReel(vec2 d, float rot, float pack, float px) {
  float r = length(d), th = atan(d.y, d.x);
  float w = abs(fract((th + rot) * 3.0 / ${TAU}) - 0.5);
  float flange = 1.0 - smoothstep(0.3, 0.3 + px, r);
  float win = (1.0 - smoothstep(0.3, 0.33, w)) * smoothstep(0.095, 0.105, r) * (1.0 - smoothstep(0.255, 0.265, r));
  float hub = 1.0 - smoothstep(0.07, 0.07 + px, r);
  float notch = hub * step(0.42, w) * smoothstep(0.03, 0.04, r);
  float rim = 1.0 - smoothstep(0.004, 0.004 + px, abs(r - 0.3));
  float tapeIn = (1.0 - smoothstep(pack, pack + px, r)) * smoothstep(0.085, 0.09, r);
  float sheen = pow(abs(cos(th - 0.8)), 6.0);
  return vec2(flange * (1.0 - win) * 0.3 + rim * 0.7 + hub * 0.3 + notch * 0.6 + win * (1.0 - tapeIn) * 0.03,
              tapeIn * (win * (0.3 + 0.7 * sheen) + (1.0 - win) * flange * 0.12));
}
shader_body {
  ${f05PZ}
  vec2 cl = vec2(-0.45, -0.08), cr = vec2(0.45, -0.08);
  float packL = 0.17 + 0.07 * sin(q12 * 0.4), packR = 0.17 - 0.07 * sin(q12 * 0.4);
  vec2 rl = trReel(p - cl, q11, packL, px), rr2 = trReel(p - cr, -q14, packR, px);
  vec3 ch = vec3(0.0);
  ch.r = rl.x * (0.5 + 0.8 * q29 + 0.8 * q10) + rl.y * (0.4 + 1.0 * q29 + 0.6 * q10);
  ch.g = rr2.x * (0.5 + 0.8 * q27 + 0.8 * q15) + rr2.y * (0.4 + 1.0 * q27 + 0.6 * q15);
  // the tape: reel - roller - heads - roller - reel
  vec2 ga = vec2(-0.74, 0.3), gb = vec2(0.74, 0.3);
  vec2 ta = cl + vec2(-packL, 0.0), tb = cr + vec2(packR, 0.0);
  float dt = min(min(trSeg(p, ta, ga), trSeg(p, ga, gb)), trSeg(p, gb, tb));
  float tape = 1.0 - smoothstep(0.004, 0.004 + px, dt);
  float run = 0.6 + 0.4 * sin((p.x - abs(p.y - 0.3) * sign(p.x)) * 60.0 - q13);
  ch.b += tape * run * (0.35 + 0.9 * q28 + 0.7 * q16) * (1.0 - step(0.5, rl.x + rr2.x) * 0.0);
  float rollers = (1.0 - smoothstep(0.022, 0.022 + px, length(p - ga))) + (1.0 - smoothstep(0.022, 0.022 + px, length(p - gb)));
  ch.b += rollers * (0.3 + 0.5 * q28);
  // three heads under the tape: one per band
  vec3 heads = vec3(0.0);
  for (int k = 0; k < 3; k++) {
    float band = float(k);
    ${BAND_LVL}
    vec2 hb = abs(p - vec2((band - 1.0) * 0.15, 0.34)) - vec2(0.055, 0.034);
    float hd = max(hb.x, hb.y);
    heads += ((1.0 - smoothstep(0.0, px, hd)) * (0.2 + 0.7 * lvl + 1.2 * env) + exp(-max(hd, 0.0) * 40.0) * 0.5 * env) * ${BAND3};
  }
  ch += heads;
  ${tail(C, '0.5 + p.x', '0.4 - p.y * 0.3')}
}`;

  // -- Turntable: a record from above, turning (q13). Its grooves lie in three zones, the lows outside and the highs
  //    inside; two sheens of light lie across them, a kick sends a ripple outward (q11), and the arm rides along.
  const f05TurnComp = (C) => `
float ttSeg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }
shader_body {
  ${f05P}
  float px = fwidth(p.x) + 1e-5;
  float r = length(p), th = atan(p.y, p.x);
  float R = 0.47;
  float disc = 1.0 - smoothstep(R, R + px, r);
  float gz = clamp((r - 0.16) / (R - 0.16), 0.0, 1.0);
  float ga = r * 85.0;
  float fg = fwidth(ga);
  float groove = (0.35 + 0.65 * pow(0.5 + 0.5 * sin(ga * ${TAU}), 2.0) * clamp(1.4 - fg * 2.2, 0.0, 1.0)) * smoothstep(0.16, 0.17, r) * disc;
  float sheen = pow(abs(cos(th - 0.9 + 0.12 * sin(q12))), 12.0);
  float wob = 0.6 + 0.4 * sin((th + q13) * 3.0 + r * 30.0);                // the sound in the groove, turning with the record
  vec3 zone = vec3(smoothstep(0.6, 0.7, gz), smoothstep(0.27, 0.37, gz) * (1.0 - smoothstep(0.6, 0.7, gz)), 1.0 - smoothstep(0.27, 0.37, gz));
  vec3 lv = vec3(0.25 + 0.9 * q29 + 0.7 * q10, 0.25 + 0.9 * q27 + 0.7 * q15, 0.25 + 1.0 * q28 + 0.7 * q16);
  vec3 ch = zone * lv * groove * (0.2 + 0.95 * sheen + 0.35 * wob * (lv - 0.25));
  ch.r += groove * pow(0.5 + 0.5 * sin(r * 26.0 - q11), 10.0) * q10 * 1.2;
  // the label: four fields turning, and the spindle
  float label = (1.0 - smoothstep(0.15, 0.15 + px, r)) * smoothstep(0.012, 0.012 + px, r);
  float fields = 0.35 + 0.65 * smoothstep(-0.1, 0.1, sin((th + q13) * 2.0)) * smoothstep(0.05, 0.06, r);
  ch.g += label * fields * (0.25 + 0.7 * q27 + 0.6 * q15);
  ch.r += label * (1.0 - fields) * (0.2 + 0.5 * q29);
  ch += vec3(0.3, 0.3, 0.45) * (1.0 - smoothstep(0.003, 0.003 + px, abs(r - R)));
  // the arm, its head resting in the grooves
  vec2 pv = vec2(0.6, -0.4), hd = vec2(0.31 + 0.02 * sin(q12 * 0.5), 0.17);
  float arm = 1.0 - smoothstep(0.006, 0.006 + px, ttSeg(p, pv, hd));
  float pivot = 1.0 - smoothstep(0.04, 0.04 + px, length(p - pv));
  vec2 hb = abs(p - hd) - vec2(0.028, 0.018);
  float headv = 1.0 - smoothstep(0.0, px, max(hb.x, hb.y));
  ch = mix(ch, vec3(0.1, 0.12, 0.3 + 0.6 * q28 + 0.8 * q16), clamp(arm + pivot + headv, 0.0, 1.0));
  ch.b += exp(-length(p - hd) * 30.0) * (0.3 + q28 + 1.5 * q16);
  ${tail(C, 'r * 1.6', '0.45 - r * 0.4')}
}`;

  // -- Needle Meters: three meters, one per band. The needles are driven by springs (q11, q14, q17: they overshoot on
  //    a hit); the part of the scale a needle has passed is lit, the last part of the scale glows when it gets there.
  const f05MeterComp = (C) => `
float nmSeg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }
shader_body {
  ${f05P}
  float cw = ax / 3.0;
  float i = clamp(floor(p.x / cw + 1.5), 0.0, 2.0);
  float sc = min(cw, 0.62) / 0.6;
  vec2 q = vec2(p.x - (i - 1.0) * cw, p.y) / sc;
  float px = (fwidth(p.x) + 1e-5) / sc;
  float band = i;
  ${BAND_LVL}
  float val = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  vec2 d = q - vec2(0.0, 0.2);
  float dr = length(d);
  float a = atan(d.x, -d.y);
  float inArc = 1.0 - smoothstep(0.71, 0.73, abs(a));
  float arc = inArc * (1.0 - smoothstep(0.004, 0.004 + px, abs(dr - 0.36)));
  float ta = a / 0.11667;
  float tf = abs(fract(ta + 0.5) - 0.5) * 0.11667 * dr;
  float major = step(abs(fract(ta / 3.0 + 0.5) - 0.5), 0.17);
  float tick = inArc * (1.0 - smoothstep(0.003, 0.003 + px, tf)) * smoothstep(0.36, 0.36 + px, dr) * (1.0 - smoothstep(0.383 + 0.022 * major, 0.383 + 0.022 * major + px, dr));
  float na = -0.7 + 1.4 * clamp(val, 0.0, 1.0);
  float lit = 1.0 - smoothstep(na, na + 0.03, a);
  float hot = smoothstep(0.33, 0.37, a);
  vec2 nd = vec2(sin(na), -cos(na));
  float needle = 1.0 - smoothstep(0.005, 0.005 + px, nmSeg(d, -0.04 * nd, 0.35 * nd));
  float cap = 1.0 - smoothstep(0.03, 0.03 + px, dr);
  vec2 bx = abs(q - vec2(0.0, 0.03)) - vec2(0.27, 0.24);
  float boxd = max(bx.x, bx.y);
  float frame = 1.0 - smoothstep(0.004, 0.004 + px, abs(boxd));
  float inside = 1.0 - smoothstep(0.0, px, boxd);
  float glowv = inside * exp(-dr * 3.2) * (0.1 + 0.5 * lvl + 0.4 * env);
  float v = frame * (0.3 + 0.4 * env) + inside * ((arc + tick) * (0.22 + 0.95 * lit * (0.5 + lvl)) + needle * (0.7 + 0.6 * env) + cap * 0.5 + glowv * 0.6);
  vec3 ch = v * ${BAND3};
  ch += vec3(0.7, 0.45, 0.0) * inside * (arc + tick) * hot * (0.25 + 1.2 * smoothstep(0.72, 0.9, val));
  ${tail(C, '0.5 + q.x * 1.5', '0.3 + 0.3 * inside')}
}`;

  // -- Piano Roll: 24 lanes, the highs on top; bars travel to the left (q13) and cross the play line. The bar on the
  //    line is the one that sounds: it lights with its band, and the line flashes in that lane on the band's onset.
  const f05RollComp = (C) => `
float prH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  ${f05P}
  float rows = 24.0;
  float v = (p.y / ay + 0.5) * rows;
  float row = floor(v);
  float fy = fract(v) - 0.5;
  float pv = rows / ay * (fwidth(p.y) + 1e-5);
  float pu = 5.0 * (fwidth(p.x) + 1e-5);
  float band = row < 8.0 ? 2.0 : (row < 16.0 ? 1.0 : 0.0);
  ${BAND_LVL}
  float off = q13 * (1.0 + 0.0 * row) + row * 3.7;
  float u = p.x * 5.0 + off;
  float cell = floor(u), fxu = fract(u);
  float h = prH(vec2(cell, row));
  float len = 0.35 + 0.6 * fract(h * 7.7);
  float bar = step(0.6, h) * smoothstep(0.04, 0.04 + pu, fxu) * (1.0 - smoothstep(len, len + pu, fxu)) * (1.0 - smoothstep(0.32, 0.32 + pv, abs(fy)));
  float lineX = -0.3 * ax;
  float ul = lineX * 5.0 + off;
  float cl = floor(ul), fl = fract(ul);
  float hl = prH(vec2(cl, row));
  float sounding = step(0.6, hl) * step(0.04, fl) * step(fl, 0.35 + 0.6 * fract(hl * 7.7));
  float mine = sounding * (1.0 - step(0.5, abs(cl - cell)));
  float played = step(p.x, lineX);
  float edge = 0.75 + 0.25 * smoothstep(0.32, 0.2, abs(fy));
  float val = bar * edge * (0.14 + 0.22 * lvl * (1.0 - 0.6 * played) + mine * (0.5 + 0.9 * lvl + 1.0 * env));
  val += sounding * exp(-abs(p.x - lineX) * 26.0) * (1.0 - smoothstep(0.4, 0.5, abs(fy))) * (0.25 + 0.5 * lvl + 1.3 * env);
  vec3 ch = val * ${BAND3};
  ch.b += (1.0 - smoothstep(0.44, 0.5, abs(fy))) * 0.035;
  ch += vec3(0.22, 0.22, 0.3) * exp(-abs(p.x - lineX) * 160.0) * (0.6 + 0.5 * (q29 + q27 + q28));
  ${tail(C, 'uv.y', '0.3 + 0.3 * uv.x')}
}`;

  // -- Turbine: two rows of curved blades, the front one turning with the lows (q11), the one behind it the other way
  //    with the mids (q14); the lights around the casing follow the hats (q17 counts them).
  const f05TurbineComp = (C) => `
float tbStage(vec2 p, float N, float rot, float swirl, float r0, float r1, float px) {
  float r = length(p), th = atan(p.y, p.x);
  float a = th * N / ${TAU} + rot + (r - r0) * swirl;
  float f = fract(a);
  float m = smoothstep(r0, r0 + px, r) * (1.0 - smoothstep(r1, r1 + px, r));
  float fa = N / (${TAU} * max(r, 0.02)) * px;
  float blade = smoothstep(0.0, fa, f) * (1.0 - smoothstep(0.64, 0.64 + fa, f));
  return m * blade * (0.15 + 0.85 * pow(f / 0.64, 1.5));
}
shader_body {
  ${f05P}
  float px = fwidth(p.x) + 1e-5;
  float r = length(p), th = atan(p.y, p.x);
  // both rows reach equally far (1.12.12, owner; the one behind used to stand out past the front one)
  float front = tbStage(p, 16.0, q11, 5.0, 0.1, 0.44, px);
  float back = tbStage(p, 11.0, -q14, -4.0, 0.1, 0.44, px);
  vec3 ch = vec3(0.0);
  ch.r = front * (0.4 + 0.9 * q29 + 0.6 * q10) + front * smoothstep(0.3, 0.44, r) * q10 * 0.8;
  ch.g = back * (1.0 - step(0.02, front)) * (0.3 + 0.9 * q27 + 0.7 * q15);
  // the spinner in the middle, with a mark that shows the turning
  float hub = 1.0 - smoothstep(0.1, 0.1 + px, r);
  float mark = pow(0.5 + 0.5 * sin(th + q11 * ${TAU} / 16.0 + r * 40.0), 4.0);
  ch.r += hub * (0.12 + 0.5 * mark * (0.4 + q29 + q10));
  ch += hub * vec3(0.25) * exp(-length(p - vec2(-0.03, -0.035)) * 30.0);
  // the casing and its lights
  float casing = (1.0 - smoothstep(0.004, 0.004 + px, abs(r - 0.46))) + (1.0 - smoothstep(0.004, 0.004 + px, abs(r - 0.515)));
  float la = th * 24.0 / ${TAU};
  float lid = mod(floor(la), 24.0);
  float dotd = length(vec2((fract(la) - 0.5) * ${TAU} * r / 24.0, r - 0.4875));
  float on = step(0.6, fract(lid * 0.618 + q17 * 0.381));
  ch.b += casing * (0.3 + 0.5 * q28) + ((1.0 - smoothstep(0.013, 0.013 + px, dotd)) + exp(-dotd * 60.0) * on * q16) * (0.2 + 0.6 * q28 + 2.0 * q16 * on);
  ${tail(C, 'r * 1.6', '0.45 - r * 0.4')}
}`;

  // ---- 1.9.0, f06: nature ----------------------------------------
  // ---- nature scenes (fork f06). All are drawn in the composite alone. -----------------------------------------
  const f06HEAD = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float ax = aspect.x / ${SHORT}, ay = aspect.y / ${SHORT};`;
  const f06CNT = 'float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);';

  // -- Petal Bloom: a flower of three rings of petals, one ring per band. A ring opens as far as its band is loud
  //    and jumps open on its onsets; the rings turn slowly against each other (q12).
  const f06petalComp = (C) => `
// one ring of n petals: x = inside, y = along the petal (0..1), z = across it (-1..1)
vec3 pbRing(vec2 p, float n, float turn, float len, float px) {
  float r = length(p), th = atan(p.y, p.x) + turn;
  float a = th * n / ${TAU};
  float f = fract(a) - 0.5;
  float t = r / len;
  float wdt = 0.5 * sin(3.14159 * pow(clamp(t, 0.0, 1.0), 0.7));
  float fa = n / (${TAU} * max(r, 0.02)) * px;
  return vec3(smoothstep(0.0, fa, wdt - abs(f)) * step(t, 1.0), t, f / max(wdt, 0.01));
}
float pbShade(vec3 k) { return (0.35 + 0.65 * k.y) * (1.0 - 0.55 * smoothstep(0.55, 1.0, abs(k.z))) + 0.5 * (1.0 - smoothstep(0.0, 0.1, abs(k.z))) * k.y; }
shader_body {
  ${f06HEAD}
  vec3 k0 = pbRing(p, 7.0, q12, 0.3 + 0.32 * q29 + 0.14 * q10, px);
  vec3 k1 = pbRing(p, 6.0, -q12 * 1.4 + 0.4, 0.2 + 0.26 * q27 + 0.12 * q15, px);
  vec3 k2 = pbRing(p, 5.0, q12 * 2.0 + 1.1, 0.11 + 0.18 * q28 + 0.09 * q16, px);
  vec3 ch = vec3(k0.x * pbShade(k0) * (0.4 + 0.8 * q29 + 0.7 * q10), 0.0, 0.0);
  ch = mix(ch, vec3(0.0, pbShade(k1) * (0.4 + 0.8 * q27 + 0.7 * q15), 0.0), k1.x);
  ch = mix(ch, vec3(0.0, 0.0, pbShade(k2) * (0.45 + 0.9 * q28 + 0.8 * q16)), k2.x);
  float r = length(p);
  float heart = 1.0 - smoothstep(0.04, 0.04 + 2.0 * px, r);
  ch = mix(ch, vec3(0.9, 0.7, 0.2) * (0.5 + 0.6 * q29 + 0.6 * q10), heart);
  // pollen let go by the hats
  vec2 g = p * 9.0 + vec2(0.0, q12 * 1.5);
  float h = fract(sin(dot(floor(g), vec2(12.9898, 78.233))) * 43758.5453);
  float dust = smoothstep(0.09, 0.03, length(fract(g) - 0.5 - 0.3 * vec2(sin(h * 40.0 + q12 * 3.0), cos(h * 70.0)))) * step(0.72, h);
  ch.b += dust * (0.1 + 0.5 * q28 + 1.0 * q16 * fract(h * 31.0)) * (1.0 - max(k0.x, max(k1.x, k2.x)));
  ${tail(C, 'r * 2.0', '0.5 - r * 0.6')}
}`;

  // -- Tree Rings: the cut through a trunk. The rings grow outward (q13), each belongs to one band, is as wide as
  //    that band is loud, and some light up on its onsets.
  const f06ringsComp = (C) => `shader_body {
  ${f06HEAD}
  vec2 c = p - vec2(0.06 * sin(q12 * 0.3), 0.04 * cos(q12 * 0.23));
  float r = length(c), th = atan(c.y, c.x);
  float rd = r * (1.0 + 0.09 * sin(3.0 * th + 1.0) + 0.05 * sin(5.0 * th + q12 * 0.5) + 0.025 * sin(9.0 * th - q12 * 0.3));
  float a = rd * 24.0 - q13;
  float k = floor(a), f = fract(a);
  float band = mod(k, 3.0);
  ${BAND_LVL}
  ${f06CNT}
  float h = fract(sin(k * 127.1) * 43758.5453);
  float flare = env * step(0.5, fract(h * 7.0 + cnt * 0.381));
  float w = min(0.46, 0.08 + 0.12 * h + 0.3 * lvl + 0.25 * flare);
  float line = 1.0 - smoothstep(w, w + 24.0 * px, abs(f - 0.5));
  float grain = 0.8 + 0.2 * sin(th * 80.0 + rd * 30.0);
  vec3 ch = line * grain * (0.2 + 0.7 * lvl + 1.2 * flare) * ${BAND3};
  // two cracks from the pith
  float crack = (1.0 - smoothstep(0.0, 0.004 + 0.01 * r, abs(sin(th - 0.7)) * r)) * step(0.0, cos(th - 0.7)) + (1.0 - smoothstep(0.0, 0.003 + 0.008 * r, abs(sin(th + 1.9)) * r)) * step(0.0, cos(th + 1.9));
  ch *= 1.0 - 0.8 * clamp(crack, 0.0, 1.0);
  ch.r += exp(-r * r / 0.002) * (0.3 + 0.6 * q29 + 0.6 * q10);
  ${tail(C, 'r * 1.5', '0.5 - r * 0.5')}
}`;

  // -- Firefly Meadow: fireflies wander over grass in three depths. Each belongs to one band, glows slowly with it
  //    and blinks on its onsets (other ones every time: q11, q14, q17 count the onsets). The grass leans with the bass.
  const f06fireflyComp = (C) => `
float ffH(vec2 c, float k) { return fract(sin(dot(c, vec2(12.9898, 78.233)) + k * 37.7) * 43758.5453); }
shader_body {
  ${f06HEAD}
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 3; i++) {
    float L = float(i);
    float n = 4.0 + L * 2.5;
    vec2 g = p * n + vec2(L * 13.7 + q12 * 0.15 * (1.0 + L), L * 5.3);
    vec2 c = floor(g);
    vec2 f = fract(g) - 0.5;
    float h = ffH(c, L);
    float band = floor(h * 3.0);
    ${BAND_LVL}
    ${f06CNT}
    vec2 o = 0.28 * vec2(sin(q12 * (1.5 + 2.0 * fract(h * 7.3)) + h * 40.0), cos(q12 * (1.2 + 2.0 * fract(h * 3.1)) + h * 70.0));
    float d = length(f - o);
    float blink = env * step(0.5, fract(h * 7.0 + cnt * 0.381));
    float slow = pow(0.5 + 0.5 * sin(q12 * 3.0 + h * 50.0), 4.0);
    float sz = 0.035 + 0.02 * blink;
    float v = (smoothstep(sz, sz * 0.4, d) + 0.5 * exp(-d * d / (sz * sz * 9.0))) * step(0.3, fract(h * 5.3));
    ch += v * (0.2 + 0.9 * lvl * slow + 1.5 * blink) * (1.0 - 0.2 * L) * ${BAND3};
  }
  ${STARS('1.0 - smoothstep(-0.1, 0.25, p.y)', 'star')}
  float yb = 0.5 * ay - p.y;
  float grass = 0.0;
  for (int i = 0; i < 2; i++) {
    float L = float(i);
    float n = 26.0 + 17.0 * L;
    float gx = p.x * n + L * 3.3;
    for (int j = -1; j <= 1; j++) {
      float cid = floor(gx) + float(j);
      float h = ffH(vec2(cid, 3.0), L + 5.0);
      float bh = (0.1 + 0.16 * h) * (1.0 + 0.15 * q29);
      float t = yb / bh;
      float bend = 0.8 * (h - 0.5) + 0.5 * sin(q12 * 2.0 + cid * 0.4) * (0.4 + q29) + 0.6 * q10 * (fract(h * 9.1) - 0.5);
      float xx = gx - (cid + 0.5) - bend * t * t;
      grass = max(grass, smoothstep(0.0, n * px, 0.42 * (1.0 - t) - abs(xx)) * (0.6 + 0.4 * L));
    }
  }
  ch *= 1.0 - grass;
  ch.g += grass * (0.07 + 0.22 * q27);
  ch.r += grass * (0.03 + 0.1 * q29);
  ${tail(C, 'uv.y', '0.2 + uv.y * 0.6', 'col += ' + C('white') + ' * star * (1.0 - grass) * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Kelp Sway: strands of kelp stand in four depths. Each belongs to one band and sways with it; a light
  //    runs up it and is pushed on by its onsets (q11, q14, q17 are the three phases).
  const f06kelpComp = (C) => `
float ksH(float n, float k) { return fract(sin(n * 127.1 + k * 37.7) * 43758.5453); }
shader_body {
  ${f06HEAD}
  float yb = 0.5 * ay - p.y;
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 4; i++) {
    float L = float(3 - i);
    float n = 3.0 + L * 1.6;
    float gx = p.x * n + L * 7.7;
    float yy = yb * (1.0 + 0.25 * L);
    vec3 c = vec3(0.0);
    float cov = 0.0;
    for (int j = -1; j <= 1; j++) {
      float cid = floor(gx) + float(j);
      float h = ksH(cid, L);
      float band = floor(h * 3.0);
      ${BAND_LVL}
      float ph = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
      float topv = (0.5 + 0.45 * fract(h * 7.3)) * ay * (1.0 + 0.25 * L);
      // every strand moves with its own band: a wave runs up it (as wide as the band is loud), and an onset of the
      // band throws its strands over (q13, q30, q31: a sprung lean per band - lows one way, mids the other) before
      // they swing back; a slow current, different in every depth, lies under it all
      float hgt = yy / ay;
      float lean = band < 0.5 ? q13 : (band < 1.5 ? q30 : q31);
      float sway = sin(yy * 3.0 - ph * 0.4 + h * 6.28) * (0.1 + 0.3 * lvl) * hgt + 0.1 * sin(q12 * 0.9 + L * 1.7) * hgt
                 + lean * (0.6 + 0.8 * fract(h * 5.1)) * pow(hgt, 1.5);
      float xx = gx - (cid + 0.5) - sway;
      float leaf = pow(0.5 + 0.5 * sin(yy * 22.0 + h * 10.0 + sign(xx) * 1.5), 3.0);
      float w = (0.035 + 0.11 * leaf) * smoothstep(topv, topv - 0.12, yy);
      float m = smoothstep(0.0, n * px, w - abs(xx));
      float pulse = pow(0.5 + 0.5 * sin(yy * 5.0 - ph), 6.0);
      c = max(c, m * (0.14 + 0.5 * lvl + 1.1 * pulse * (0.3 + env + lvl)) * (0.6 + 0.4 * smoothstep(w, 0.0, abs(xx))) * ${BAND3});
      cov = max(cov, m);
    }
    ch = mix(ch, c * (1.0 - 0.2 * L), cov);
  }
  // light falling in from above
  float shaft = pow(0.5 + 0.5 * sin(p.x * 7.0 + p.y * 2.5 + q12), 4.0) * smoothstep(0.5 * ay, -0.5 * ay, p.y);
  ch.b += shaft * (0.05 + 0.12 * q28);
  ch.g += shaft * 0.03;
  ${tail(C, 'uv.y', '0.7 - uv.y * 0.6')}
}`;

  // -- Shell Spiral: the chambers of a spiral shell. The shell turns (q12), the chambers run along the spiral
  //    (q13); every chamber belongs to one band, and some flash on its onsets.
  const f06shellComp = (C) => `shader_body {
  ${f06HEAD}
  float r = length(p) + 1e-4, th = atan(p.y, p.x) + q12;
  float lr = log(r) / 0.2;
  float w = fract((lr - th) / ${TAU});                  // across the whorl: 0 inner wall .. 1 outer wall
  float tot = lr - ${TAU} * w;                          // the angle along the spiral
  float ca = tot * 7.0 / ${TAU} + 0.45 * sin(w * 3.14159) + q13;
  float k = floor(ca), cf = fract(ca);
  float band = mod(k, 3.0);
  ${BAND_LVL}
  ${f06CNT}
  float h = fract(sin(k * 127.1) * 43758.5453);
  float wall = 1.0 - smoothstep(0.004, 0.004 + px, min(w, 1.0 - w) * r * 1.2566);
  float sept = 1.0 - smoothstep(0.003, 0.003 + px, min(cf, 1.0 - cf) * r * 0.8976);
  float flare = env * step(0.5, fract(h * 7.0 + cnt * 0.381));
  float fill = (0.1 + 0.6 * lvl * (0.4 + 0.6 * h) + 1.1 * flare) * (0.35 + 0.65 * sin(w * 3.14159)) * (0.6 + 0.4 * cf);
  float lines = max(wall, sept);
  float mid = smoothstep(0.012, 0.05, r);
  vec3 ch = mid * (fill * (1.0 - lines) * ${BAND3} + lines * vec3(0.3, 0.3, 0.45) * (0.5 + 0.5 * q28));
  ch.r += (1.0 - mid) * (0.4 + 0.6 * q29 + 0.6 * q10);
  ${tail(C, 'w', '0.5 - r * 0.5')}
}`;

  // -- Vine Climb: five vines climb (q13); the leaves of each belong to one band, are as large as it is loud, and
  //    some unfold further on its onsets.
  const f06vineComp = (C) => `
float vcH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
shader_body {
  ${f06HEAD}
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float b = float(i);
    float band = mod(b, 3.0);
    ${BAND_LVL}
    ${f06CNT}
    float x0 = (b - 2.0) * 0.2 * ax;
    float yy = -p.y + q13 + b * 0.31;
    float stem = 1.0 - smoothstep(0.005, 0.005 + px, abs(p.x - x0 - 0.07 * sin(yy * 5.0 + b * 2.0)));
    float li = floor(yy / 0.1396263);
    float acc = 0.0;
    for (int j = -1; j <= 1; j++) {
      float l = li + float(j);
      float yc = (l + 0.5) * 0.1396263;
      float side = mod(l, 2.0) < 0.5 ? 1.0 : -1.0;
      float h = vcH(mod(l, 18.0) + b * 18.0);
      float pop = env * step(0.5, fract(h * 7.0 + cnt * 0.381));
      vec2 d = vec2(p.x - x0 - 0.07 * sin(yc * 5.0 + b * 2.0), yy - yc);
      d.x *= side;
      vec2 e = vec2(d.x * 0.85 + d.y * 0.53, d.y * 0.85 - d.x * 0.53);
      float len = 0.17 * (0.6 + 0.5 * lvl + 0.6 * pop);
      float tt = e.x / len;
      float wd = 0.34 * len * sin(3.14159 * clamp(tt, 0.0, 1.0));
      float m = smoothstep(0.0, px, wd - abs(e.y)) * step(0.0, tt) * step(tt, 1.0);
      float vn = 1.0 - smoothstep(0.0, 0.003, abs(e.y));
      acc = max(acc, m * (0.3 + 0.6 * lvl + 1.0 * pop) * (0.55 + 0.45 * tt) * (1.0 - 0.6 * vn));
    }
    ch += (acc + stem * (0.25 + 0.5 * lvl)) * ${BAND3};
  }
  ${tail(C, 'uv.y', '0.3 + 0.4 * uv.y')}
}`;

  // ---- 1.9.0, f07: light and optics ----------------------------------------
  // ---- light and optics (all drawn in the composite alone) --------------------------------------------------------
  const f07P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT};`;

  // -- Caustic Pool: the floor of a pool seen from above. Three nets of light (one per band) lie on the tiles; the
  //    water bends tiles and nets alike, and every kick sends a ripple out from the middle (q11).
  const f07CausticComp = (C) => `
float cpNet(vec2 x, float t) {
  vec2 w = x + 0.35 * vec2(sin(x.y * 1.7 + t), sin(x.x * 1.9 - t * 1.1));
  w += 0.22 * vec2(sin(w.y * 3.1 - t * 1.3), sin(w.x * 2.7 + t * 0.9));
  float v = abs(sin(w.x * 2.2 + sin(w.y * 1.3 + t))) * abs(sin(w.y * 2.0 + sin(w.x * 1.5 - t)));
  return pow(1.0 - v, 6.0);
}
shader_body {
  ${f07P}
  float r = length(p);
  vec2 x = p * 3.2 + p / max(r, 0.05) * 0.07 * sin(r * 22.0 - q11) * (0.25 + q10);
  float t = q12;
  vec3 ch = vec3(cpNet(x, t) * (0.3 + 1.0 * q29 + 0.7 * q10),
                 cpNet(x * 1.6 + 7.0, t * 1.3 + 2.0) * (0.25 + 1.0 * q27 + 0.7 * q15),
                 cpNet(x * 2.7 + 13.0, t * 1.7 + 5.0) * (0.2 + 1.0 * q28 + 0.8 * q16));
  vec2 tl = x * 1.5 + 0.08 * vec2(sin(x.y * 3.0 + t), sin(x.x * 3.0 - t));
  vec2 tf = abs(fract(tl) - 0.5);
  float grout = smoothstep(0.46, 0.49, max(tf.x, tf.y));
  ch *= 1.0 - 0.65 * grout;
  ch += vec3(0.03, 0.05, 0.1) * (1.0 - grout);
  ${tail(C, '0.5 + 0.5 * sin(tl.x * 0.7)', '0.6 - r * 0.4')}
}`;

  // -- Crystal Split: a beam falls from above into a six-sided crystal that turns slowly, and leaves it below split
  //    in three, one beam per band; each is as wide and bright as its band is loud, and the louder the music the
  //    wider they part (q13). Packets of light run along the beams, pushed on by the kick (q11).
  const f07CrystalComp = (C) => `
float csHex(vec2 d) { d = abs(d); return max(dot(d, vec2(0.5, 0.8660254)), d.x); }
float csBeam(vec2 p, vec2 a, vec2 dir, float w0, float grow, float len) {
  vec2 pa = p - a;
  float al = dot(pa, dir);
  float dp = abs(pa.x * dir.y - pa.y * dir.x);
  float w = w0 + grow * max(al, 0.0);
  return step(0.0, al) * step(al, len) * (0.8 * smoothstep(w, w * 0.5, dp) + 0.35 * exp(-dp / (w * 2.5)));
}
shader_body {
  ${f07P}
  float ay = aspect.y / ${SHORT};
  p.y += 0.2;
  vec2 pin = vec2(0.0, -0.17), pout = vec2(0.0, 0.17);
  vec2 src = vec2(0.12 * sin(q12 * 0.5), -0.7 * ay);
  vec2 din = normalize(pin - src);
  float inb = csBeam(p, src, din, 0.006 + 0.006 * q10, 0.0, length(pin - src)) * (0.75 + 0.25 * sin(dot(p - src, din) * 40.0 - q11));
  float thru = csBeam(p, pin, vec2(0.0, 1.0), 0.008, 0.03, 0.34);
  float spr = 0.5 + 0.9 * q13;
  float a0 = -0.6 * spr + 0.12 * sin(q12 * 0.3), a1 = 0.12 * sin(q12 * 0.3), a2 = 0.6 * spr + 0.12 * sin(q12 * 0.3);
  float dx = length(p - pout);
  float pk = (0.7 + 0.3 * sin(dx * 30.0 - q11)) * exp(-dx * 0.3) * 1.3;
  vec3 ch = vec3(csBeam(p, pout, vec2(sin(a0), cos(a0)), 0.007, 0.035 + 0.06 * q29, 9.0) * (0.35 + 1.0 * q29 + 0.8 * q10),
                 csBeam(p, pout, vec2(sin(a1), cos(a1)), 0.007, 0.03 + 0.06 * q27, 9.0) * (0.35 + 1.0 * q27 + 0.8 * q15),
                 csBeam(p, pout, vec2(sin(a2), cos(a2)), 0.007, 0.03 + 0.06 * q28, 9.0) * (0.35 + 1.0 * q28 + 0.8 * q16)) * pk;
  ch += vec3(inb) * (0.4 + 0.4 * q29 + 0.5 * q10) + vec3(thru) * 0.3;
  float cr = cos(q12 * 0.25), sr = sin(q12 * 0.25);
  vec2 hp = vec2(p.x * cr - p.y * sr, p.x * sr + p.y * cr);
  float hd = csHex(hp) - 0.17 * (1.0 + 0.05 * q10);
  float facet = 0.5 + 0.5 * sin(atan(hp.y, hp.x) * 3.0);
  ch += vec3(0.04, 0.06, 0.11) * step(hd, 0.0) * (1.0 + 0.7 * facet + 4.0 * exp(hd * 30.0)) + vec3(0.45, 0.55, 0.8) * (1.0 - smoothstep(0.003, 0.006, abs(hd))) * (0.6 + 0.5 * q10);
  ${STARS('1.0', 'star')}
  float rr = length(p);
  ${tail(C, '0.5 + p.x', '0.5 - rr * 0.4', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Flare Chain: a light wanders over the picture; its reflections inside the lens (discs and hexagons, each
  //    belonging to one band) lie on the line through the middle and swell with their band.
  const f07FlareComp = (C) => `
float fcHex(vec2 d) { d = abs(d); return max(dot(d, vec2(0.5, 0.8660254)), d.x); }
shader_body {
  ${f07P}
  vec2 lp = vec2(0.36 * ax * cos(q12 * 0.7), 0.3 * sin(q12 * 1.1 + 1.0));
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 10; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float h = fract(k * 0.618 + 0.33);
    float pos = -1.6 + 2.2 * h;
    float sz = (0.03 + 0.09 * fract(h * 7.3)) * (0.8 + 0.5 * lvl + 0.5 * env) * (1.0 + 0.4 * abs(pos));
    vec2 d = p - lp * pos;
    float dd = mod(k, 2.0) < 0.5 ? length(d) : fcHex(d) * 1.1;
    float disc = (1.0 - smoothstep(sz * 0.93, sz, dd)) * (0.22 + 0.78 * smoothstep(sz * 0.5, sz, dd));
    ch += disc * (0.25 + 0.7 * lvl + 0.8 * env) * ${BAND3};
  }
  vec2 dl = p - lp;
  float r2 = dot(dl, dl), r1 = sqrt(r2);
  float core = 0.004 * (1.0 + 1.5 * q10) / (r2 + 0.004);
  float streak = exp(-abs(dl.y) * (60.0 - 25.0 * min(1.0, q10))) * exp(-abs(dl.x) * 1.6) * (0.5 + q29 + q10);
  float th = atan(dl.y, dl.x);
  float spike = pow(abs(cos(th * 3.0 + q12 * 0.5)), 40.0) * exp(-r1 * 5.0) * (0.4 + q28 + q16);
  float halo = (1.0 - smoothstep(0.0, 0.012, abs(r1 - 0.3 * (1.0 + 0.15 * q15)))) * (0.15 + 0.5 * q27 + 0.6 * q15);
  ch += vec3(core + streak, core * 0.8 + halo, core * 0.8 + spike + 0.4 * streak);
  ${STARS('1.0', 'star')}
  float rr = length(p);
  ${tail(C, 'rr', '0.4', 'col += ' + C('white') + ' * star * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Bokeh Field: lights far out of focus, in five depths: flat round discs with a bright rim. Each belongs to one band and opens up with it.
  const f07BokehComp = (C) => `
float bkH(vec2 c, float k) { return fract(sin(dot(c, vec2(12.9898, 78.233)) + k * 37.7) * 43758.5453); }
shader_body {
  ${f07P}
  float pxs = fwidth(p.x) + 1e-5;
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float L = float(i);
    float n = 2.0 + L * 1.1;
    vec2 g = p * n + vec2(L * 13.7 + q12 * (0.5 - 0.08 * L), L * 7.9 + 0.2 * sin(q12 * 0.7 + L));
    vec2 c = floor(g);
    vec2 f = fract(g) - 0.5;
    float h = bkH(mod(c, 64.0), L);
    float band = floor(h * 3.0);
    ${BAND_LVL}
    vec2 o = (vec2(fract(h * 7.31), fract(h * 13.7)) - 0.5) * 0.2;
    float sz = min(0.38, (0.16 + 0.12 * fract(h * 3.7)) * (0.8 + 0.5 * lvl + 0.45 * env));
    vec2 d = f - o;
    float dd = length(d);
    float aa = pxs * n * 1.5;
    float disc = (1.0 - smoothstep(sz - aa, sz, dd)) * (0.3 + 0.7 * smoothstep(sz * 0.8, sz, dd)) * step(0.2, fract(h * 5.3));
    float tw = 0.7 + 0.3 * sin(q12 * 3.0 + h * 90.0);
    ch += disc * tw * (1.0 - L * 0.1) * (0.4 + 0.7 * lvl + 0.9 * env) * ${BAND3};
  }
  ${tail(C, 'uv.y', '0.3 + 0.3 * uv.x')}
}`;

  // -- Slat Light: light falls at a slant through the gaps of a blind into a dusty room. Every gap belongs to one
  //    band and opens as far as that band is loud; the shafts get softer on the way down and end as patches on the
  //    floor. The dust in them glitters with the hats.
  const f07ShaftComp = (C) => `shader_body {
  ${f07P}
  float sl = 0.5 + 0.08 * sin(q12 * 0.3);
  float u = (p.x + p.y * sl) / 0.17 + q13;
  float i = floor(u);
  float f = abs(fract(u) - 0.5);
  float band = mod(i + 300.0, 3.0);
  ${BAND_LVL}
  float h = fract(sin(i * 127.1) * 43758.5453);
  float open = 0.1 + 0.26 * lvl + 0.16 * env * step(0.3, h);
  float shaft = 1.0 - smoothstep(open, open + 0.03 + 0.2 * uv.y, f);
  float haze = 0.75 + 0.25 * sin(p.y * 9.0 - q12 * 2.0 + h * 20.0);
  float gain = 0.3 + 0.9 * lvl + 0.8 * env;
  vec3 ch = shaft * haze * exp(-uv.y * 1.1) * gain * ${BAND3};
  vec2 dg = p * 26.0 + vec2(q12 * 0.8, -q12 * 1.5);
  float dh = fract(sin(dot(floor(dg), vec2(12.9898, 78.233))) * 43758.5453);
  vec2 dq = fract(dg) - 0.5 - (vec2(fract(dh * 7.3), fract(dh * 13.7)) - 0.5) * 0.6;
  ch += vec3(0.5, 0.6, 1.0) * step(0.7, dh) * smoothstep(0.12, 0.0, length(dq)) * shaft * (0.25 + 0.8 * q28 + 1.3 * q16 * fract(dh * 31.0));
  float crisp = 1.0 - smoothstep(open, open + 0.04, f);
  float flr = smoothstep(0.84, 0.86, uv.y);
  ch = mix(ch, crisp * (0.35 + 0.5 * gain) * ${BAND3}, flr);
  ch += (1.0 - smoothstep(open, open + 0.02, f)) * step(uv.y, 0.045) * 1.3 * gain * ${BAND3};
  ${tail(C, 'uv.y', '0.55 - uv.y * 0.4')}
}`;

  // -- Neon Sign: six glass tubes on a wall - a ring, a triangle, a small diamond, a zigzag on each side and two
  //    bars. Each belongs to one band and glows as that band is loud; the onsets are counted (q11, q14, q17) and
  //    pick which tubes flare on a hit.
  const f07NeonComp = (C) => `
float nnSeg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0); return length(pa - ba * h); }
float nnTube(float d, float w) { return smoothstep(w, w * 0.35, d) + 0.55 * exp(-d * 26.0) + 0.2 * exp(-d * 7.0); }
float nnOn(float id, float cnt, float lvl, float env) {
  float h = fract(sin(id * 127.1 + 3.0) * 43758.5453);
  return (0.2 + 0.75 * lvl + 1.0 * env * step(0.4, fract(h * 3.0 + cnt * 0.381))) * (0.92 + 0.08 * sin(q12 * 400.0 + id * 7.0));
}
shader_body {
  ${f07P}
  float d0 = abs(length(p) - 0.2 * (1.0 + 0.06 * q10));
  vec2 t0 = vec2(0.0, -0.37), t1 = vec2(-0.32, 0.185), t2 = vec2(0.32, 0.185);
  float d1 = min(nnSeg(p, t0, t1), min(nnSeg(p, t1, t2), nnSeg(p, t2, t0)));
  float d2 = abs(abs(p.x) + abs(p.y) - 0.09) * 0.7071;
  vec2 m = vec2(abs(p.x), p.y);
  float dz = 9.0;
  for (int j = 0; j < 5; j++) {
    float fj = float(j);
    float sa = mod(fj, 2.0) < 0.5 ? -0.11 : 0.11;
    dz = min(dz, nnSeg(m, vec2(0.5 * ax * (0.56 + 0.075 * fj), sa), vec2(0.5 * ax * (0.635 + 0.075 * fj), -sa)));
  }
  float d5 = nnSeg(vec2(p.x, abs(p.y)), vec2(-0.26 * ax, 0.43), vec2(0.26 * ax, 0.43));
  // both zigzags are the lows' (they flare together): one on the hats flickered far more than the other
  vec3 ch = vec3(nnTube(d0, 0.007) * nnOn(0.0, q11, q29, q10) + nnTube(dz, 0.006) * nnOn(3.0, q11, q29, q10),
                 nnTube(d1, 0.006) * nnOn(1.0, q14, q27, q15) + nnTube(d5, 0.006) * nnOn(5.0, q14, q27, q15),
                 nnTube(d2, 0.005) * nnOn(2.0, q17, q28, q16));
  float rr = length(p);
  ${tail(C, '0.5 + p.y', '0.55 - rr * 0.4')}
}`;

  // -- Soap Film: a film of soap in slow flow, thicker toward the bottom. Its thickness decides which colours it
  //    throws back: each band lights the stripes of its own wavelength. The kick sends a tremble through it (q11).
  const f07SoapComp = (C) => `
float sfH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
float sfN(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(sfH(i), sfH(i + vec2(1.0, 0.0)), f.x), mix(sfH(i + vec2(0.0, 1.0)), sfH(i + vec2(1.0, 1.0)), f.x), f.y);
}
float sfFbm(vec2 x) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * sfN(x); x = x * 2.03 + vec2(13.1, 7.7); a *= 0.5; }
  return v;
}
shader_body {
  ${f07P}
  float t = q12;
  vec2 w = vec2(sfFbm(p * 1.6 + vec2(0.0, t * 0.5)), sfFbm(p * 1.6 + vec2(4.1, -t * 0.4)));
  float film = sfFbm(p * 2.0 + 2.2 * w + vec2(t * 0.2, 0.0)) * 3.0 + (uv.y - 0.5) * 2.2 + 0.2 * sin(length(p) * 14.0 - q11) * (0.2 + q10);
  vec3 ch = pow(0.5 + 0.5 * cos(film * vec3(7.0, 9.5, 12.5) + vec3(0.0, 1.0, 2.0) + t), vec3(2.0))
          * vec3(0.3 + 0.9 * q29 + 0.5 * q10, 0.3 + 0.9 * q27 + 0.5 * q15, 0.3 + 0.9 * q28 + 0.6 * q16);
  ch *= smoothstep(0.2, 0.9, film + 1.0);
  ${tail(C, 'w.x * 1.5', '0.3 + 0.3 * w.y')}
}`;

  // ---- 1.9.0, f08: fabric, paper and craft ----------------------------------------
  // ---- fabric, paper and craft: eight scenes drawn in the composite alone -------------------------------------
  // the onsets counted per band (q11, q14, q17), and three phases that every onset of a band pushes on
  const f08Counts = 'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64; a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;';
  const f08Phases = (base, push) => `a.g1 = (a.g1 + ${base} + ${push} * a.ke) % 6283.1853; a.g2 = (a.g2 + ${base} + ${push} * a.se) % 6283.1853; a.g3 = (a.g3 + ${base} + ${push} * 0.7 * a.he) % 6283.1853; a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;`;
  const f08Pick = 'float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);';
  const f08P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};`;

  // -- Basket Weave: upright strips (low) and level strips (mid) pass over and under each other; each swells with
  //    its band, light runs along them with the kick and the snare, and their threads glint with the highs.
  const f08WeaveComp = (C) => `shader_body {
  ${f08P}
  float sc = 7.0;
  float px = sc * (fwidth(p.x) + 1e-5);
  vec2 g = p * sc + vec2(q12 * 0.4, q12 * 0.25);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float par = mod(id.x + id.y, 2.0);                                        // 0: the upright strip is on top here
  float wv = 0.29 + 0.1 * q29 + 0.07 * q10, wh = 0.29 + 0.1 * q27 + 0.07 * q15;
  float mv = 1.0 - smoothstep(wv - px, wv, abs(f.x)), mh = 1.0 - smoothstep(wh - px, wh, abs(f.y));
  float sv = sqrt(max(1.0 - f.x * f.x / (wv * wv), 0.0)), sw = sqrt(max(1.0 - f.y * f.y / (wh * wh), 0.0));
  float visv = par < 0.5 ? 1.0 : 1.0 - mh, vish = par < 0.5 ? 1.0 - mv : 1.0;
  float dv = par < 0.5 ? 0.82 + 0.18 * cos(f.y * 3.14159) : 0.35 + 0.65 * smoothstep(0.12, 0.5, abs(f.y));   // an under-pass dips into the dark
  float dh = par < 0.5 ? 0.35 + 0.65 * smoothstep(0.12, 0.5, abs(f.x)) : 0.82 + 0.18 * cos(f.x * 3.14159);
  float runv = 0.5 + 0.5 * sin(g.y * 0.8 - q11 + id.x * 1.3), runh = 0.5 + 0.5 * sin(g.x * 0.8 + q14 + id.y * 1.7);
  float fv = mv * visv * sv * dv, fh = mh * vish * sw * dh;
  float thr = fv * pow(0.5 + 0.5 * sin(f.x * 56.0), 3.0) + fh * pow(0.5 + 0.5 * sin(f.y * 56.0), 3.0);
  vec3 ch = vec3(fv * (0.2 + 0.55 * q29 * (0.4 + 0.6 * runv) + 0.9 * q10 * runv),
                 fh * (0.2 + 0.55 * q27 * (0.4 + 0.6 * runh) + 0.9 * q15 * runh),
                 thr * (0.04 + 0.6 * q28 + 0.8 * q16));
  ${tail(C, 'runv', '0.3 + 0.3 * runh')}
}`;

  // -- Paper Folds: a sheet folded into square pyramids, some standing out and some pressed in. Each belongs to one
  //    band and is as steep as that band is loud; an onset folds some of its band further. The light walks around.
  const f08FoldComp = (C) => `
float ofH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  ${f08P}
  float sc = 5.0;
  float px = sc * (fwidth(p.x) + 1e-5);
  float ca = cos(q13), sa = sin(q13);
  vec2 g = vec2(p.x * ca - p.y * sa, p.x * sa + p.y * ca) * sc + vec2(0.0, q12 * 0.3);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float h = ofH(id);
  float band = floor(h * 3.0);
  ${BAND_LVL}
  ${f08Pick}
  float pick = step(0.5, fract(h * 7.0 + cnt * 0.381));
  float hgt = (fract(h * 13.7) < 0.5 ? -1.0 : 1.0) * (0.25 + 1.5 * lvl + 1.6 * env * pick);
  vec2 dirv = abs(f.x) > abs(f.y) ? vec2(sign(f.x), 0.0) : vec2(0.0, sign(f.y));
  vec3 nrm = normalize(vec3(dirv * hgt, 1.0));
  vec3 lgt = normalize(vec3(cos(q12 * 2.0), sin(q12 * 2.0), 0.8));
  float diff = max(dot(nrm, lgt), 0.0);
  float crease = smoothstep(0.0, 2.0 * px, abs(abs(f.x) - abs(f.y)) * 0.7071) * smoothstep(0.0, 2.0 * px, 0.5 - max(abs(f.x), abs(f.y)));
  vec3 ch = crease * (0.06 + diff * diff * (0.3 + 0.8 * lvl + 1.0 * env * pick)) * ${BAND3};
  ch.b += (1.0 - smoothstep(0.0, 0.06, length(f))) * (0.12 + 0.6 * q28 + 0.9 * q16);
  ${tail(C, 'h', '0.3 + 0.3 * diff')}
}`;

  // -- Patchwork: square patches sewn together, each with a pattern of its own (nested squares, diamonds, stripes,
  //    checks) in the colour of its band. An onset gives some patches of its band another pattern; the stitches
  //    along the seams glint with the highs.
  const f08QuiltComp = (C) => `
float qpH(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }
shader_body {
  ${f08P}
  float sc = 4.0;
  float px = sc * (fwidth(p.x) + 1e-5);
  vec2 g = p * sc + vec2(q12 * 0.25, -q12 * 0.18);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float h = qpH(id);
  float band = floor(h * 3.0);
  ${BAND_LVL}
  ${f08Pick}
  float kind = floor(fract(h * 3.3 + cnt * 0.381) * 4.0);
  float m = max(abs(f.x), abs(f.y));
  float v = kind < 0.5 ? m * 9.0 : (kind < 1.5 ? (abs(f.x) + abs(f.y)) * 7.0 : (f.x + f.y) * 6.0);
  float t = fract(v - q13);
  float pw = px * 10.0;
  float pat = smoothstep(0.0, pw, t) * (1.0 - smoothstep(0.5, 0.5 + pw, t));
  if (kind > 2.5) pat = smoothstep(-0.08, 0.08, sin(f.x * 18.85 + q13 * 6.2832) * sin(f.y * 18.85));
  float inside = 1.0 - smoothstep(0.455 - px, 0.455, m);
  float along = (abs(f.x) > abs(f.y) ? f.y : f.x) * 16.0;
  float stitch = (1.0 - smoothstep(0.012, 0.012 + px, abs(m - 0.415))) * step(fract(along), 0.6);
  vec3 ch = inside * (0.07 + pat * (0.22 + 0.8 * lvl + 1.0 * env)) * ${BAND3};
  ch.b += stitch * (0.25 + 0.6 * q28 + 0.9 * q16);
  ${tail(C, 'fract(h * 5.1)', '0.25 + 0.4 * h')}
}`;

  // -- Knit Rows: rows of knitted stitches, growing slowly. The rows take the bands in turn; a swell of light runs
  //    along each row, pushed on by the onsets of its band, and the yarn thickens with the band.
  const f08KnitComp = (C) => `
float knSeg(vec2 q, vec2 a, vec2 b) { vec2 pa = q - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }
shader_body {
  ${f08P}
  float px = 15.0 * (fwidth(p.x) + 1e-5);
  vec2 g = p * vec2(15.0, 9.0) + vec2(0.0, q12);
  float row = floor(g.y), cix = floor(g.x);
  float band = mod(row, 3.0);
  ${BAND_LVL}
  ${f08Pick}
  vec2 f = fract(g) - 0.5;
  float swell = pow(0.5 + 0.5 * sin(cix * 0.55 * (mod(row, 2.0) < 0.5 ? 1.0 : -1.0) - cnt + row * 0.9), 4.0);
  float w = 0.12 + 0.04 * lvl + 0.05 * env * swell;
  vec2 qm = vec2(abs(f.x), f.y * 1.667);
  float d = knSeg(qm, vec2(0.29, -0.62), vec2(0.07, 0.66));
  float yarn = 1.0 - smoothstep(w - px, w, d);
  float body = sqrt(max(1.0 - d * d / (w * w), 0.0));
  float ply = pow(0.5 + 0.5 * sin((qm.y + qm.x * 2.0) * 34.0), 3.0);
  vec3 ch = yarn * body * (0.2 + 0.5 * lvl + (0.35 * lvl + 1.1 * env) * swell) * ${BAND3};
  ch.b += yarn * body * ply * (0.08 + 0.4 * q28 + 0.6 * q16);
  ${tail(C, 'swell', '0.3 + 0.3 * f.y')}
}`;

  // -- Ribbon Twirl: nine ribbons hang side by side and twist; every onset of a ribbon's band spins it on. The
  //    front is bright and striped, the back dark.
  const f08RibbonComp = (C) => `shader_body {
  ${f08P}
  float ax = aspect.x / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 9; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    ${f08Pick}
    float x0 = (k - 4.0) / 4.5 * 0.5 * ax + 0.02 * sin(q12 * 1.3 + k * 2.0 + p.y * 3.0);
    float wide = 0.035 + 0.02 * lvl + 0.015 * env;
    float phi = p.y * (5.0 + 0.6 * k) + cnt * (0.8 + 0.07 * k) + k * 1.9;
    float cw = cos(phi);
    float w = wide * abs(cw) + 0.0025;
    float u = (p.x - x0) / w;
    float m = 1.0 - smoothstep(1.0 - px / w, 1.0, abs(u));
    float front = step(0.0, cw);
    float shade = mix(0.28, 0.75 + 0.25 * u * sign(sin(phi)), front);
    float stripe = front * pow(0.5 + 0.5 * sin((p.y + u * wide) * 90.0), 2.0);
    vec3 c = (shade * (0.3 + 0.7 * lvl + 0.8 * env) + 0.4 * smoothstep(0.75, 1.0, abs(u)) * (0.3 + lvl)) * ${BAND3};
    c.b += stripe * 0.12 * (0.3 + 0.7 * q28 + 0.7 * q16);
    ch = mix(ch, c, m);
  }
  ${tail(C, '0.5 + p.y', '0.4 - p.y * 0.4')}
}`;

  // -- Cross Stitch: a cloth full of small crosses. Diamonds of lit crosses run outward from the middle with the
  //    kick, squares run inward with the snare on every other cross, and single crosses light with the hats.
  const f08StitchComp = (C) => `shader_body {
  ${f08P}
  float sc = 17.0;
  float px = sc * (fwidth(p.x) + 1e-5);
  vec2 g = p * sc;
  vec2 id = floor(g), f = fract(g) - 0.5;
  vec2 c = (id + 0.5) / sc;
  float hsh = fract(sin(dot(id, vec2(127.1, 311.7))) * 43758.5453);
  float d1 = abs(f.x - f.y) * 0.7071, d2 = abs(f.x + f.y) * 0.7071;
  float box = 1.0 - smoothstep(0.4 - px, 0.4, max(abs(f.x), abs(f.y)));
  float s1 = (1.0 - smoothstep(0.1 - px, 0.1, d1)) * box, s2 = (1.0 - smoothstep(0.1 - px, 0.1, d2)) * box;
  float xs = max(s1 * 0.6 * (1.0 - s2), s2 * (1.0 - 3.0 * d2));               // the second thread lies on the first
  float w1 = pow(0.5 + 0.5 * sin((abs(c.x) + abs(c.y)) * 13.0 - q11), 3.0);
  float w2 = pow(0.5 + 0.5 * sin(max(abs(c.x), abs(c.y)) * 15.0 + q14), 3.0) * step(0.5, fract((id.x + id.y) * 0.5));
  float w3 = step(0.86, fract(hsh * 7.0 + q17 * 0.381));
  vec3 ch = xs * vec3(0.05 + w1 * (0.25 + 0.7 * q29 + 0.9 * q10), 0.04 + w2 * (0.25 + 0.7 * q27 + 0.9 * q15), 0.04 + w3 * (0.1 + 0.6 * q28 + 1.2 * q16));
  ch.b += (1.0 - smoothstep(0.05, 0.05 + px, length(abs(f) - 0.5))) * 0.05;   // the holes of the cloth
  float rr = length(p);
  ${tail(C, 'rr * 1.5', '0.45 - rr * 0.4')}
}`;

  // -- Scallop Drift (until 1.15.2 "Paper Cut"; owner, 2027-01-01: a new name, keep the shapes, but let them leave
  //    the one around them, and it must not look like paper). Eight wavy shapes of coloured light, no longer holes in
  //    stacked sheets: each is clear inside, filled with a glow that gathers at its edge, and where two overlap
  //    their colours add up. Each roams on a path of its own (q12), the small ones furthest, and the onsets of its
  //    band throw it aside (q11, q14, q17: sprung) and swell it.
  const f08CutComp = (C) => `
shader_body {
  ${f08P}
  float px = fwidth(p.x) + 1e-5;
  vec2 room = max(aspect.xy / ${SHORT}, vec2(1.0)) * 0.5;                    // half the screen
  vec3 ch = vec3(0.0);
  float hot = 0.0;
  for (int i = 0; i < 8; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float kick = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
    float R = (0.52 - 0.052 * k) * (1.0 + 0.1 * lvl + 0.1 * env);
    float turn = mod(k, 2.0) < 0.5 ? 1.0 : -1.0;
    vec2 roam = (room - 0.1) * (0.3 + 0.085 * k);
    vec2 c = roam * vec2(sin(q12 * (0.31 + 0.043 * k) * turn + k * 2.4), cos(q12 * (0.27 + 0.05 * k) + k * 1.7));
    float dir = k * 2.39996 + q12 * 0.4 * turn;
    c += kick * (0.12 + 0.02 * k) * vec2(cos(dir), sin(dir));
    vec2 d = p - c;
    float th = atan(d.y, d.x), r = length(d);
    float wave = sin(th * (3.0 + k) + q12 * 1.5 * turn + k * 1.7);
    float e = R * (1.0 + (0.05 + 0.08 * lvl + 0.07 * env) * wave) - r;       // > 0 inside
    float in1 = smoothstep(-px, px, e);
    float rim = exp(-max(e, 0.0) / (0.035 + 0.03 * lvl)) * in1;
    float line = 1.0 - smoothstep(0.0015, 0.0015 + 2.0 * px, abs(e));
    float halo = exp(-max(-e, 0.0) / 0.022) * (1.0 - in1);
    // a second edge inside, like the far side of a bowl
    float in2 = exp(-dot((e - 0.3 * R) / 0.012, (e - 0.3 * R) / 0.012)) * 0.3;
    float sheen = pow(0.5 + 0.5 * cos(th - dir - 2.0), 6.0);
    float lit = 0.3 + 0.7 * lvl + 0.9 * env;
    ch += ${BAND3} * lit * (in1 * 0.07 + 0.42 * rim + 0.9 * line + 0.26 * halo + in2 + 0.4 * sheen * rim);
    hot += line * sheen * (0.3 + env);
  }
  ch += vec3(0.8) * hot;
  float rr = length(p);
  ${tail(C, '0.5 + p.x', '0.5 - rr * 0.4')}
}`;

  // -- Paper Fan: three pleated fans stand on one pivot below the picture, the low band's outermost. Each opens as
  //    far as its band is loud and jerks wider on its onsets; the pleats fold together when it closes.
  const f08FanComp = (C) => `shader_body {
  ${f08P}
  float ay = aspect.y / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  vec2 d = p - vec2(0.0, 0.5 * ay + 0.04);
  float r = max(length(d), 0.05);
  float a0 = atan(d.x, -d.y);                                                // 0 = straight up
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 3; i++) {
    float band = float(i);
    ${BAND_LVL}
    ${f08Pick}
    float a = a0 + 0.07 * sin(q12 + band * 2.1);                             // the fans sway a little
    float ri = 0.86 - 0.3 * band;
    float n = 22.0 - 6.0 * band;
    float open = 0.42 + 0.85 * min(1.0, lvl) + 0.3 * env;
    float zig = fract((a / open * 0.5 + 0.5) * n);
    float fold = abs(zig - 0.5) * 2.0;
    float pa = n / (2.0 * open) / r * px;
    float face = mix(0.4, 1.0, smoothstep(0.0, pa, zig) * (1.0 - smoothstep(0.5, 0.5 + pa, zig)));
    float ro = ri + 0.27 - 0.025 * fold;
    float m = (1.0 - smoothstep(open - px / r, open, abs(a))) * smoothstep(ri, ri + px, r) * (1.0 - smoothstep(ro - px, ro, r));
    float sweep = 0.6 + 0.4 * sin(a * 3.0 - cnt);
    ch += m * face * (0.22 + 0.7 * lvl * sweep + 0.9 * env) * (0.75 + 0.25 * (r - ri) / 0.27) * ${BAND3};
    ch.b += m * (1.0 - smoothstep(0.0, 0.008, abs(r - ri - 0.03))) * 0.6 * (0.2 + q28 + q16);
  }
  ch += vec3(1.0, 0.6, 0.3) * 0.004 * (0.5 + q29 + q10) / (dot(d, d) + 0.004);
  ${tail(C, '1.3 - r', '0.2 + 0.4 * r')}
}`;

  // ---- 1.9.0, f09: retro screens and signals ----------------------------------------
  // ---- retro screens and signals (all drawn in the composite alone) ---------------------------------------------
  const f09P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;`;

  // -- Dot Matrix: a board of round lamps. Every column belongs to one band and lights from the middle line outward,
  //    as far as its band is loud; a slanted sweep of light crosses the board on the snare (q14).
  const f09dotComp = (C) => `shader_body {
  ${f09P}
  float n = 26.0;
  vec2 g = p * n;
  vec2 c = floor(g), f = fract(g) - 0.5;
  float row = abs(c.y + 0.5);
  float band = mod(c.x + 300.0, 3.0);
  ${BAND_LVL}
  float h = fract(sin(c.x * 127.1) * 43758.5453);
  float wv = 0.5 + 0.5 * sin(c.x * 0.35 - q12 * 3.0);
  float hgt = 0.6 + 13.0 * lvl * (0.4 + 0.6 * h) * (0.45 + 0.55 * wv) + 6.0 * env * h;
  float lit = 1.0 - smoothstep(hgt - 0.5, hgt + 0.5, row);
  float tip = lit * smoothstep(hgt - 2.0, hgt - 0.5, row);
  float lamp = 1.0 - smoothstep(0.33, 0.33 + n * px, length(f));
  float halo = exp(-dot(f, f) * 9.0) * 0.35;
  float sw = pow(0.5 + 0.5 * sin((c.x + c.y) * 0.22 - q14), 10.0) * (0.15 + 0.85 * q15);
  vec3 ch = (lamp + halo * lit) * lit * (0.4 + 0.8 * lvl + 0.8 * env + 0.6 * tip) * ${BAND3}
          + lamp * (vec3(0.014, 0.014, 0.03) + vec3(0.0, 0.55, 0.3) * sw);
  ${tail(C, 'row * 0.08', '0.35')}
}`;

  // -- Radar Sweep: rings and spokes, and a beam that turns (q11) and leaves a glow behind it. Echoes sit in the
  //    cells of the grid: low ones and high ones; every kick (q14) and every hat (q17) picks other cells.
  const f09radarComp = (C) => `shader_body {
  ${f09P}
  float r = length(p), th = atan(p.y, p.x);
  float da = mod(q11 - th, ${TAU});
  float trail = exp(-da * 1.2);
  float rings = 1.0 - smoothstep(0.002, 0.002 + px, abs(fract(r * 5.0 + 0.5) - 0.5) / 5.0);
  float a = th * 12.0 / ${TAU};
  float arc = ${TAU} * max(r, 0.02) / 12.0;                                   // length of one sector here
  float spokes = 1.0 - smoothstep(0.002, 0.002 + px, abs(fract(a + 0.5) - 0.5) * arc);
  float grid = max(rings, spokes);
  float beam = (1.0 - smoothstep(0.0, 0.03, da)) + 0.5 * exp(-da * 6.0);
  vec3 ch = vec3(0.0);
  ch.g = grid * (0.1 + 0.55 * trail * (0.5 + q27)) + beam * (0.35 + 0.5 * q27 + 0.6 * q15) * smoothstep(0.0, 0.04, r) + trail * 0.12 * (0.4 + q27);
  // the echoes
  vec2 id = vec2(floor(r * 5.0), floor(a));
  float h = fract(sin(dot(id, vec2(127.1, 311.7))) * 43758.5453);
  float band = h < 0.5 ? 0.0 : 2.0;
  ${BAND_LVL}
  float cnt = band < 0.5 ? q14 : q17;
  float there = step(0.62, fract(h * 7.0 + cnt * 0.381));
  float rc = (id.x + 0.3 + 0.4 * fract(h * 13.0)) / 5.0, tc = (id.y + 0.3 + 0.4 * fract(h * 5.0)) * ${TAU} / 12.0;
  float d = length(p - rc * vec2(cos(tc), sin(tc)));
  float size = 0.01 + 0.012 * min(lvl, 1.0) + 0.01 * env;
  float echo = there * (smoothstep(size, size * 0.5, d) + 0.35 * exp(-d * d / (size * size * 3.0))) * (0.25 + 0.75 * sqrt(trail)) * (0.5 + 0.9 * lvl + 0.9 * env);
  ch += echo * ${BAND3};
  ${tail(C, 'r * 1.2', '0.5 - r * 0.5')}
}`;

  // -- Phosphor Trace: three signal traces (one per band) over a graticule, each as tall as its band is loud; a
  //    burst of fine ripple runs through a trace on its onset. Scan lines lie over the picture.
  const f09scopeComp = (C) => `
float ptY(float x, float k, float amp, float hit) {
  float f1 = 5.0 + 6.0 * k * k;
  return amp * (0.6 * sin(x * f1 + q12 * (2.0 + k)) + 0.4 * sin(x * f1 * 2.3 - q12 * (3.1 + k) + k * 2.0)) + hit * 0.035 * sin(x * (70.0 + 30.0 * k) + q12 * 40.0);
}
float ptLine(vec2 p, float k, float off, float amp, float hit, float px) {
  float y = ptY(p.x, k, amp, hit);
  float s = (ptY(p.x + 0.002, k, amp, hit) - y) / 0.002;
  float d = abs(p.y - off - y) / sqrt(1.0 + s * s);
  return (1.0 - smoothstep(0.0035, 0.0035 + px, d)) + 0.45 * exp(-d * 55.0);
}
shader_body {
  ${f09P}
  vec3 ch = vec3(ptLine(p, 0.0, -0.24, 0.03 + 0.09 * min(q29, 1.2) + 0.05 * q10, q10, px) * (0.4 + 0.8 * q29 + 0.7 * q10),
                 ptLine(p, 1.0, 0.0, 0.025 + 0.085 * min(q27, 1.2) + 0.045 * q15, q15, px) * (0.4 + 0.8 * q27 + 0.7 * q15),
                 ptLine(p, 2.0, 0.24, 0.02 + 0.075 * min(q28, 1.2) + 0.04 * q16, q16, px) * (0.4 + 0.9 * q28 + 0.7 * q16));
  vec2 gq = abs(fract(p * 10.0 + 0.5) - 0.5) / 10.0;
  float grat = 1.0 - smoothstep(0.001, 0.001 + px, min(gq.x, gq.y));
  vec2 tq = abs(fract(p * 50.0 + 0.5) - 0.5) / 50.0;
  float ticks = (1.0 - smoothstep(0.001, 0.001 + px, tq.x)) * step(abs(p.y), 0.008) + (1.0 - smoothstep(0.001, 0.001 + px, tq.y)) * step(abs(p.x), 0.008);
  float rr = length(p);
  ${tail(C, '0.5 + p.y', '0.4 - rr * 0.4', 'col += ' + C('cyan') + ' * (0.07 * grat + 0.14 * ticks); col *= (0.8 + 0.2 * mod(floor(gl_FragCoord.y * 0.5), 2.0)) * (1.0 - 0.35 * rr * rr);')}
}`;

  // -- Glyph Ticker: rows of made-up signs (3 x 5 lamps each, mirrored left to right) run sideways, every other row
  //    the other way (q13). A row belongs to one band; on its onset some of its signs flare and are drawn anew.
  const f09glyphComp = (C) => `
float gtH(vec3 c) { return fract(sin(dot(c, vec3(127.1, 311.7, 74.7))) * 43758.5453); }
shader_body {
  ${f09P}
  float rows = 9.0;
  float ry = p.y * rows + 0.5;
  float rw = floor(ry), fy = fract(ry);
  float band = mod(rw + 300.0, 3.0);
  ${BAND_LVL}
  float cnt = band < 0.5 ? q11 : (band < 1.5 ? q14 : q17);
  float dirv = mod(rw + 300.0, 2.0) < 0.5 ? 1.0 : -1.0;
  float gx = p.x * rows * 1.5 + dirv * q13 * (0.6 + 0.4 * fract(sin(rw * 91.7) * 43758.5453)) + rw * 3.7;
  float gc = floor(gx), fx = fract(gx);
  float hs = gtH(vec3(gc, rw, 0.0));
  float chosen = step(0.6, fract(hs * 7.0 + cnt * 0.381));
  float seed = floor(hs * 50.0) + chosen * cnt;                               // a chosen sign changes with the count
  vec2 s = vec2(fx * 4.0, fy * 6.5 - 0.75);
  vec2 si = floor(s), sf = fract(s);
  float inside = step(0.0, si.x) * step(si.x, 2.0) * step(0.0, si.y) * step(si.y, 4.0);
  float bit = step(0.48, gtH(vec3(gc + seed * 17.0, rw * 7.0 + si.y, min(si.x, 2.0 - si.x))));
  float aa = px * rows * 6.5;
  float lampv = smoothstep(0.07, 0.07 + aa, min(min(sf.x, 1.0 - sf.x), min(sf.y, 1.0 - sf.y)));
  float sweep = pow(0.5 + 0.5 * sin(gc * 0.5 - q12 * 6.0 + rw), 6.0);
  float present = step(0.22, fract(hs * 3.1));                                // gaps between the words
  vec3 ch = inside * lampv * present * (bit * (0.2 + 0.75 * lvl * (0.4 + 0.6 * sweep) + 1.3 * env * chosen) + 0.03) * ${BAND3};
  ${tail(C, 'fy', '0.3 + 0.2 * fy')}
}`;

  // -- Segment Bars: a row of level meters built from lamps, low notes at the left, high ones at the right, with a
  //    brighter lamp on top of each and their picture mirrored on the floor.
  const f09barsComp = (C) => `shader_body {
  ${f09P}
  float n = 30.0;
  float u = uv.x * n;
  float bi = floor(u), fu = fract(u);
  float band = floor(bi * 3.0 / n);
  ${BAND_LVL}
  float h = fract(sin(bi * 127.1) * 43758.5453);
  float inb = fract(bi * 3.0 / n);                                           // where in its band's third
  float shape = (0.45 + 0.55 * sin(inb * 3.14159)) * (0.6 + 0.4 * h) * (0.75 + 0.25 * sin(bi * 0.7 - q12 * 5.0));
  float hgt = min(1.15, 0.04 + 1.25 * lvl * shape + 0.3 * env * (0.4 + 0.6 * h));
  float v = (0.64 - uv.y) / 0.52;
  float mirror = step(v, 0.0);
  float vv = mirror > 0.5 ? -v * 1.7 : v;
  float segs = 22.0;
  float sv = vv * segs, si = floor(sv), sf = fract(sv);
  float au = n * fwidth(uv.x) + 1e-5, av = segs * 1.9 * fwidth(uv.y) + 1e-5;
  float lampv = smoothstep(0.12, 0.12 + au, fu) * smoothstep(0.12, 0.12 + au, 1.0 - fu) * smoothstep(0.16, 0.16 + av, sf) * smoothstep(0.16, 0.16 + av, 1.0 - sf);
  float top = floor(hgt * segs);
  float lit = step(si, top - 0.5);
  float cap = step(abs(si - top), 0.5);
  float fade = mirror > 0.5 ? 0.3 * exp(-vv * 2.5) : 1.0;
  vec3 ch = lampv * fade * (lit * (0.35 + 0.5 * vv + 0.6 * lvl + 0.6 * env) * ${BAND3} + cap * vec3(0.5, 0.5, 0.6) * (0.5 + lvl + env) + 0.035 * step(si, segs + 3.0));
  ${tail(C, 'vv', '0.3 + 0.3 * uv.y')}
}`;

  // -- Dither Plasma: three slow fields (one per band) shown on coarse square pixels that are only on or off; the
  //    shades come from an ordered 4 x 4 dither pattern. The kick pushes the fields on, the snare sends a ripple.
  const f09ditherComp = (C) => `
float dpB2(vec2 c) { c = mod(c, 2.0); return 2.0 * c.x + 3.0 * c.y - 4.0 * c.x * c.y; }
float dpField(vec2 c, float k) {
  float t = q12 * (1.0 + 0.3 * k);
  return 0.5 + 0.5 * sin(c.x * (5.0 + 2.0 * k) + t + 1.6 * sin(c.y * (4.0 + 1.5 * k) - t * 0.7 + k * 2.1) + 1.2 * sin(length(c - vec2(0.3 * sin(t * 0.3 + k), 0.0)) * (9.0 + 3.0 * k) - t * 1.3));
}
shader_body {
  ${f09P}
  float n = 36.0;
  vec2 b = floor(p * n), f = fract(p * n);
  vec2 c = (b + 0.5) / n;
  float thr = (4.0 * dpB2(b) + dpB2(floor(b / 2.0)) + 0.5) / 16.0;
  float rip = 0.25 * q15 * sin(length(c) * 22.0 - q12 * 20.0);
  vec3 v = vec3(dpField(c, 0.0) * min(0.95, 0.22 + 0.6 * q29 + 0.3 * q10), dpField(c, 1.0) * min(0.95, 0.2 + 0.6 * q27 + 0.3 * q15) + rip, dpField(c, 2.0) * min(0.95, 0.18 + 0.6 * q28 + 0.35 * q16));
  vec3 lit = step(vec3(thr), v);
  float aa = n * px;
  float cell = smoothstep(0.06, 0.06 + aa, min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y)));
  vec3 ch = cell * (lit * vec3(0.5 + 0.5 * q29 + 0.5 * q10, 0.5 + 0.5 * q27 + 0.5 * q15, 0.5 + 0.5 * q28 + 0.5 * q16) + 0.025);
  ${tail(C, 'v.x', '0.3')}
}`;

  // -- Vector Solids: three wire bodies drawn as on a line-drawing screen: a cube for the lows, an eight-sided body
  //    around it for the mids, a small cube inside for the highs. They turn (q12, q13) and swell on their onsets.
  const f09vecComp = (C) => `
float vsSeg(vec2 p, vec2 a, vec2 b) {
  vec2 pa = p - a, ba = b - a;
  return length(pa - ba * clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0));
}
vec2 vsProj(vec3 v, float ya, float pa) {
  float c1 = cos(ya), s1 = sin(ya), c2 = cos(pa), s2 = sin(pa);
  v = vec3(v.x * c1 + v.z * s1, v.y, v.z * c1 - v.x * s1);
  v = vec3(v.x, v.y * c2 - v.z * s2, v.y * s2 + v.z * c2);
  return v.xy * (2.4 / (2.4 + v.z));
}
vec3 vsUnit(float k) { return vec3(step(k, 0.5), step(0.5, k) * step(k, 1.5), step(1.5, k)); }
float vsGlow(float d, float px) { return (1.0 - smoothstep(0.003, 0.003 + px, d)) + 0.4 * exp(-d * 60.0) + 0.00018 / (d * d + 0.0015); }
shader_body {
  ${f09P}
  float dc = 9.0, dn = 9.0, ds = 9.0;
  float s0 = 0.2 * (1.0 + 0.3 * q10 + 0.2 * q29), sm = 0.42 * (1.0 + 0.22 * q15 + 0.15 * q27), sh = 0.09 * (1.0 + 0.5 * q16 + 0.4 * q28);
  for (int i = 0; i < 12; i++) {
    float fi = float(i);
    float axis = floor(fi / 4.0), j = mod(fi, 4.0);
    float e1 = mod(j, 2.0) * 2.0 - 1.0, e2 = floor(j / 2.0) * 2.0 - 1.0;
    vec3 u0 = vsUnit(axis), u1 = vsUnit(mod(axis + 1.0, 3.0)), u2 = vsUnit(mod(axis + 2.0, 3.0));
    vec3 ca = -u0 + e1 * u1 + e2 * u2, cb = u0 + e1 * u1 + e2 * u2;         // an edge of the cube
    dc = min(dc, vsSeg(p, vsProj(ca * s0, q12, q13), vsProj(cb * s0, q12, q13)));
    ds = min(ds, vsSeg(p, vsProj(ca * sh, -q12 * 1.7, q13 * 1.3 + 1.0), vsProj(cb * sh, -q12 * 1.7, q13 * 1.3 + 1.0)));
    dn = min(dn, vsSeg(p, vsProj(e1 * u0 * sm, q12 * 0.6 + 0.5, -q13 * 0.8), vsProj(e2 * u1 * sm, q12 * 0.6 + 0.5, -q13 * 0.8)));
  }
  vec3 ch = vec3(vsGlow(dc, px) * min(1.3, 0.4 + 0.5 * q29 + 0.6 * q10), vsGlow(dn, px) * min(1.3, 0.35 + 0.5 * q27 + 0.6 * q15), vsGlow(ds, px) * min(1.3, 0.4 + 0.6 * q28 + 0.6 * q16));
  float rr = length(p);
  ${tail(C, 'rr * 1.5', '0.45 - rr * 0.4')}
}`;

  // -- Plotter Rose: three pens (one per band) each draw a flower curve around the centre, again and again. The
  //    line is brightest right behind the pen (q11, q14, q17 are the pens' angles) and fades as it dries; the
  //    petals are as deep as the band is loud. Fine squared paper lies under it.
  const f09plotComp = (C) => `
// x: how much of the line shows here, y: the pen's head
vec2 prPen(vec2 p, float r, float th, float n, float size, float depth, float turn, float pen, float px) {
  float rk = size * (1.0 - depth + depth * cos(n * th + turn));
  float sl = size * depth * n * sin(n * th + turn) / max(r, 0.02);
  float d = abs(r - rk) / sqrt(1.0 + sl * sl);
  float da = mod(pen - th, ${TAU});
  float ink = (1.0 - smoothstep(0.003, 0.003 + px, d)) * (0.22 + 0.78 * exp(-da * 0.9)) + 0.25 * exp(-d * 70.0) * exp(-da * 2.5);
  float rp = size * (1.0 - depth + depth * cos(n * pen + turn));
  vec2 hd = p - rp * vec2(cos(pen), sin(pen));
  return vec2(ink, 0.00025 / (dot(hd, hd) + 0.00025));
}
shader_body {
  ${f09P}
  float r = length(p), th = atan(p.y, p.x);
  vec2 l0 = prPen(p, r, th, 3.0, 0.47 + 0.04 * q10, 0.12 + 0.3 * q29 + 0.12 * q10, q12, q11, px);
  vec2 l1 = prPen(p, r, th, 5.0, 0.4 + 0.03 * q15, 0.1 + 0.3 * q27 + 0.12 * q15, -q12 * 1.3 + 1.0, q14, px);
  vec2 l2 = prPen(p, r, th, 8.0, 0.3 + 0.02 * q16, 0.08 + 0.3 * q28 + 0.12 * q16, q12 * 1.7 + 2.0, q17, px);
  vec3 ch = vec3((l0.x + l0.y) * (0.45 + 0.8 * q29 + 0.8 * q10), (l1.x + l1.y) * (0.45 + 0.8 * q27 + 0.8 * q15), (l2.x + l2.y) * (0.45 + 0.9 * q28 + 0.8 * q16));
  vec2 gq = abs(fract(p * 20.0 + 0.5) - 0.5) / 20.0;
  float paper = 1.0 - smoothstep(0.0008, 0.0008 + px, min(gq.x, gq.y));
  vec2 gb = abs(fract(p * 4.0 + 0.5) - 0.5) / 4.0;
  paper += 1.0 - smoothstep(0.0012, 0.0012 + px, min(gb.x, gb.y));
  ${tail(C, 'r * 2.0', '0.4 - r * 0.3', 'col += ' + C('blue') + ' * 0.09 * paper;')}
}`;

  // ---- 1.9.0, f10: fields and particles ----------------------------------------
  // ---- fields and particles ---------------------------------------------------------------------------------------
  // Eight scenes drawn in the composite alone. Three poles, sources or wells (one per band) recur: `f10Three` places
  // them (c0, c1, c2, from the time q12) and `f10Wgt` says how much of a spot belongs to each.
  const f10Head = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float ax = aspect.x / ${SHORT}, ay = aspect.y / ${SHORT};
  float px = fwidth(p.x) + 1e-5;`;
  const f10Three = `vec2 c0 = vec2(-0.42 * ax * cos(q12 * 0.31), 0.27 * ay * sin(q12 * 0.5));
  vec2 c1 = vec2(0.42 * ax * cos(q12 * 0.27 + 1.0), 0.28 * ay * sin(q12 * 0.43 + 2.0));
  vec2 c2 = vec2(0.22 * ax * sin(q12 * 0.39 + 4.0), -0.3 * ay * cos(q12 * 0.33));
  vec2 d0 = p - c0, d1 = p - c1, d2 = p - c2;
  float r0 = dot(d0, d0) + 1e-5, r1 = dot(d1, d1) + 1e-5, r2 = dot(d2, d2) + 1e-5;`;
  const f10Wgt = `vec3 wgt = vec3(1.0 / (r0 + 0.03), 1.0 / (r1 + 0.03), 1.0 / (r2 + 0.03));
  wgt /= wgt.x + wgt.y + wgt.z;
  vec3 lv = vec3(0.35 + 0.9 * q29 + 0.7 * q10, 0.35 + 0.9 * q27 + 0.7 * q15, 0.35 + 1.0 * q28 + 0.7 * q16);`;
  const f10Cores = `ch += vec3(0.0012 * (1.0 + 2.0 * q10) / (r0 + 0.0012), 0.0012 * (1.0 + 2.0 * q15) / (r1 + 0.0012), 0.0012 * (1.0 + 2.0 * q16) / (r2 + 0.0012));`;

  // -- Pole Lines: the field lines between two sources and one sink. They are the level lines of the summed angles
  //    around the poles; dashes run along them from the sources to the sink (q13), pushed on by the kick.
  const f10PoleComp = (C) => `shader_body {
  ${f10Head}
  ${f10Three}
  float psi = atan(d0.y, d0.x) + atan(d1.y, d1.x) - atan(d2.y, d2.x);
  vec2 gp = vec2(-d0.y, d0.x) / r0 + vec2(-d1.y, d1.x) / r1 - vec2(-d2.y, d2.x) / r2;
  float gn = length(gp) * 16.0 / ${TAU} + 1e-4;                            // lines per length
  float way = abs(fract(psi * 16.0 / ${TAU} + 0.5) - 0.5) / gn;            // the way to the nearest line
  float w = 0.0025 + 0.002 * q8 + 0.002 * q10;
  float line = (1.0 - smoothstep(w, w + px, way)) * clamp(1.4 - gn * px * 2.5, 0.0, 1.0) + 0.25 * exp(-way * way / 0.0002);
  float phi = 0.5 * (log(r0) + log(r1) - log(r2));
  float dash = 0.3 + 0.7 * pow(0.5 + 0.5 * sin(phi * 7.0 - q13), 2.0);
  ${f10Wgt}
  vec3 ch = line * dash * (wgt * lv * 1.6 + vec3(0.03, 0.03, 0.06));
  ${f10Cores}
  float rr = length(p);
  ${tail(C, 'rr * 1.3', '0.5 - rr * 0.5')}
}`;

  // -- Well Grid: a square grid pulled toward three wells; each well pulls as hard as its band is loud, with a tug
  //    on its onsets. The lines take the colour of the well they are near.
  const f10WellComp = (C) => `shader_body {
  ${f10Head}
  ${f10Three}
  vec2 wq = p - min(0.05, 0.012 + 0.02 * q29 + 0.022 * q10) * d0 / (r0 + 0.06) - min(0.05, 0.012 + 0.02 * q27 + 0.022 * q15) * d1 / (r1 + 0.06) - min(0.05, 0.012 + 0.02 * q28 + 0.022 * q16) * d2 / (r2 + 0.06);   // never so hard that the grid folds over
  vec2 g = wq * 15.0 + vec2(q12 * 0.4, 0.0);
  vec2 fg = fwidth(g);
  vec2 l = abs(fract(g + 0.5) - 0.5);
  float line = max((1.0 - smoothstep(0.035, 0.035 + fg.x, l.x)) * clamp(1.4 - fg.x * 2.5, 0.0, 1.0),
                   (1.0 - smoothstep(0.035, 0.035 + fg.y, l.y)) * clamp(1.4 - fg.y * 2.5, 0.0, 1.0));
  float knot = (1.0 - smoothstep(0.07, 0.11, length(l))) * clamp(1.4 - (fg.x + fg.y) * 1.3, 0.0, 1.0);
  ${f10Wgt}
  vec3 near = vec3(exp(-r0 * 9.0), exp(-r1 * 9.0), exp(-r2 * 9.0));
  vec3 ch = line * (vec3(0.05, 0.05, 0.1) + near * lv * 1.3 + wgt * lv * 0.22) + knot * vec3(0.0, 0.0, 0.25 + 0.5 * q28 + 0.9 * q16);
  ${f10Cores}
  float rr = length(p);
  ${tail(C, 'rr * 1.3', '0.5 - rr * 0.5')}
}`;

  // -- Murmuration: 36 small bodies in three flocks (one per band), each drawn with the stretch it has just flown.
  //    A flock spreads with its band and bursts apart on its onset.
  const f10SwarmComp = (C) => `
vec2 mmPos(float i, float t, float sprd, float ax) {
  float h = fract(i * 0.618 + 0.13), h2 = fract(i * 0.377 + 0.7);
  float band = mod(i, 3.0);
  vec2 c = vec2(0.5 * ax * sin(t * 0.23 + band * 2.1), 0.26 * sin(t * 0.31 + band * 1.3));
  return c + sprd * (0.08 + 0.26 * h) * vec2(cos(t * (0.9 + 1.3 * h2) + h * 40.0), 0.8 * sin(t * (1.1 + 1.1 * h) + h2 * 40.0));
}
shader_body {
  ${f10Head}
  vec3 ch = vec3(0.0);
  for (int n = 0; n < 36; n++) {
    float i = float(n);
    float band = mod(i, 3.0);
    ${BAND_LVL}
    float sprd = 0.7 + 0.8 * lvl + 1.0 * env;
    vec2 a = mmPos(i, q12, sprd, ax), b = mmPos(i, q12 - 0.1 - 0.08 * lvl, sprd, ax);
    vec2 pa = p - a, ba = b - a;
    float h = clamp(dot(pa, ba) / (dot(ba, ba) + 1e-6), 0.0, 1.0);
    float d = length(pa - ba * h);
    float size = (0.008 + 0.006 * env + 0.004 * lvl) * (1.0 - 0.75 * h);
    ch += (smoothstep(size + px, size * 0.4, d) * (1.0 - 0.6 * h) + 0.35 * exp(-dot(pa, pa) / 0.0012)) * (0.45 + 0.8 * lvl + 0.9 * env) * ${BAND3};
  }
  ${STARS('1.0', 'star')}
  ${tail(C, 'p.x + 0.5', '0.4 - p.y * 0.5', 'col += ' + C('white') + ' * star * 0.6 * (1.0 - clamp(dot(col, vec3(1.5)), 0.0, 1.0));')}
}`;

  // -- Sand Plate: sand on a sounding plate gathers along the lines that stand still. Three figures lie on top of
  //    each other, one per band; an onset counts its band's figure on to the next (q11, q14, q17), the sand slides
  //    over while the onset fades, and the grains jump while anything hits (q13).
  const f10SandComp = (C) => `
float spF(vec2 x, float c, float k) {
  float n = 1.0 + k + mod(c, 4.0), m = 2.0 + k + mod(c * 3.0 + 1.0, 5.0);
  m += step(abs(n - m), 0.5);
  return sin(n * x.x) * sin(m * x.y) + sin(m * x.x) * sin(n * x.y);
}
float spSand(vec2 x, float c, float k, float env, float lvl, float g) {
  float f = mix(spF(x, c, k), spF(x, c - 1.0, k), smoothstep(0.0, 1.0, env));
  float dens = exp(-abs(f) * (10.0 - 3.0 * min(1.0, lvl)));
  return step(1.0 - dens * (0.45 + 0.25 * min(1.0, lvl)), g) * (0.5 + 0.5 * dens) + 0.25 * exp(-f * f * 50.0);
}
shader_body {
  ${f10Head}
  vec2 x = (p / vec2(ax, ay) + 0.5) * 3.14159;
  vec2 cell = floor(p * 430.0);
  float jump = floor(q13);
  vec3 gr = fract(sin(vec3(dot(cell, vec2(12.9898, 78.233)) + jump * 3.1, dot(cell, vec2(39.346, 11.135)) + jump * 5.7, dot(cell, vec2(73.156, 52.235)) + jump * 7.3)) * 43758.5453);
  vec3 ch = vec3(spSand(x, q11, 0.0, q10, q29, gr.x) * (0.35 + 0.9 * q29 + 0.6 * q10),
                 spSand(x, q14, 2.0, q15, q27, gr.y) * (0.3 + 0.9 * q27 + 0.6 * q15),
                 spSand(x, q17, 4.0, q16, q28, gr.z) * (0.3 + 1.0 * q28 + 0.6 * q16));
  ${tail(C, 'p.x + 0.5', '0.35 + 0.3 * p.y')}
}`;

  // -- Filigree Fold: a point is folded and turned inside out nine times; how near it came on the way to a
  //    centre, to an axis and to a circle gives the three channels. The fold drifts with q12 and opens on the kick.
  const f10FoldComp = (C) => `shader_body {
  ${f10Head}
  float ca = cos(q12 * 0.15), sa = sin(q12 * 0.15);
  vec2 z = vec2(p.x * ca - p.y * sa, p.x * sa + p.y * ca) * (1.5 - 0.08 * q10);
  vec2 c = vec2(0.66 + 0.07 * sin(q12 * 0.7) + 0.03 * q10, 0.5 + 0.07 * cos(q12 * 0.53));
  float t0 = 9.0, t1 = 9.0, t2 = 9.0;
  for (int i = 0; i < 9; i++) {
    z = abs(z) / clamp(dot(z, z), 0.08, 6.0) - c;
    t0 = min(t0, length(z));
    t1 = min(t1, abs(z.x));
    t2 = min(t2, abs(length(z) - 0.55));
  }
  vec3 ch = vec3(exp(-t0 * 12.0) * (0.25 + 1.2 * q29 + 0.8 * q10), exp(-t1 * 80.0) * (0.25 + 1.1 * q27 + 0.8 * q15), exp(-t2 * 90.0) * (0.25 + 1.2 * q28 + 0.9 * q16));
  float rr = length(p);
  ${tail(C, 'rr * 1.4', '0.5 - rr * 0.5')}
}`;

  // -- Maze Drift: eight wave trains of one wavelength, each going its own way, add up to a maze of walls that
  //    slowly rebuilds itself. The lows fill the walls, the mids draw their edges, the highs light the crests.
  const f10MazeComp = (C) => `shader_body {
  ${f10Head}
  vec2 x = p * (1.0 - 0.05 * q10) + 0.035 * vec2(sin(p.y * 5.0 + q12), cos(p.x * 4.0 - q12 * 0.8));
  float n = 0.0;
  for (int i = 0; i < 8; i++) {
    float fi = float(i);
    float a = fi * 2.399963;
    n += cos(dot(x, vec2(cos(a), sin(a))) * (30.0 + 3.0 * sin(fi * 2.7)) + q12 * (0.9 + 0.6 * sin(fi * 1.7)) + fi * 1.3);
  }
  n *= 0.125;
  float fn = fwidth(n) + 1e-4;
  float wall = smoothstep(-fn, fn, n);
  float edge = 1.0 - smoothstep(1.0, 2.5 + 2.0 * q15, abs(n) / fn);
  float crest = smoothstep(0.2, 0.3, n);
  vec3 ch = vec3(wall * (0.1 + 0.55 * q29 + 0.5 * q10) * (0.6 + n), edge * (0.35 + 0.9 * q27 + 0.8 * q15), crest * (0.12 + 0.8 * q28 + 0.9 * q16));
  float rr = length(p);
  ${tail(C, 'n * 2.0 + 0.5', '0.3 + 0.3 * n')}
}`;

  // -- Compass Field: a board of small needles. Each turns to the field of the three poles (two push, one pulls);
  //    near a pole the needles are longer and take its colour, and its onset shakes them.
  const f10NeedleComp = (C) => `shader_body {
  ${f10Head}
  ${f10Three}
  vec2 g = p * 19.0;
  vec2 id = floor(g);
  vec2 f = fract(g) - 0.5;
  vec2 cc = (id + 0.5) / 19.0;
  vec2 e0 = cc - c0, e1 = cc - c1, e2 = cc - c2;
  r0 = dot(e0, e0) + 1e-4; r1 = dot(e1, e1) + 1e-4; r2 = dot(e2, e2) + 1e-4;
  vec2 fld = (0.4 + q29 + q10) * e0 / (r0 + 0.01) + (0.4 + q27 + q15) * e1 / (r1 + 0.01) - 2.0 * (0.4 + q28 + q16) * e2 / (r2 + 0.01);
  ${f10Wgt}
  float h = fract(sin(dot(id, vec2(127.1, 311.7))) * 43758.5453);
  float th = atan(fld.y, fld.x) + (h - 0.5) * 2.6 * dot(wgt, vec3(q10, q15, q16)) * sin(q12 * 40.0 + h * 30.0);
  vec2 dir = vec2(cos(th), sin(th));
  float al = dot(f, dir), pe = abs(f.x * dir.y - f.y * dir.x);
  vec3 near = vec3(exp(-r0 * 7.0), exp(-r1 * 7.0), exp(-r2 * 7.0));
  float len = 0.2 + 0.24 * clamp(near.x + near.y + near.z, 0.0, 1.0);
  float pg = 19.0 * px;
  float wd = 0.04 * (1.0 - 0.6 * smoothstep(0.0, len, al));                 // thick tail, fine tip
  float needle = (1.0 - smoothstep(wd, wd + pg, pe)) * (1.0 - smoothstep(len, len + pg, abs(al)));
  vec3 ch = needle * (0.45 + 0.55 * step(0.0, al)) * (vec3(0.05, 0.05, 0.1) + near * lv * 1.4 + wgt * lv * 0.25);
  r0 = dot(d0, d0) + 1e-5; r1 = dot(d1, d1) + 1e-5; r2 = dot(d2, d2) + 1e-5;
  ${f10Cores}
  float rr = length(p);
  ${tail(C, 'rr * 1.3', '0.5 - rr * 0.5')}
}`;

  // ---- 1.13.1: eight scenes made for the genre groups that had few scenes of their own once "By genre" stopped
  //      filling a thin genre up (Drum & Bass, Hard dance, Rock, Trance, Pop). gH / gH2 are their hashes.
  const G11H = `float gH(float n) { return fract(sin(n * 127.1) * 43758.5453); }
float gH2(vec2 c) { return fract(sin(dot(c, vec2(127.1, 311.7))) * 43758.5453); }`;
  const G11P = `vec2 p = (uv - 0.5) * aspect.xy / ${SHORT};
  float px = fwidth(p.x) + 1e-5;
  float ax = aspect.x / ${SHORT};`;

  // -- Chop Slices: sixteen upright slices of running stripes, the bands in turn. Every snare cuts the picture anew
  //    (q14 counts: each slice gets another offset), the kick throws the slices up and down (q13, sprung), the
  //    hats light the cuts between them.
  const g11ChopComp = (C) => `${G11H}
shader_body {
  ${G11P}
  float s = (p.x / ax + 0.5) * 16.0;
  float id = floor(s), f = fract(s);
  float band = mod(id, 3.0);
  ${BAND_LVL}
  float cut = gH(id + 31.0 * floor(q14));
  float y = p.y + (gH(id + 7.0) - 0.5) * 1.2 * q13 + (cut - 0.5) * 0.5;
  float way = mod(id, 2.0) < 0.5 ? 1.0 : -1.0;
  float stripes = 0.5 + 0.5 * sin(y * (22.0 + 14.0 * gH(id + 11.0)) + cut * 6.2831 + way * q12 * (2.0 + 3.0 * gH(id + 3.0)));
  float edge = 0.62 - 0.42 * min(1.0, lvl);
  float bar = smoothstep(edge, edge + 0.06, stripes);
  float gap = smoothstep(0.0, 0.07, f) * smoothstep(0.0, 0.07, 1.0 - f);
  vec3 ch = gap * bar * (0.18 + 0.7 * lvl + 0.9 * env) * (0.25 + 0.75 * pow(stripes, 3.0)) * (0.55 + 0.45 * sin(f * 3.14159)) * ${BAND3};
  ch.z += (1.0 - gap) * (0.05 + 0.9 * q16 * step(0.55, fract(gH(id) * 7.0 + q17 * 0.381)));
  ${tail(C, '0.5 + p.x * 0.5', '0.45 + p.y * 0.3')}
}`;

  // -- Reese Coil: five thick strands of low end, each two waves a little out of tune, so they swell and thin out
  //    along the way; the faster the music, the faster they roll (q12). A fine line of the mids rides on each, and
  //    beads of the highs run along it.
  const g11ReeseComp = (C) => `shader_body {
  ${G11P}
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 5; i++) {
    float k = float(i);
    float beat = 0.5 + 0.5 * cos(p.x * (1.3 + 0.25 * k) - q12 * 0.4 + k * 1.7);
    float amp = (0.07 + 0.1 * q29) * (1.0 - 0.3 * q10);
    float y = (k - 2.0) * 0.17 + amp * beat * 0.5 * (sin(p.x * (5.0 + k) + q12 * (1.3 + 0.2 * k)) + sin(p.x * (5.7 + 1.1 * k) - q12 * (1.1 + 0.15 * k) + k));
    float d = abs(p.y - y);
    float th = 0.005 + 0.022 * q29 * beat + 0.012 * q10;
    ch.x += (1.0 - smoothstep(th, th + px * 1.5, d)) * (0.45 + 0.6 * q29) + 0.003 / (d * d + 0.003) * 0.2 * (0.3 + q29);
    float yh = y + 0.03 * sin(p.x * 40.0 + q12 * 5.0 + k) * (0.3 + q27);
    ch.y += (1.0 - smoothstep(0.003, 0.003 + px * 1.5, abs(p.y - yh))) * (0.2 + 0.9 * q27 + 0.8 * q15);
    float bx = (fract(p.x * 3.0 + (mod(k, 2.0) < 0.5 ? 1.0 : -1.0) * q12 * 0.2 + k * 0.37) - 0.5) / 3.0;
    ch.z += exp(-(bx * bx + (p.y - y) * (p.y - y)) * 5000.0) * (0.3 + q28 + 2.0 * q16);
  }
  ${tail(C, '0.5 + p.y', '0.45 - abs(p.y) * 0.5')}
}`;

  // -- Strobe Ladders: ladders side by side (seven in a wide window), running up and down in turn (q13). Each belongs to a band; its
  //    onsets light other rungs every time (q11, q14, q17 count).
  //    The look (owner, 2026-12-24: "nice concept with the mixed up and down movements but doesn't look visually
  //    appealing"; it was seven flat ladders of bars, all one size, on an empty ground): lines of light with a
  //    glow, not bars. The ladders stand at different depths (z: a near one is wider, brighter, sharper and
  //    faster). A rung that an onset lights drags a trail of light behind it, against its ladder's direction, so
  //    the two directions show in the light as well; the trail fades with the onset. A slow wave of brightness
  //    runs along each ladder ahead of its rungs, with the band's level. The ladders sway a little with their
  //    band. Behind each one stands a shaft of haze in its colour, drifting its way: faint in silence, there with
  //    the band. Every rung and rail stays drawn all the time; only its brightness changes.
  const g11LadderComp = (C) => `${G11H}
float ldN(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(gH2(i), gH2(i + vec2(1.0, 0.0)), f.x), mix(gH2(i + vec2(0.0, 1.0)), gH2(i + vec2(1.0, 1.0)), f.x), f.y);
}
shader_body {
  ${G11P}
  float ay = aspect.y / ${SHORT};
  float cols = clamp(floor(ax * 4.0 + 0.2), 4.0, 7.0);              // seven in a wide window, four in a square or upright one
  float s = (p.x / ax + 0.5) * cols;
  float id = floor(s), f0 = fract(s) - 0.5;
  float band = mod(id, 3.0);
  ${BAND_LVL}
  ${BAND_CNT}
  float way = mod(id, 2.0) < 0.5 ? 1.0 : -1.0;
  float z = 0.55 + 0.45 * fract(id * 0.618 + 0.1);                  // depth: 1 is the nearest
  float cw = ax / cols;                                             // a column's width on screen
  float win = 1.0 - smoothstep(0.42, 0.5, abs(f0));                 // nothing of a ladder reaches the next column
  float edge = 1.0 - smoothstep(0.55, 1.0, abs(p.y) * 2.0 / ay);    // the ladders come out of the dark, top and bottom
  // screen distance from the ladder's middle; the ladder sways with its band
  float x = (f0 + 0.03 * (0.3 + lvl) * sin(p.y * 2.6 + way * q13 * 0.6 + id * 2.1)
    + 0.008 * env * sin(p.y * 4.0 - way * q13 * 2.0 + id)) * cw;
  float hw = 0.36 * z * cw, pitch = 0.45 * z * cw;                  // half width, distance between rungs
  float Y = p.y / pitch + way * q13 * (2.2 + 0.6 * gH(id));
  float r = floor(Y), fy = fract(Y) - 0.5;
  float lw = 0.0018 + 0.003 * z, soft = px * (1.0 + 3.0 * (1.0 - z)), hs = 0.004 + 0.012 * z;
  float dxr = max(abs(x) - hw, 0.0);
  float inside = 1.0 - smoothstep(hw - lw - soft, hw, abs(x));
  float core = 0.0, halo = 0.0, trail = 0.0, hot = 0.0;
  // the rungs around this pixel: one ahead, the nearest, three behind (b: how far behind its rung the pixel is,
  // in rungs)
  for (int j = -1; j < 4; j++) {
    float k = float(j);
    float rj = r - way * k;
    float b = k + way * fy;
    float lit = step(0.5, fract(gH(rj + id * 17.0) * 7.0 + cnt * 0.381)) * env;
    float run = pow(0.5 + 0.5 * sin(rj * 0.55 + way * q13 * 1.7 + id * 1.3), 3.0);
    float amp = 0.1 + lvl * (0.2 + 0.5 * run) + 1.5 * lit;
    float d = length(vec2(dxr, b * pitch));
    float c = 1.0 - smoothstep(lw, lw + soft, d);
    core += c * amp;
    hot += c * lit;
    halo += exp(-d / hs) * amp;
    trail += smoothstep(-lw, lw, b * pitch) * exp(-max(b, 0.0) * 1.15) * (lit + 0.3 * lvl * run);
  }
  float dra = abs(abs(x) - hw);
  float rail = (1.0 - smoothstep(lw * 0.8, lw * 0.8 + soft, dra)) + 0.5 * exp(-dra / hs);
  float v = (rail * (0.14 + 0.45 * lvl + 0.25 * env) + core + 0.45 * halo + 0.9 * inside * trail)
    * (0.3 + 0.7 * z) * (0.25 + 0.75 * edge) * win;
  // the haze behind the ladder
  float beam = exp(-x * x / (hw * hw * 1.7)) * win * (0.3 + 0.7 * ldN(vec2(id * 7.3 + 0.5, p.y * 1.3 + way * q13 * 0.2)))
    * (0.03 + 0.28 * lvl + 0.12 * env) * (0.4 + 0.6 * edge);
  vec3 ch = (v + beam) * ${BAND3} + vec3(0.3 * hot * win * edge);
  ${tail(C, '0.5 + p.y', '0.45 - abs(p.x) * 0.3')}
}`;

  // -- Stomp Marks: every kick stamps a mark at a new place - a many-sided ring that runs outward and fades (the
  //    last three kicks: q11, q12, q13 are their ages, q14 counts them and so picks place, turn and number of sides).
  //    Cracks of the mids run from each mark's centre, dust of the highs glitters on its edge. (1.13.2, in place of
  //    Drop Hammers.)
  //    Behind the marks (owner, 2026-12-24: the scene needs a background, part of it steady, part of it with the
  //    music, next to nothing in silence; no mesh of cells): dust. A haze of it drifts slowly (q17: slower still
  //    when it is quiet) and shows with the low end and the mids, a little more after every snare (q31, a slow
  //    snare envelope: a glow, not a blink). Every stomp sends ripples through it: a few fine rings that run far
  //    beyond the mark, light the haze where they pass and push it aside. Motes of the highs rise all the time and
  //    glitter with the hats.
  const g11StompComp = (C) => `${G11H}
// soft noise 0..1, and three octaves of it: the haze
float smN(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(gH2(i), gH2(i + vec2(1.0, 0.0)), f.x), mix(gH2(i + vec2(0.0, 1.0)), gH2(i + vec2(1.0, 1.0)), f.x), f.y);
}
float smHaze(vec2 x) { return 0.55 * smN(x) + 0.3 * smN(x * 2.1 + 7.3) + 0.15 * smN(x * 4.3 + 19.1); }
shader_body {
  ${G11P}
  vec3 ch = vec3(0.0);
  float shock = 0.0, rings = 0.0;
  vec2 push = vec2(0.0);
  for (int i = 0; i < 3; i++) {
    float k = float(i);
    float age = i == 0 ? q11 : (i == 1 ? q12 : q13);
    float n = mod(q14 - k + 64.0, 64.0);
    vec2 v = p - (vec2(gH(n * 1.3 + 1.0), gH(n * 2.7 + 5.0)) - 0.5) * vec2(ax * 0.7, 0.6);
    float sides = 3.0 + floor(gH(n * 3.1 + 2.0) * 4.0);
    float seg = 6.2831853 / sides;
    float a = atan(v.y, v.x) + gH(n + 9.0) * 6.2831853 + age * 0.6;
    float r = length(v) * cos(mod(a, seg) - 0.5 * seg);
    float R = 0.03 + 0.6 * age;
    float fd = max(0.0, 1.0 - 1.1 * age);
    float w = 0.004 + 0.022 * fd * fd;
    float ring = 1.0 - smoothstep(w, w + px * 1.5, abs(r - R));
    float echo = (1.0 - smoothstep(0.003, 0.003 + px * 1.5, abs(r - R * 0.62))) * 0.5;
    float inside = 1.0 - smoothstep(R, R + px, r);
    ch.x += (ring + echo) * fd * (0.6 + 0.6 * q29) + inside * fd * fd * fd * 0.4 + 0.002 / ((r - R) * (r - R) + 0.002) * 0.25 * fd * fd;
    ch.y += pow(0.5 + 0.5 * cos(a * sides * 2.0), 40.0) * inside * smoothstep(0.0, 0.06, r) * fd * (0.15 + 0.9 * q27 + 0.9 * q15);
    ch.z += step(0.86, gH2(floor(v * 90.0) + n)) * smoothstep(0.38, 0.1, length(fract(v * 90.0) - 0.5)) * exp(-abs(r - R) * 28.0) * fd * (0.3 + q28 + 2.0 * q16);
    // the ripples in the dust: a round wave, faster and wider than the mark, gone after about a second; three fine
    // rings ride on it
    float sd = length(v) - 0.04 - 1.5 * age;
    float sf = max(0.0, 1.0 - 0.8 * age);
    float wave = exp(-sd * sd * 60.0) * sf * sf;
    shock += wave;
    rings += pow(0.5 + 0.5 * cos(sd * 64.0), 10.0) * wave;
    push += v / (length(v) + 1e-4) * wave;
  }
  // the haze: two fields drifting against each other, one of the low end, one of the mids
  vec2 hp = p * 1.7 - push * 0.1;
  float hzL = smoothstep(0.38, 0.8, smHaze(hp + vec2(q17 * 0.07, q17 * 0.03)));
  float hzM = smoothstep(0.42, 0.82, smHaze(hp * 1.3 + vec2(-q17 * 0.05, q17 * 0.06) + 31.0));
  ch.x += hzL * (0.015 + 0.13 * q29) + (0.05 + 0.5 * hzL + 0.25 * hzM) * shock * 0.45 + rings * 0.3 + 0.03 * q29;
  ch.y += hzM * (0.01 + 0.14 * q27 + 0.12 * q31);
  // motes: two layers, the nearer one larger and faster
  for (int i = 0; i < 2; i++) {
    float L = float(i);
    vec2 dq = p * (17.0 + 11.0 * L) + vec2(q17 * 0.25 + L * 7.3, time * (0.22 + 0.16 * L));
    vec2 id = floor(dq);
    float h = gH2(id + 40.0 * L);
    vec2 c = fract(dq) - 0.5 - (vec2(gH2(id + 1.3), gH2(id + 2.7)) - 0.5) * 0.5;
    float tw = 0.5 + 0.5 * sin(time * (0.8 + 2.4 * gH2(id + 5.1)) + h * 40.0);
    ch.z += step(0.82, h) * smoothstep(0.17, 0.04, length(c)) * (0.03 + tw * (0.3 * q28 + 0.6 * q16 * step(0.5, fract(h * 13.0))));
  }
  ${tail(C, '0.5 + p.x * 0.5', '0.45 + p.y * 0.3')}
}`;

  // -- Saw Wall: nine rows of saw teeth, sliding against each other; every kick pushes them on (q11). A row's teeth
  //    are as high as its band is loud.
  const g11SawComp = (C) => `${G11H}
shader_body {
  ${G11P}
  float y = p.y * 9.0;
  float r = floor(y), fb = 1.0 - fract(y);
  float band = mod(r + 300.0, 3.0);
  ${BAND_LVL}
  float way = mod(r + 300.0, 2.0) < 0.5 ? 1.0 : -1.0;
  float x = p.x * 7.0 + way * (q12 * (0.6 + gH(r + 50.0)) + q11);
  float fx = way > 0.0 ? fract(x) : 1.0 - fract(x);
  float hgt = 0.22 + 0.74 * clamp(lvl * 0.8 + env * 0.6, 0.0, 1.0);
  float m = smoothstep(0.0, px * 12.0, hgt * fx - fb);
  vec3 ch = m * ((0.25 + 0.75 * fx) * (0.22 + 0.7 * lvl + 0.8 * env) + pow(fx, 14.0) * (0.3 + env)) * ${BAND3};
  ch.z += (1.0 - m) * exp(-max(fb - hgt * fx, 0.0) * 14.0) * 0.5 * q16;
  ${tail(C, '0.5 + p.x * 0.4', '0.45 + p.y * 0.3')}
}`;

  // -- Stage Rig: seven lamps on a truss sweep their beams through drifting haze (q12 the sweep, q13 the haze), each
  //    in its band's colour and as bright as the band. Behind them stands a wall of small lights: rings of the low
  //    end run outward from its middle (q11, pushed on by the kick), slanted bars of the mids cross it (q14, pushed
  //    on by the snare), single lights twinkle with the hats (q17 counts them). In front, the polished floor mirrors
  //    all of it. Nothing lights above the truss, and the blinders under it only glow with the kick (owner
  //    2026-12-24: no flash above the lamps, the wavy crowd line gone, more going on behind the beams).
  const g11RigComp = (C) => `${G11H}
float gN(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(gH2(i), gH2(i + vec2(1.0, 0.0)), f.x), mix(gH2(i + vec2(0.0, 1.0)), gH2(i + vec2(1.0, 1.0)), f.x), f.y);
}
shader_body {
  ${G11P}
  vec3 ch = vec3(0.0);
  float fy = 0.33;                                           // the far edge of the floor
  float depth = clamp((p.y - fy) / (0.5 - fy), 0.0, 1.0);    // on the floor: 0 at that edge, 1 at the bottom
  vec2 m = vec2(p.x, p.y > fy ? 2.0 * fy - p.y : p.y);       // on the floor: the point it mirrors
  float below = smoothstep(-0.447, -0.43, m.y);              // light only below the truss
  // the wall of lights
  vec2 g = m * 34.0;
  vec2 id = floor(g);
  vec2 c = (id + 0.5) / 34.0;
  float lamp = 1.0 - smoothstep(0.2, 0.2 + px * 51.0, length(fract(g) - 0.5));
  float ring = pow(0.5 + 0.5 * cos(length(c * vec2(1.0, 1.5) + vec2(0.0, 0.08)) * 24.0 - q11), 4.0);
  float bars = pow(0.5 + 0.5 * cos((c.x + 0.6 * c.y) * 9.0 + q14), 6.0);
  float tw = step(0.88, gH2(id + floor(q17 + 0.5) * 7.0));
  ch += vec3(ring * (0.1 + 0.5 * q29), bars * (0.03 + 0.3 * q27), tw * (0.06 + 0.12 * q28 + 0.5 * q16)) * lamp * below * 0.6;
  // the beams, in haze that drifts through them
  float haze = 0.45 + 1.1 * (0.65 * gN(m * 2.5 + vec2(q13, 0.3 * q13)) + 0.35 * gN(m * 6.0 - vec2(0.7 * q13, q13)));
  for (int i = 0; i < 7; i++) {
    float k = float(i);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    vec2 v = m - vec2((k - 3.0) / 3.0 * 0.44 * ax, -0.42);
    float a = 0.55 * sin(q12 * (0.5 + 0.13 * k) + k * 1.9);
    vec2 dir = vec2(sin(a), cos(a));
    float along = dot(v, dir), side = v.x * dir.y - v.y * dir.x;
    float wd = 0.015 + 0.15 * max(along, 0.0);
    float beam = smoothstep(0.0, 0.01, along) * exp(-side * side / (wd * wd)) * exp(-along * 1.3);
    ch += (beam * haze * (0.12 + 0.75 * lvl + 1.1 * env) + exp(-dot(v, v) * 1500.0) * (0.6 + 0.9 * env) * below) * ${BAND3};
  }
  float truss = 1.0 - smoothstep(0.005, 0.005 + px, abs(m.y + 0.445));
  ch += vec3(0.12) * truss;
  ch += vec3(1.0, 0.6, 0.4) * 0.35 * q10 * q10 * exp(-(m.y + 0.425) * (m.y + 0.425) * 260.0) * below * pow(0.5 + 0.5 * cos(m.x / ax * 37.7), 6.0);
  // the floor mirrors less toward the viewer; its far edge is a thin dim line
  ch *= mix(1.0, 0.85 * exp(-depth * 1.2), smoothstep(fy - px, fy + px, p.y));
  ch += vec3(0.07) * (1.0 - smoothstep(0.0015, 0.0015 + px, abs(p.y - fy)));
  ${tail(C, '0.5 + p.x * 0.5', '0.5 - p.y * 0.4')}
}`;

  // -- Halo Rise: rings rise one after another through a pillar of light (q13 is the way up), widest half way.
  //    Each ring belongs to a band; the pillar swells with the low end.
  const g11HaloComp = (C) => `shader_body {
  ${G11P}
  vec3 ch = vec3(0.0);
  ch.x += exp(-p.x * p.x * (140.0 - 70.0 * min(1.0, q29))) * (0.2 + 0.55 * q29 + 0.5 * q10) + exp(-p.x * p.x * 9.0) * 0.08 * (0.5 + q29);
  for (int i = 0; i < 10; i++) {
    float k = float(i);
    float ph = fract(q13 * 0.35 + k / 10.0);
    float band = mod(k, 3.0);
    ${BAND_LVL}
    float open = sin(ph * 3.14159);
    float rx = 0.1 + 0.34 * open, ry = rx * 0.22;
    float cy = 0.6 - 1.2 * ph;
    float e = length(vec2(p.x / rx, (p.y - cy) / ry));
    float d = abs(e - 1.0) * ry;
    float w = 0.003 + 0.006 * env;
    // the near side of a ring is brighter than the far side: a fade round the ring, not a cut at its middle (the
    // glow reaches across the screen, so a cut there shows as a step in the brightness at every ring)
    float near_ = 0.725 + 0.275 * clamp((p.y - cy) / ry / sqrt(e * e + 0.2) * 1.1, -1.0, 1.0);
    ch += ((1.0 - smoothstep(w, w + px * 1.5, d)) + 0.0004 / (d * d + 0.0004) * 0.18) * open * near_ * (0.25 + 0.8 * lvl + 1.0 * env) * ${BAND3};
  }
  ${STARS('1.0', 'star')}
  ch.z += star;
  ${tail(C, '0.5 - p.y', '0.5 - abs(p.x) * 0.5')}
}`;

  // -- Confetti: paper pieces fall in three depths and tumble (q12), swaying; every kick throws them back up a
  //    little (q30, sprung). Each piece belongs to a band and shines on its onsets (other pieces each time).
  const g11ConfettiComp = (C) => `${G11H}
shader_body {
  ${G11P}
  vec3 ch = vec3(0.0);
  for (int i = 0; i < 3; i++) {
    float L = float(i);
    float sc = 6.0 + 3.0 * L;
    vec2 g = p * sc + vec2(L * 13.1, -q13 * (5.0 + 2.5 * L) + q30 * 1.6);
    g.x += 0.35 * sin(g.y * 0.7 + L * 2.0);
    vec2 id = floor(g), f = fract(g) - 0.5;
    float h = gH2(id + L * 37.0);
    float band = floor(fract(h * 5.3) * 3.0);
    ${BAND_LVL}
    ${BAND_CNT}
    f -= (vec2(gH2(id + 1.3), gH2(id + 2.7)) - 0.5) * 0.4;
    float a = h * 6.2831 + q12 * (0.3 + 0.5 * h) * (h > 0.5 ? 1.0 : -1.0);
    float flip = abs(cos(q12 * (0.8 + 1.6 * h) + h * 20.0));
    vec2 q = vec2(f.x * cos(a) - f.y * sin(a), f.x * sin(a) + f.y * cos(a));
    q.y /= max(flip, 0.1);
    float m = 1.0 - smoothstep(0.0, px * sc * 1.5, max(abs(q.x) - 0.2, abs(q.y) - 0.11));
    float pick = step(0.5, fract(h * 7.0 + cnt * 0.381));
    ch += step(0.4, h) * m * (0.3 + 0.7 * flip) * (0.3 + 0.6 * lvl + 1.1 * env * pick) * (1.0 - 0.25 * L) * ${BAND3};
  }
  ${tail(C, '0.5 + p.x * 0.5', '0.4 + p.y * 0.3')}
}`;

  // ---- 1.14.0: scenes whose drawn lines fall away into the distance (owner). The feedback is the tunnels' turned
  //      round: every frame the old picture is shrunk toward the centre (q1 > 1: `zoom: [1.0x, -a, -b]`, so energy
  //      and the kick speed it up), and the new lines are drawn large, near the rim. What comes in from beyond the
  //      edge of the screen is black.
  // `still`: read uv_orig, so the turning that the shared frame equations give the mesh (the tunnels' roll) stays out
  const recedeWarp = (body, still) => warpShader(body).replace('ret = max(c - 0.002, 0.0);',
    'c *= step(abs(src.x - 0.5), 0.5) * step(abs(src.y - 0.5), 0.5);\n  ret = max(c - 0.002, 0.0);').replace('(uv - 0.5)', still ? '(uv_orig - 0.5)' : '(uv - 0.5)');
  // their composite: in a kaleidoscope, a fold can ask for a place beyond the edge of the picture (the corners of a
  // square or upright screen); the texture then repeats, and copies of the figure stood in the corners. Here that
  // place is black, as in the feedback.
  const recedeComp = (C) => {
    const read = 'ch += (texture(sampler_blur1, k).xyz * scale1 + bias1) * 1.2;';
    const src = compShader(C);
    if (!src.includes(read)) throw new Error('recedeComp: the composite changed');
    return src.replace(read, read + '\n  ch *= step(abs(k.x - 0.5), 0.5) * step(abs(k.y - 0.5), 0.5);');
  };
  const RECEDE = {
    straight: 'float rs = r * q1;',
    roll: 'an += 0.004 * q3 + q2; float rs = r * q1;',                       // sways a little either way
    drain: 'an -= 0.014 + 0.02 * q10 + 0.01 * q29; float rs = r * q1;',      // turns as it sinks: spiral trails
  };
  // a wave point on a rectangle the shape of the screen: X, Y in -1..1 from the centre (hx, hy: half the screen in
  // wave units, see the aspect note in frameEqs)
  const scrPoint = (X, Y) => `a.x = 0.5 + (${X}) * 0.5 * a.q19; a.y = 0.5 + (${Y}) * 0.5 * a.q18;`;
  // A ring is one open line: its two ends lie at the same angle with two different samples, which shows as a break
  // there, and a turning feedback winds that break into a ladder of gaps. `closed` gives the value `v` without it,
  // into `out`: over the last `tail` of the ring it eases to the value the ring began with, so the ends meet.
  const closed = (v, out, tail = 0.08) => [
    `if (a.sample <= 0) a.v0 = ${v};`,
    'a.c0 = Math.min(1, a.sample / 0.02); a.c0 = a.c0 * a.c0 * (3 - 2 * a.c0);',
    `a.c1 = Math.min(1, (1 - a.sample) / ${tail}); a.c1 = a.c1 * a.c1 * (3 - 2 * a.c1);`,
    `${out} = a.v0 + (${v} - a.v0) * a.c0 * a.c1;`,
  ].join(' ');
  // the whole frame as one line: `scale` of the screen, each point pushed out by `push`, which may use a.v: the
  // waveform (`val`, the left channel unless given), closed, so the line's two ends meet in their corner
  const frameWave = (ch, alpha, scale, push, base, val) => wave({
    ch, base: Object.assign({ samples: 400 }, base || {}),
    frame: `a.a = Math.min(1, ${alpha});`,
    point: [
      closed(val || 'a.value1', 'a.v'),
      'a.sd = Math.min(3, Math.floor(a.sample * 4)); a.u = a.sample * 4 - a.sd;',
      'a.fx = a.sd < 0.5 ? -1 + 2 * a.u : (a.sd < 1.5 ? 1 : (a.sd < 2.5 ? 1 - 2 * a.u : -1));',
      'a.fy = a.sd < 0.5 ? -1 : (a.sd < 1.5 ? -1 + 2 * a.u : (a.sd < 2.5 ? 1 : 1 - 2 * a.u));',
      `a.k = (${scale}) * (1 + (${push}));`,
      scrPoint('a.fx * a.k', 'a.fy * a.k'),
    ].join('\n'),
  });
  // a side wall of Far Lines (`side` -1 left, 1 right), top to bottom, drawn every frame: the fine detail of the
  // waveform `val` (what a running mean along the line leaves over, so the highs) pushes it in and out, the mean
  // itself sways it a little; the highs and the hats make it brighter, never switch it on and off
  const farWall = (side, val) => wave({
    ch: 'b', base: { samples: 256 },
    frame: 'a.a = Math.min(1, 0.12 + 0.3 * a.q28 + 0.6 * a.q16);',
    point: [
      `a.lp = a.sample <= 0 ? ${val} : a.lp + 0.3 * (${val} - a.lp);`,
      `a.hp = Math.max(-1, Math.min(1, 3 * (${val} - a.lp)));`,
      scrPoint(`${side} * (0.94 + 0.05 * a.hp * (0.5 + a.q28 + 0.5 * a.q16) + 0.015 * a.lp)`, '-0.9 + 1.8 * a.sample'),
    ].join('\n'),
  });

  // half of a spectrum ring (`dir` '+' or '-'): the two halves start together at the low end and meet again at the
  // high end, so the ring has no break where the loud lows would stand next to the quiet highs. The lows sit at the
  // bottom; in a kaleidoscope (q7 > 1) on its axis, so that every fold shows them.
  const spectrumHalf = (dir, radius, height, alpha) => wave({
    ch: 'g', base: { samples: 256, spectrum: 1, smoothing: 0.3 },
    frame: `a.a = Math.min(1, ${alpha});`,
    point: [`a.t = (a.q7 > 1.5 ? 0 : 1.5707963) ${dir} 3.1415927 * a.sample;`, `a.rr = ${radius} + ${height} * Math.min(1, Math.abs(a.value1) * 0.5);`, pos('a.rr')].join('\n'),
  });

  // every scene, the shelved ones too (they carry `shelved: '<version>'`)
  function allScenes(D) {
    const C = (n) => D.vec3(n);
    return [
      {
        name: 'AtriHord - Ring Tunnel',
        preset: preset(C, {
          warp: 'tunnel', sym: [1, 2, 4, 6, 8], lobes: [3, 5, 6, 8], spike: 0.35,
          zoom: [0.988, 0.010, 0.010], decay: [0.97, 0.962, 0.9],
          init: 'a.jp=0;',
          frame: 'if (a.snare) a.jp = Math.random(); a.jp += 0.002; a.q12 = a.jp; a.q11 = 5 + 2 * Math.floor(3 * Math.min(0.99, a.q27));',
          waves: [
            mainShape({ scale: 0.17, alpha: '0.5 + 0.5 * a.q10' }),
            mainShape({ scale: 0.075, mul: 2, spin: -1, alpha: '0.35 + 0.4 * a.q29' }),
            jaggedRing(0.27),
            shimmer(0.42),
          ],
          shapes: [
            shape({ ch: 'r', base: { num_inst: 2 }, frame: 'a.rad = 0.08 + 0.3 * (1 - a.q10) + 0.006 * a.instance; a.border_a = 0.8 * a.q10 * a.q10;' }),
            sparks(0.34, 24),
          ],
        }),
      },
      {
        name: 'AtriHord - Star Gate',
        preset: preset(C, {
          warp: 'twist', sym: [2, 4, 6], lobes: [3, 5, 6], spike: 0.05,
          zoom: [0.986, 0.008, 0.012], decay: [0.972, 0.965, 0.9],
          init: 'a.rp=0;a.seed=0;',
          frame: 'a.rp -= 0.004 + 0.01 * a.q27 + 0.03 * a.q15; a.q12 = a.rp; a.q11 = 3 + Math.floor(3 * Math.min(0.99, a.q27)); if (a.hat) a.seed = Math.random(); a.q13 = a.seed;',
          waves: [
            mainShape({ scale: 0.2, alpha: '0.55 + 0.45 * a.q10' }),
            mainShape({ scale: 0.1, spin: -1, alpha: '0.4 + 0.4 * a.q29' }),
            // rose petals (green): q11 petals turning against the gate, fuller with the mids
            wave({
              ch: 'g',
              frame: 'a.a = Math.min(1, 0.2 + 0.6 * a.q27 + 0.4 * a.q15);',
              point: [
                `a.t = ${TAU} * a.sample;`,
                'a.pe = Math.pow(Math.abs(Math.cos(a.q11 * (a.t + a.q12) / 2)), 1.6 - a.q27);',
                'a.rr = 0.3 * (1 + 0.15 * a.q15) * (0.2 + 0.8 * a.pe);',
                pos('a.rr'),
              ].join('\n'),
            }),
            // hat dust (blue): dots scattered anew on each hat
            wave({
              ch: 'b', base: { samples: 96, usedots: 1, thick: 1 },
              frame: 'a.a = 0.15 * a.q28 + 0.85 * a.q16;',
              point: [
                `a.t = ${TAU} * ((a.sample * 7.31 + a.q13) % 1);`,
                'a.rr = 0.06 + 0.45 * ((a.sample * 13.77 + a.q13 * 3.1) % 1);',
                pos('a.rr'),
              ].join('\n'),
            }),
          ],
          shapes: [
            shape({ ch: 'r', base: { sides: 4, num_inst: 1 }, frame: 'a.sides = Math.round(a.q21); a.ang = -a.q25; a.rad = 0.1 + 0.35 * (1 - a.q10); a.border_a = 0.7 * a.q10 * a.q10;' }),
          ],
        }),
      },
      {
        name: 'AtriHord - Mandala Bloom',
        preset: preset(C, {
          warp: 'bloom', sym: [6, 8], lobes: [5, 6, 8], spike: 0.55,
          zoom: [0.992, 0.008, 0.008], decay: [0.968, 0.965, 0.91],
          init: 'a.pp=0;a.orb=0;',
          frame: 'a.pp += 0.003 + 0.004 * a.q27; a.q12 = a.pp; a.q11 = a.m1; a.orb += 0.004 + 0.03 * a.q10; a.q13 = a.orb;',
          waves: [
            // the flower (red): q20/q21 petals opening with the bass
            wave({
              ch: 'r',
              frame: 'a.a = 0.5 + 0.5 * a.q10;',
              point: [
                `a.t = ${TAU} * a.sample;`,
                'a.u = a.t - a.q25;',
                'a.p0 = Math.pow(Math.abs(Math.cos(a.q20 * a.u / 2)), 2.2 - 1.6 * a.q29);',
                'a.p1 = Math.pow(Math.abs(Math.cos(a.q21 * a.u / 2)), 2.2 - 1.6 * a.q29);',
                'a.rr = 0.2 * a.q26 * (0.3 + 0.7 * (a.p0 + (a.p1 - a.p0) * a.q22)) + 0.01 * a.value1;',
                pos('a.rr'),
              ].join('\n'),
            }),
            mainShape({ scale: 0.07, mul: 1, spin: -1, alpha: '0.3 + 0.5 * a.q29' }),
            jaggedRing(0.33),
            shimmer(0.45),
          ],
          shapes: [
            // orbiting rings (green): six circles turning with the beat, swelling with the mids
            shape({ ch: 'g', base: { num_inst: 6, sides: 48 }, frame: [
              `a.th = ${TAU} * a.instance / a.num_inst + a.q13;`,
              'a.x = 0.5 + 0.26 * Math.cos(a.th) * a.q18; a.y = 0.5 + 0.26 * Math.sin(a.th) * a.q19;',
              'a.rad = 0.018 + 0.03 * a.q27 + 0.02 * a.q15; a.border_a = 0.25 + 0.6 * a.q27 + 0.3 * a.q15;',
            ].join('\n') }),
            // twinkles (blue): small diamonds at random places on the hats
            shape({ ch: 'b', fill: true, base: { sides: 4, thickoutline: 0, num_inst: 14, rad: 0.005 }, frame: [
              'a.x = 0.5 + (Math.random() - 0.5) * 0.7 * a.q18; a.y = 0.5 + (Math.random() - 0.5) * 0.7 * a.q19;',
              'a.a = a.q16 * Math.random(); a.a2 = a.a; a.rad = 0.003 + 0.006 * a.q16;',
            ].join('\n') }),
          ],
        }),
      },
      {
        name: 'AtriHord - Pulse Field',
        preset: preset(C, {
          warp: 'ripple', sym: [1, 2, 4], lobes: [3, 5, 6], spike: 0.0,
          zoom: [0.99, 0.008, 0.01], decay: [0.966, 0.955, 0.9],
          waves: [
            mainShape({ scale: 0.14, alpha: '0.55 + 0.45 * a.q10' }),
            // circular spectrum (green): the frequency spectrum as a ring of spikes
            wave({
              ch: 'g', base: { samples: 256, spectrum: 1, smoothing: 0.3 },
              frame: 'a.a = 0.25 + 0.6 * a.q27 + 0.3 * a.q15;',
              point: [`a.t = ${TAU} * a.sample - a.q25 * 0.3;`, 'a.rr = 0.26 + 0.14 * Math.min(1, Math.abs(a.value1) * 0.5);', pos('a.rr')].join('\n'),
            }),
            shimmer(0.42),
          ],
          shapes: [
            // kick burst (red): a polygon of the main shape's lobe count that flies out on every kick
            shape({ ch: 'r', base: { sides: 4, num_inst: 2 }, frame: 'a.sides = Math.max(3, Math.round(a.q21)); a.ang = a.q25 + 0.3 * a.instance; a.rad = 0.1 + 0.4 * (1 - a.q10) + 0.015 * a.instance; a.border_a = 0.8 * a.q10;' }),
            sparks(0.36, 18),
          ],
        }),
      },
      {
        name: 'AtriHord - Aurora Veil',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.p1=0;a.p2=0.45;a.p3=0.8;',
          frame: [
            'a.av += 0.0024 + 0.004 * a.q27 + 0.002 * a.q29 + 0.012 * a.ke + 0.006 * a.se; a.q12 = a.av;',
            'a.tr += 0.0048 + 0.006 * Math.min(1.5, a.energy) + 0.04 * a.ke; a.q13 = a.tr;',
            // the brushes: a slow walk away, and a stroke on every onset of their band
            'a.p1 += 0.0025 + 0.03 * a.ke; if (a.p1 > 1.25) a.p1 -= 1.3;',
            'a.p2 += 0.0025 + 0.032 * a.se; if (a.p2 > 1.25) a.p2 -= 1.3;',
            'a.p3 += 0.003 + 0.03 * a.he + 0.004 * a.q28; if (a.p3 > 1.25) a.p3 -= 1.3;',
            'a.q11 = a.p1; a.q14 = a.p2; a.q17 = a.p3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: auroraComp,
        }),
      },
      {
        name: 'AtriHord - Lissajous Loom',
        preset: preset(C, {
          warp: 'weave', sym: [1, 2, 4], zoom: [0.992, 0.004, 0.006], decay: [0.955, 0.925, 0.9],
          init: 'a.lp=0;a.ra=2;a.rb=3;a.pa=1;a.pb=2;a.lt=1;a.lc=0;',
          frame: [
            'a.lp += 0.004 + 0.012 * a.q27 + 0.04 * a.q15;',
            'a.rset = [[1, 2], [2, 3], [3, 4], [3, 5], [4, 5], [5, 6], [1, 3], [2, 5]];',
            // a new figure every 8 kicks, or after 20 s when the music has no kick
            'if ((a.kick && a.kicks % 8 === 4) || a.time - a.lc > 20) { a.lc = a.time; a.pa = a.ra; a.pb = a.rb; a.np = a.rset[Math.floor(Math.random() * a.rset.length)]; a.ra = a.np[0]; a.rb = a.np[1]; a.lt = 0; }',
            'a.lt = Math.min(1, a.lt + 0.02);',
            'a.q12 = a.lp; a.q13 = a.ra; a.q14 = a.rb; a.q30 = a.pa; a.q31 = a.pb; a.q17 = a.lt * a.lt * (3 - 2 * a.lt);',
          ].join('\n'),
          waves: [
            // the figure (green): a Lissajous curve whose phase runs with the mids; it morphs to the next ratio
            wave({
              ch: 'g',
              frame: 'a.a = Math.min(1, 0.22 + 0.3 * a.q27 + 0.4 * a.q15);',
              point: [
                `a.t = ${TAU} * a.sample;`,
                'a.x0 = Math.sin(a.q30 * a.t + a.q12); a.y0 = Math.sin(a.q31 * a.t);',
                'a.x1 = Math.sin(a.q13 * a.t + a.q12); a.y1 = Math.sin(a.q14 * a.t);',
                'a.rr = 0.34 * (0.8 + 0.2 * a.q27 + 0.12 * a.q15);',
                'a.x = 0.5 + (a.rr * (a.x0 + (a.x1 - a.x0) * a.q17) + 0.01 * a.value1) * a.q32;',
                'a.y = 0.5 + (a.rr * (a.y0 + (a.y1 - a.y0) * a.q17) + 0.01 * a.value2) * a.q32;',
              ].join('\n'),
            }),
            // the scope (red): the signal against itself a moment earlier (and left against right), so a bass
            // note draws a loop and a kick throws it wide
            wave({
              ch: 'r', base: { samples: 512, smoothing: 0.5 },
              frame: 'a.a = 1;',
              point: [
                'a.n = Math.round(a.sample * 511); if (!a.buf || a.n === 0) a.buf = a.buf || [];',
                'a.buf[a.n] = a.value2; a.dl = a.n >= 18 ? a.buf[a.n - 18] : a.value2;',
                'a.g = 0.17 * (1 + 0.5 * a.q10);',
                'a.x = 0.5 + a.g * (a.value1 - a.dl) * 1.6 * a.q32; a.y = 0.5 - a.g * (a.value1 + a.dl) * 0.8 * a.q32;',
                'a.a = (a.n >= 18 ? 1 : 0) * Math.min(1, 0.5 + 0.4 * a.q29 + 0.4 * a.q10);',
              ].join('\n'),
            }),
            // the lace (blue): a finer figure of three times the ratio, in dots, with the highs
            wave({
              ch: 'b', base: { samples: 384, usedots: 1 },
              frame: 'a.a = Math.min(1, 0.12 + 0.5 * a.q28 + 0.5 * a.q16);',
              point: [
                `a.t = ${TAU} * a.sample;`,
                'a.rr = 0.44 + 0.02 * a.q16;',
                'a.x = 0.5 + a.rr * Math.sin(3 * a.q13 * a.t - 2 * a.q12) * a.q32; a.y = 0.5 + a.rr * Math.sin(3 * a.q14 * a.t) * a.q32;',
              ].join('\n'),
            }),
          ],
          shapes: [
            // the frame (red): a ring that closes in on every kick
            shape({ ch: 'r', frame: 'a.rad = 0.5 - 0.05 * a.q10; a.border_a = 0.1 + 0.5 * a.q10 * a.q10;' }),
          ],
        }),
      },
      {
        name: 'AtriHord - Neon Horizon',
        preset: preset(C, {
          zoom: [0.994, 0.002, 0], decay: [0.955, 0.972, 0.95],
          init: 'a.trav=0;a.ss=0;',
          frame: [
            'a.trav += 0.01 + 0.012 * Math.min(1.6, a.energy) + 0.03 * a.ke; a.q13 = a.trav % 1;',
            'a.ss += 0.0006 + 0.001 * a.q27; a.q12 = a.ss % 1;',
            'a.q11 = 1 + 0.07 * a.ke + 0.1 * a.q29;',
          ].join('\n'),
          warpSrc: HORIZON_WARP, compSrc: horizonComp,
          waves: [
            skyline(1), skyline(-1),
            // the horizon (red): the waveform as a line of light, brighter on the kick
            wave({
              ch: 'r', base: { samples: 256, smoothing: 0.4 },
              frame: 'a.a = Math.min(1, 0.25 + 0.3 * a.q29 + 0.5 * a.q10);',
              point: scr('a.sample', `${HZ} - 0.004 + 0.02 * a.value1 * (0.3 + a.q10)`),
            }),
            // stars (blue): scattered anew on each hat; the feedback lets them drift away from the sun
            wave({
              ch: 'b', base: { samples: 72, usedots: 1 },
              frame: 'if (a.q16 > 0.99) a.sd = Math.random(); a.a = Math.min(1, 0.2 + 0.4 * a.q28 + 0.6 * a.q16);',
              point: [
                hash('a.sample * 71.3 + (a.sd || 0)', 'a.hx'), hash('a.sample * 71.3 + (a.sd || 0)', 'a.hy', 78.233),
                scr('a.hx', `0.03 + ${HZ - 0.1} * a.hy`),
              ].join('\n'),
            }),
          ],
        }),
      },
      {
        name: 'AtriHord - Silk Currents',
        preset: preset(C, {
          sym: [1, 2], decay: [0.985, 0.984, 0.97],
          init: 'a.ft=0;a.e1=0;a.e2=0;',
          frame: [
            'a.ft += 0.006 + 0.008 * Math.min(1.6, a.energy) + 0.03 * a.ke; a.q12 = a.ft;',
            'a.q13 = 0.0006 + 0.0005 * Math.min(1.6, a.energy) + 0.0016 * a.ke;',
            'a.e1 += 0.009 + 0.012 * a.q29; a.e2 -= 0.007 + 0.012 * a.q27; a.q11 = a.e1; a.q14 = a.e2;',
          ].join('\n'),
          warpSrc: SILK_WARP,
          waves: [
            // loops of the waveform around the emitters (red: the low one, green: the two mid ones, blue: a
            // wider one in dots); the flow pulls them into threads
            wave({
              ch: 'r', base: { samples: 256, smoothing: 0.4 },
              frame: 'a.a = Math.min(1, 0.25 + 0.3 * a.q29 + 0.5 * a.q10);',
              point: [
                `a.t = ${TAU} * a.sample; a.rr = 0.05 + 0.07 * a.q29 + 0.05 * a.q10 + 0.05 * a.value1;`,
                'a.x = 0.5 + (0.26 * Math.cos(a.q11) + a.rr * Math.cos(a.t)) * a.q32; a.y = 0.5 + (0.2 * Math.sin(2 * a.q11) + a.rr * Math.sin(a.t)) * a.q32;',
              ].join('\n'),
            }),
            wave({
              ch: 'g', base: { samples: 256, smoothing: 0.4 },
              frame: 'a.a = Math.min(1, 0.2 + 0.5 * a.q27 + 0.5 * a.q15);',
              point: [
                `a.t = 2 * ${TAU} * a.sample; a.sd = a.sample < 0.5 ? 0 : 3.14159; a.rr = 0.035 + 0.05 * a.q27 + 0.04 * a.q15 + 0.04 * a.value2;`,
                'a.x = 0.5 + (0.34 * Math.cos(a.q14 + a.sd) + a.rr * Math.cos(a.t)) * a.q32; a.y = 0.5 + (0.34 * Math.sin(a.q14 + a.sd) + a.rr * Math.sin(a.t)) * a.q32;',
                'a.a = (Math.abs(a.sample - 0.5) < 0.006 ? 0 : 1) * Math.min(1, 0.2 + 0.5 * a.q27 + 0.5 * a.q15);',
              ].join('\n'),
            }),
            wave({
              ch: 'b', base: { samples: 200, usedots: 1 },
              frame: 'a.a = Math.min(1, 0.1 + 0.5 * a.q28 + 0.5 * a.q16);',
              point: [
                `a.t = ${TAU} * a.sample - a.q12 * 0.3; a.rr = 0.42 + 0.03 * Math.sin(5 * a.t + a.q12) + 0.05 * a.value1;`,
                pos('a.rr'),
              ].join('\n'),
            }),
          ],
          shapes: [
            // the low emitter (red): one soft blob on a slow figure of eight, swelling with the bass
            blob('r', 1, [
              'a.x = 0.5 + 0.26 * Math.cos(a.q11) * a.q18; a.y = 0.5 + 0.2 * Math.sin(2 * a.q11) * a.q19;',
              'a.rad = 0.035 + 0.06 * a.q29 + 0.05 * a.q10; a.a = Math.min(1, 0.2 + 0.5 * a.q29 + 0.5 * a.q10);',
            ].join('\n')),
            // the mid emitters (green): two blobs opposite each other on a wider circle, the other way round
            blob('g', 2, [
              `a.th = a.q14 + 3.14159 * a.instance;`,
              'a.x = 0.5 + 0.34 * Math.cos(a.th) * a.q18; a.y = 0.5 + 0.34 * Math.sin(a.th) * a.q19;',
              'a.rad = 0.025 + 0.045 * a.q27 + 0.04 * a.q15; a.a = Math.min(1, 0.15 + 0.6 * a.q27 + 0.5 * a.q15);',
            ].join('\n')),
            // the high emitters (blue): small sparks around the low emitter, on the hats
            shape({ ch: 'b', fill: true, base: { sides: 4, thickoutline: 0, num_inst: 10, rad: 0.005 }, frame: [
              `a.th = ${TAU} * Math.random(); a.rr = 0.05 + 0.12 * Math.random();`,
              'a.x = 0.5 + (0.26 * Math.cos(a.q11) + a.rr * Math.cos(a.th)) * a.q18; a.y = 0.5 + (0.2 * Math.sin(2 * a.q11) + a.rr * Math.sin(a.th)) * a.q19;',
              'a.a = (0.2 * a.q28 + 0.8 * a.q16) * Math.random(); a.a2 = a.a; a.rad = 0.003 + 0.006 * a.q16;',
            ].join('\n') }),
          ],
        }),
      },
      {
        name: 'AtriHord - Shockwave Reactor',
        preset: preset(C, {
          warp: 'blast', sym: [1, 2, 4], zoom: [0.985, 0.01, 0.012], decay: [0.955, 0.9, 0.88],
          init: 'a.g0=9;a.g1=9;a.g2=9;a.xa=0;a.xb=2.5;a.xs=0;',
          frame: [
            'if (a.kick) { a.g2 = a.g1; a.g1 = a.g0; a.g0 = 0; }',
            'a.gd = 1.1 / Math.max(20, a.fps || 60); a.g0 += a.gd; a.g1 += a.gd; a.g2 += a.gd;',
            'a.q11 = a.g0; a.q12 = a.g1; a.q13 = a.g2;',
            'if (a.snare) { a.xa = 6.2831853 * Math.random(); }',
            'a.q14 = a.xa;',
            'a.xs += 0.004 + 0.02 * a.q28 + 0.05 * a.q16; a.q31 = a.xs;',
          ].join('\n'),
          compSrc: reactorComp,
          waves: [
            // the core (red): the waveform as a small rough circle, bigger with the bass
            wave({
              ch: 'r', base: { samples: 256, smoothing: 0.2 },
              frame: 'a.a = Math.min(1, 0.55 + 0.45 * a.q10);',
              point: [`a.t = ${TAU} * a.sample;`, 'a.rr = 0.055 * (1 + 0.7 * a.q10 + 0.6 * a.q29) + 0.04 * a.value1;', pos('a.rr')].join('\n'),
            }),
            arc(0), arc(1),
            // sparks (blue): dots flying out of the core all the time, faster and brighter with the highs
            wave({
              ch: 'b', base: { samples: 120, usedots: 1 },
              frame: 'a.a = Math.min(1, 0.15 + 0.4 * a.q28 + 0.7 * a.q16);',
              point: [
                hash('a.sample * 97.1', 'a.h1'), hash('a.sample * 97.1', 'a.h2', 78.233),
                `a.t = ${TAU} * a.h1; a.rr = 0.07 + 0.5 * ((a.h2 + a.q31) % 1);`,
                pos('a.rr'),
              ].join('\n'),
            }),
          ],
          shapes: [
            // the shock rings (red): the last three kicks, each a ring that runs outward and fades
            shape({ ch: 'r', base: { num_inst: 3, sides: 90 }, frame: [
              'a.age = a.instance < 0.5 ? a.q11 : (a.instance < 1.5 ? a.q12 : a.q13);',
              'a.rad = 0.05 + 0.75 * a.age; a.fd = Math.max(0, 1 - 1.2 * a.age); a.border_a = a.fd * a.fd;',
            ].join('\n') }),
            // the core's body (red): a soft blob under the waveform circle
            blob('r', 1, 'a.rad = 0.05 + 0.05 * a.q29 + 0.05 * a.q10; a.a = Math.min(1, 0.35 + 0.4 * a.q29 + 0.4 * a.q10);'),
          ],
        }),
      },
      {
        name: 'AtriHord - Prism Lattice',
        preset: preset(C, {
          // `sym` is the number of cubes across the shorter side here (the composite has no kaleidoscope)
          warp: 'ripple', sym: [9, 12, 16], lobes: [3, 4, 6], spike: 0.2,
          zoom: [0.988, 0.008, 0.012], decay: [0.972, 0.968, 0.95],
          init: 'a.la=0;',
          frame: 'a.la += 0.0006 * a.dir; a.q12 = a.la;',
          compSrc: latticeComp,
          waves: [
            mainShape({ scale: 0.16, alpha: '0.6 + 0.4 * a.q10' }),
            // the spectrum as a ring of spikes (green)
            wave({
              ch: 'g', base: { samples: 256, spectrum: 1, smoothing: 0.4 },
              frame: 'a.a = Math.min(1, 0.35 + 0.6 * a.q27 + 0.3 * a.q15);',
              point: [`a.t = ${TAU} * a.sample + a.q25 * 0.4;`, 'a.rr = 0.24 + 0.16 * Math.min(1, Math.abs(a.value1) * 0.5);', pos('a.rr')].join('\n'),
            }),
            shimmer(0.4),
          ],
          shapes: [
            // kick burst (red): a ring that flies out on every kick and lights the cubes it passes
            shape({ ch: 'r', base: { num_inst: 2 }, frame: 'a.rad = 0.08 + 0.45 * (1 - a.q10) + 0.02 * a.instance; a.border_a = 0.9 * a.q10;' }),
            // hat lights (blue): a few blobs at random places
            blob('b', 6, 'a.x = 0.5 + (Math.random() - 0.5) * 0.9 * a.q18; a.y = 0.5 + (Math.random() - 0.5) * 0.9 * a.q19; a.rad = 0.03 + 0.03 * a.q16; a.a = a.q16 * Math.random();'),
          ],
        }),
      },
      {
        name: 'AtriHord - Glass Tide',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av += 0.006 + 0.006 * a.q27; a.q12 = a.av;',
            // the rings: a slow run outward, and a push on every onset of their band
            'a.g1 = (a.g1 + 0.05 + 0.05 * a.q29 + 0.4 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.05 + 0.05 * a.q27 + 0.4 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.06 + 0.05 * a.q28 + 0.4 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: tideComp,
        }),
      },
      {
        name: 'AtriHord - Ember Drift',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.sl=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.tr += 0.0035 + 0.007 * Math.min(1.5, a.energy) + 0.02 * a.ke; a.q13 = a.tr;',
            'a.sl += (Math.min(1, 0.5 * a.energy + 0.6 * a.ke) - a.sl) * 0.2; a.q31 = a.sl;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: emberComp,
        }),
      },
      {
        name: 'AtriHord - Helix Engine',
        preset: preset(C, {
          decay: [0.86, 0.86, 0.84],
          init: 'a.tw=0;',
          frame: [
            'a.tw += 0.02 + 0.02 * Math.min(1.5, a.energy) + 0.17 * a.ke; a.q12 = a.tw;',
            'a.q14 = 0.6 * Math.sin(a.time * 0.21); a.q11 = 0.32 * Math.sin(a.time * 0.13) + 0.05 * a.rot;',
          ].join(' '),
          warpSrc: HELIX_WARP, compSrc: helixComp,
          waves: [
            strand('r', 0, '0.45 + 0.6 * a.q29 + 0.5 * a.q10'),
            strand('g', 1, '0.35 + 0.7 * a.q27 + 0.5 * a.q15'),
            strand('b', 2, '0.35 + 0.8 * a.q28 + 0.5 * a.q16'),
            // rungs (green) between the low and the mid strand, lit by the waveform
            wave({
              ch: 'g', base: { samples: 512, smoothing: 0.3 },
              frame: 'a.a = 1;',
              point: [
                'a.j = Math.floor(a.sample * 32); a.u = a.sample * 32 - a.j; a.sj = (a.j + 0.5) / 32;',
                helix3('a.sj', 0), 'a.x0 = a.hx; a.y0 = a.hy; a.p0 = a.hp;',
                helix3('a.sj', 1),
                'a.hx = a.x0 + (a.hx - a.x0) * a.u; a.hy = a.y0 + (a.hy - a.y0) * a.u; a.hp = a.p0 + (a.hp - a.p0) * a.u;',
                'a.a = (a.u < 0.07 || a.u > 0.93 ? 0 : 1) * Math.min(1, (0.12 + 0.5 * a.q27 + 0.6 * Math.min(1, Math.abs(a.value1) * 1.5)) * Math.min(1, 0.25 + 0.5 * a.hp));',
                'a.x = 0.5 + a.hx * a.q32; a.y = 0.5 + a.hy * a.q32;',
              ].join('\n'),
            }),
          ],
          shapes: [
            // beads (blue) running along the high strand, flaring on the hats
            shape({ ch: 'b', fill: true, base: { sides: 12, thickoutline: 0, num_inst: 14, rad: 0.01 }, frame: [
              'a.sb = (a.instance / a.num_inst + a.q12 * 0.012) % 1;',
              helix3('a.sb', 2),
              'a.x = 0.5 + a.hx * a.q18; a.y = 0.5 + a.hy * a.q19;',
              'a.rad = (0.006 + 0.012 * a.q16 + 0.006 * a.q28) * a.hp;',
              'a.a = Math.min(1, 0.4 + 0.6 * a.q16 + 0.4 * a.q28); a.a2 = 0;',
            ].join('\n') }),
          ],
        }),
      },
      {
        name: 'AtriHord - Block Tide',
        preset: preset(C, {
          init: 'a.tr=0;a.wv=0;',
          frame: [
            'a.tr = (a.tr + 0.012 + 0.014 * Math.min(1.5, a.energy) + 0.045 * a.ke) % 256; a.q13 = a.tr;',
            'a.wv += 0.025 + 0.03 * a.q27 + 0.12 * a.se; a.q12 = a.wv;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: blockComp,
        }),
      },
      {
        name: 'AtriHord - Ink Bloom',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.0035 + 0.005 * Math.min(1.5, a.energy) + 0.022 * a.ke + 0.008 * a.se; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: inkComp,
        }),
      },
      {
        name: 'AtriHord - Arc Storm',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27 + 0.012 * a.ke; a.q12 = a.av;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: arcComp,
        }),
      },
      {
        name: 'AtriHord - Orbit Garden',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av += 0.003; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.005 + 0.008 * a.q29 + 0.07 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.005 + 0.008 * a.q27 + 0.07 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.006 + 0.008 * a.q28 + 0.05 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: orbitComp,
        }),
      },
      {
        name: 'AtriHord - Mosaic Glass',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.003 + 0.003 * a.q27 + 0.006 * a.ke; a.q12 = a.av; a.q13 = 0.25 * Math.sin(a.time * 0.05);',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: mosaicComp,
        }),
      },
      {
        name: 'AtriHord - Mercury Pool',
        preset: preset(C, {
          init: 'a.av=0;a.lf=0;',
          frame: [
            'a.av += 0.004 + 0.004 * Math.min(1.5, a.energy) + 0.012 * a.ke; a.q12 = a.av;',
            'a.lf = (a.lf + 0.006 + 0.01 * a.q28 + 0.05 * a.ke) % 1000; a.q13 = a.lf;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: mercuryComp,
        }),
      },
      {
        name: 'AtriHord - Wire Globe',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.c3=0;',
          frame: [
            'a.av = (a.av + 0.004 + 0.004 * Math.min(1.5, a.energy) + 0.02 * a.ke) % 6283.1853; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.012 + 0.1 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.015 + 0.12 * a.se) % 6283.1853; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: globeComp,
        }),
      },
      {
        name: 'AtriHord - Clockwork Rings',
        preset: preset(C, {
          init: 'a.av=0;a.t1=0;a.t2=0;a.t3=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av = (a.av + 0.002 + 0.002 * a.q27) % 1000; a.q12 = a.av;',
            'a.t1 += a.kick; a.t2 += a.snare; a.t3 += 0.5 * a.hat;',
            'if (a.t1 > 4096) { a.t1 -= 4096; a.g1 -= 4096; } if (a.t2 > 4096) { a.t2 -= 4096; a.g2 -= 4096; } if (a.t3 > 4096) { a.t3 -= 4096; a.g3 -= 4096; }',
            'a.g1 += (a.t1 - a.g1) * 0.18; a.g2 += (a.t2 - a.g2) * 0.18; a.g3 += (a.t3 - a.g3) * 0.18;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: clockComp,
        }),
      },
      {
        name: 'AtriHord - Echo Ridges',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;',
          frame: [
            'a.av = (a.av + 0.004 + 0.004 * a.q27) % 6283.1853; a.q12 = a.av;',
            'a.tr = (a.tr + 0.003 + 0.005 * Math.min(1.5, a.energy) + 0.015 * a.ke) % 4096; a.q13 = a.tr;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: ridgeComp,
        }),
      },
      {
        name: 'AtriHord - Hex Hive',
        preset: preset(C, {
          init: 'a.g1=0;a.g2=0;a.c3=0;',
          frame: [
            'a.g1 = (a.g1 + 0.03 + 0.04 * a.q29 + 0.45 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.03 + 0.04 * a.q27 + 0.4 * a.se) % 6283.1853; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: hexComp,
        }),
      },
      {
        name: 'AtriHord - Laser Fan',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av = (a.av + 0.004 + 0.004 * Math.min(1.5, a.energy)) % 6283.1853; a.q12 = a.av;',
            'a.g1 += 0.012 + 0.3 * a.ke; a.g2 += 0.014 + 0.3 * a.se; a.g3 += 0.016 + 0.25 * a.he;',
            'a.q11 = a.g1 % 6283.1853; a.q14 = a.g2 % 6283.1853; a.q17 = a.g3 % 6283.1853;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: laserComp,
        }),
      },
      {
        name: 'AtriHord - Shard Crown',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av = (a.av + 0.003 + 0.003 * Math.min(1.5, a.energy) + 0.02 * a.ke) % 360; a.q12 = a.av;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: shardComp,
        }),
      },
      {
        name: 'AtriHord - Harp Strings',
        preset: preset(C, {
          init: 'a.vp=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.vp = (a.vp + 0.3) % 6283.1853; a.q13 = a.vp;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: harpComp,
        }),
      },
      // Shelved (1.12.10, owner): Ferris Wheel. Its shader stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Ferris Wheel',
        shelved: '1.12.10',
        preset: preset(C, {
          init: 'a.av=0;a.c3=0;',
          frame: 'a.av = (a.av + 0.003 + 0.004 * Math.min(1.5, a.energy) + 0.015 * a.ke) % 6283.1853; a.q12 = a.av; a.c3 = (a.c3 + a.hat) % 64; a.q17 = a.c3;',
          warpSrc: AURORA_WARP, compSrc: ferrisComp,
        }),
      },
      {
        name: 'AtriHord - Bounce Line',
        preset: preset(C, {
          init: 'a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.g1 = (a.g1 + 0.05 + 0.06 * a.q29 + 0.25 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.05 + 0.06 * a.q27 + 0.25 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.06 + 0.06 * a.q28 + 0.2 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: bounceComp,
        }),
      },
      {
        name: 'AtriHord - Pendulum Wave',
        preset: preset(C, {
          init: 'a.sw=0;',
          frame: 'a.sw = (a.sw + 0.03 + 0.02 * Math.min(1.5, a.energy) + 0.05 * a.ke) % 125.663706; a.q13 = a.sw;',
          warpSrc: AURORA_WARP, compSrc: pendComp,
        }),
      },
      {
        name: 'AtriHord - Pinwheel Field',
        preset: preset(C, {
          init: 'a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.g1 = (a.g1 + 0.015 + 0.08 * a.q29 + 0.25 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.015 + 0.08 * a.q27 + 0.25 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.02 + 0.08 * a.q28 + 0.2 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: pinComp,
        }),
      },
      {
        name: 'AtriHord - Dance Floor',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av = (a.av + 0.004 + 0.004 * Math.min(1.5, a.energy)) % 6283.1853; a.q12 = a.av;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: floorComp,
        }),
      },
      // Shelved (1.12.5, owner): Bubble Tubes. Its shader (tubeComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Bubble Tubes',
        shelved: '1.12.5',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av = (a.av + 0.004) % 6283.1853; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.008 + 0.03 * a.q29 + 0.1 * a.ke) % 2560; a.g2 = (a.g2 + 0.008 + 0.03 * a.q27 + 0.1 * a.se) % 2560; a.g3 = (a.g3 + 0.01 + 0.03 * a.q28 + 0.08 * a.he) % 2560;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: tubeComp,
        }),
      },
      {
        name: 'AtriHord - Rail Rush',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.g2=0;',
          frame: [
            'a.av = (a.av + 0.003) % 6283.1853; a.q12 = a.av;',
            'a.tr = (a.tr + 0.02 + 0.04 * Math.min(1.5, a.energy) + 0.08 * a.ke) % 3000; a.q13 = a.tr;',
            'a.g2 = (a.g2 + 0.04 + 0.4 * a.se) % 6283.1853; a.q14 = a.g2;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: railComp,
        }),
      },
      {
        name: 'AtriHord - Nebula Drift',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.003 + 0.004 * Math.min(1.5, a.energy) + 0.02 * a.ke + 0.006 * a.se; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f01NebulaComp,
        }),
      },
      {
        name: 'AtriHord - Comet Run',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=1.3;a.g3=2.9;',
          frame: [
            'a.av += 0.004; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.006 + 0.008 * a.q29 + 0.05 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.006 + 0.008 * a.q27 + 0.05 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.007 + 0.008 * a.q28 + 0.04 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f01CometComp,
        }),
      },
      {
        name: 'AtriHord - Pulsar Beam',
        preset: preset(C, {
          init: 'a.sp=0;a.g1=0;',
          frame: [
            'a.sp = (a.sp + 0.015 + 0.02 * Math.min(1.5, a.energy) + 0.1 * a.se) % 6.2831853; a.q12 = a.sp;',
            'a.g1 = (a.g1 + 0.05 + 0.05 * a.q29 + 0.5 * a.ke) % 6283.1853; a.q11 = a.g1;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f01PulsarComp,
        }),
      },
      {
        name: 'AtriHord - Event Horizon',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av = (a.av + 0.008 + 0.012 * Math.min(1.5, a.energy) + 0.07 * a.ke) % 6283.1853; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f01HorizonComp,
        }),
      },
      {
        name: 'AtriHord - Star Chart',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;a.f1r=0;a.f1b=0;',
          frame: [
            'a.av += 0.01 + 0.014 * Math.min(1.5, a.energy) + 0.05 * a.ke; a.q12 = a.av;',
            'a.f1r = (a.f1r + 0.002 + 0.005 * Math.min(1.5, a.energy) + 0.02 * a.ke) % 6.2831853; a.q13 = a.f1r;',
            'a.f1b = (a.f1b + 0.009 + 0.018 * Math.min(1.5, a.energy) + 0.07 * a.ke) % 1000; a.q30 = a.f1b;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f01ChartComp,
        }),
      },
      {
        name: 'AtriHord - Meteor Shower',
        preset: preset(C, {
          init: 'a.tr=0;',
          frame: 'a.tr = (a.tr + 0.003 + 0.005 * Math.min(1.5, a.energy) + 0.018 * a.ke) % 4096; a.q13 = a.tr;',
          warpSrc: AURORA_WARP, compSrc: f01MeteorComp,
        }),
      },
      {
        name: 'AtriHord - Ringed Giant',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av = (a.av + 0.004 + 0.004 * Math.min(1.5, a.energy)) % 6283.1853; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.04 + 0.45 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.04 + 0.45 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.05 + 0.35 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f01GiantComp,
        }),
      },
      {
        name: 'AtriHord - Rain Glass',
        preset: preset(C, {
          init: 'a.av=0;a.f2t=0;',
          frame: [
            'a.av += 0.004; a.q12 = a.av;',
            'a.f2t = (a.f2t + 0.004 + 0.006 * Math.min(1.5, a.energy) + 0.045 * a.ke + 0.012 * a.se) % 4096; a.q13 = a.f2t;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02RainComp,
        }),
      },
      {
        name: 'AtriHord - Snow Flurry',
        preset: preset(C, {
          init: 'a.av=0;a.f2t=0;a.f2w=0;',
          frame: [
            'a.av += 0.004 + 0.003 * a.q27; a.q12 = a.av;',
            'a.f2t = (a.f2t + 0.003 + 0.004 * Math.min(1.5, a.energy) + 0.012 * a.ke) % 4096; a.q13 = a.f2t;',
            'a.f2w = (a.f2w + 0.002 + 0.03 * a.se) % 4096; a.q14 = a.f2w;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02SnowComp,
        }),
      },
      {
        name: 'AtriHord - Cloud Deck',
        preset: preset(C, {
          init: 'a.av=0;a.f2t=0;',
          frame: [
            'a.av += 0.003 + 0.003 * a.q27; a.q12 = a.av;',
            'a.f2t = (a.f2t + 0.004 + 0.006 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 1024; a.q13 = a.f2t;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02CloudComp,
        }),
      },
      {
        name: 'AtriHord - Moon Swell',
        preset: preset(C, {
          init: 'a.f2a=0;a.f2b=0;a.f2c=0;',
          frame: [
            'a.f2a = (a.f2a + 0.02 + 0.03 * a.q29 + 0.25 * a.ke) % 6283.1853; a.f2b = (a.f2b + 0.03 + 0.03 * a.q27 + 0.3 * a.se) % 6283.1853; a.f2c = (a.f2c + 0.05 + 0.04 * a.q28 + 0.25 * a.he) % 6283.1853;',
            'a.q11 = a.f2a; a.q14 = a.f2b; a.q17 = a.f2c;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02SwellComp,
        }),
      },
      {
        name: 'AtriHord - Maelstrom',
        preset: preset(C, {
          init: 'a.av=0;a.f2a=0;a.f2b=0;a.f2c=0;',
          frame: [
            'a.av = (a.av + 0.01 + 0.01 * Math.min(1.5, a.energy) + 0.05 * a.ke) % 6283.1853; a.q12 = a.av;',
            'a.f2a = (a.f2a + 0.02 + 0.03 * a.q29 + 0.3 * a.ke) % 6283.1853; a.f2b = (a.f2b + 0.025 + 0.03 * a.q27 + 0.3 * a.se) % 6283.1853; a.f2c = (a.f2c + 0.03 + 0.04 * a.q28 + 0.25 * a.he) % 6283.1853;',
            'a.q11 = a.f2a; a.q14 = a.f2b; a.q17 = a.f2c;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02MaelComp,
        }),
      },
      {
        name: 'AtriHord - Fog Lanterns',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.004 + 0.004 * a.q27 + 0.01 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f02FogComp,
        }),
      },
      {
        name: 'AtriHord - Cascade',
        preset: preset(C, {
          init: 'a.av=0;a.f2t=0;a.g0=9;',
          frame: [
            'a.av += 0.004; a.q12 = a.av;',
            'a.f2t = (a.f2t + 0.012 + 0.012 * Math.min(1.5, a.energy) + 0.04 * a.ke) % 1024; a.q13 = a.f2t;',
            'a.g0 = a.kick ? 0 : Math.min(9, a.g0 + 1 / Math.max(20, a.fps || 60)); a.q11 = a.g0;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f02FallComp,
        }),
      },
      {
        name: 'AtriHord - Frost Fern',
        preset: preset(C, {
          init: 'a.av=0;a.f2n=0;',
          frame: 'a.av += 0.003 + 0.02 * a.ke; a.q12 = a.av; a.f2n = (a.f2n + a.hat) % 64; a.q17 = a.f2n;',
          warpSrc: AURORA_WARP, compSrc: f02FrostComp,
        }),
      },
      {
        name: 'AtriHord - Night Skyline',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.tr = (a.tr + 0.0015 + 0.002 * Math.min(1.5, a.energy)) % 4096; a.q13 = a.tr;',
            f03Counts,
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03SkylineComp,
        }),
      },
      {
        name: 'AtriHord - Arch Corridor',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.tr = (a.tr + 0.007 + 0.011 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 3000; a.q13 = a.tr;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03ArchComp,
        }),
      },
      {
        name: 'AtriHord - Rose Window',
        preset: preset(C, {
          init: 'a.av=0;a.sw=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27 + 0.01 * a.ke; a.q12 = a.av;',
            'a.sw = (a.sw + 0.02 + 0.03 * Math.min(1.5, a.energy) + 0.1 * a.se) % 6283.1853; a.q13 = a.sw;',
            f03Counts,
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03RoseComp,
        }),
      },
      // Shelved (1.12.1, owner: it should go): Cable Bridge. Its shader (f03BridgeComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Cable Bridge',
        shelved: '1.12.1',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.vp=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.003 + 0.045 * a.ke) % 1000; a.q11 = a.g1;',
            'a.g2 = (a.g2 + 0.02 + 0.04 * a.q28 + 0.2 * a.he) % 6283.1853; a.q14 = a.g2;',
            'a.vp = (a.vp + 0.3) % 6283.1853; a.q13 = a.vp;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03BridgeComp,
        }),
      },
      {
        name: 'AtriHord - Tower Lights',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.tr=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.004; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.003 + 0.05 * a.ke) % 1000; a.q11 = a.g1;',
            'a.tr = (a.tr + 0.004 + 0.006 * Math.min(1.5, a.energy)) % 4096; a.q13 = a.tr;',
            'a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03TowerComp,
        }),
      },
      {
        name: 'AtriHord - Lamp Avenue',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.f3w=0;a.f3h=0;',
          frame: [
            'a.av += 0.004; a.q12 = a.av;',
            'a.tr = (a.tr + 0.008 + 0.012 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 3000; a.q13 = a.tr;',
            'a.f3w = (a.f3w + 0.004 + 0.1 * a.ke) % 1000; a.q11 = a.f3w; a.f3h = (a.f3h + a.hat) % 64; a.q17 = a.f3h;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03LampComp,
        }),
      },
      {
        name: 'AtriHord - Stairwell',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;',
          frame: [
            // 1.12.10 (owner): the pace at rest a quarter faster, the push of the beats three times as strong
            'a.av = (a.av + 0.001875 + 0.0025 * a.q27 + 0.024 * a.se) % 6283.1853; a.q12 = a.av;',
            'a.tr = (a.tr + 0.0075 + 0.0125 * Math.min(1.5, a.energy) + 0.105 * a.ke) % 3000; a.q13 = a.tr;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03StairComp,
        }),
      },
      {
        name: 'AtriHord - Coffered Dome',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.c3=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.03 + 0.35 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.02 + 0.3 * a.se) % 6283.1853; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f03DomeComp,
        }),
      },
      // Shelved (1.12.10, owner): Truchet Run. Its shader stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Truchet Run',
        shelved: '1.12.10',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av += 0.003 + 0.003 * a.q27; a.q12 = a.av; a.c1 = (a.c1 + a.kick) % 64; a.q11 = a.c1;',
            'a.g1 = (a.g1 + 0.03 + 0.04 * a.q29 + 0.3 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.035 + 0.04 * a.q27 + 0.3 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.045 + 0.05 * a.q28 + 0.3 * a.he) % 6283.1853;',
            'a.q13 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04TruchetComp,
        }),
      },
      {
        name: 'AtriHord - Spiral Lathe',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            // 1.12.10 (owner): more turning on the beat - the kick turns it five times as far as before, the snare joins in
            'a.av = (a.av + 0.0012 + 0.0015 * Math.min(1.5, a.energy) + 0.02 * a.ke + 0.008 * a.se) % 3000; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.006 + 0.008 * a.q29 + 0.07 * a.ke) % 512; a.g2 = (a.g2 + 0.006 + 0.008 * a.q27 + 0.07 * a.se) % 512; a.g3 = (a.g3 + 0.007 + 0.008 * a.q28 + 0.05 * a.he) % 512;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04SpiralComp,
        }),
      },
      {
        name: 'AtriHord - Poly Cage',
        preset: preset(C, {
          init: 'a.av=0;a.bv=0;',
          frame: [
            'a.av = (a.av + 0.005 + 0.005 * Math.min(1.5, a.energy) + 0.025 * a.ke) % 6283.1853; a.q12 = a.av;',
            'a.bv = (a.bv + 0.003 + 0.004 * a.q27 + 0.015 * a.se) % 6283.1853; a.q13 = a.bv;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04CageComp,
        }),
      },
      {
        name: 'AtriHord - Polygon Whirl',
        preset: preset(C, {
          init: 'a.av=0;a.tw=0;a.tv=0;',
          frame: [
            'a.av = (a.av + 0.002 + 0.002 * a.q27) % 6283.1853; a.q12 = a.av;',
            // the turn from one pentagon to the next: swings slowly, a kick winds it up and it springs back
            'a.tv += 0.05 * a.kick * a.dir; a.tv *= 0.93; a.tw += a.tv - 0.02 * a.tw;',
            'a.q13 = 0.1 * Math.sin(a.time * 0.23) + 0.05 * a.q29 + a.tw;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04WhirlComp,
        }),
      },
      {
        name: 'AtriHord - Fold Tree',
        preset: preset(C, {
          init: 'a.av=0;a.gr=1;a.g0=9;a.g1=9;a.g2=9;a.sx=0;a.sv=0;a.dr=1;a.hc=0;a.lt=0;',
          frame: [
            'a.dt = 1 / Math.max(20, a.fps || 60); a.av = (a.av + a.dt * (0.8 + 0.9 * Math.min(1.5, a.energy))) % 6283.1853; a.q12 = a.av;',
            'a.ld = (typeof window !== "undefined" && window.__visLoud != null) ? window.__visLoud : Math.max(0, Math.min(1, a.energy * 0.75));',
            // five levels stand in a quiet stretch, all nine when it is loud; it grows faster than it draws back
            'a.wt = 5 + 4 * Math.min(1, a.ld * 1.25); a.gr += Math.max(-1.1 * a.dt, Math.min(2.6 * a.dt, a.wt - a.gr)); a.q1 = a.gr;',
            'a.g0 += a.dt; a.g1 += a.dt; a.g2 += a.dt; if (a.kick) { a.g2 = a.g1; a.g1 = a.g0; a.g0 = 0; a.dr = -a.dr; }',
            'a.q11 = Math.min(9, a.g0); a.q14 = Math.min(9, a.g1); a.q17 = Math.min(9, a.g2);',
            // the push of a kick: a damped spring, from the other side every time
            'a.sv += (a.kick ? 5 * a.dr : 0) - a.dt * (30 * a.sx + 3.5 * a.sv); a.sx += a.sv * a.dt; a.q13 = a.sx;',
            'a.hc = (a.hc + a.hat) % 64; a.q2 = a.hc; a.lt = (a.lt + a.dt * (0.035 + 0.05 * Math.min(1.5, a.energy))) % 512; a.q3 = a.lt;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04TreeComp,
        }),
      },
      {
        name: 'AtriHord - Tumbling Blocks',
        preset: preset(C, {
          init: 'a.av=0;a.wv=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.003 + 0.003 * a.q27; a.q12 = a.av;',
            'a.wv = (a.wv + 0.02 + 0.03 * Math.min(1.5, a.energy) + 0.15 * a.ke) % 6283.1853; a.q13 = a.wv;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04BlocksComp,
        }),
      },
      {
        name: 'AtriHord - Chevron Drift',
        preset: preset(C, {
          init: 'a.av=0;a.w1=0;a.w2=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27 + 0.01 * a.se; a.q12 = a.av;',
            'a.w1 = (a.w1 + 0.006 + 0.012 * Math.min(1.5, a.energy) + 0.05 * a.ke) % 3000; a.q13 = a.w1;',
            'a.w2 = (a.w2 + 0.008 + 0.01 * a.q28 + 0.04 * a.he) % 3000; a.q14 = a.w2;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f04ChevronComp,
        }),
      },
      {
        name: 'AtriHord - Speaker Wall',
        preset: preset(C, {
          init: 'a.g1=9;a.g2=9;a.g3=9;a.sl=0;a.tg=0;a.li=4;',
          frame: [
            'a.gd = 1 / Math.max(20, a.fps || 60); a.g1 = a.kick ? 0 : Math.min(9, a.g1 + a.gd); a.g2 = a.snare ? 0 : Math.min(9, a.g2 + a.gd); a.g3 = a.hat ? 0 : Math.min(9, a.g3 + a.gd);',
            'a.tg += a.gd * (0.05 + 0.06 * a.energy) + (a.kick && a.kicks % 2 === 0 ? 0.33 : 0); a.sl += (a.tg - a.sl) * Math.min(1, 7 * a.gd); if (a.sl > 3000) { a.sl = 0; a.tg = 0; }',
            'a.li = (a.li + a.gd * (0.25 + 0.3 * a.q27)) % 6.2831853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3; a.q12 = a.sl; a.q13 = a.li;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05SpeakerComp,
        }),
      },
      {
        name: 'AtriHord - Piston Row',
        preset: preset(C, {
          init: 'a.z1=0;a.z2=0;a.z3=0;',
          frame: [
            'a.z1 = (a.z1 + 0.03 + 0.04 * a.q29 + 0.35 * a.ke) % 6283.1853; a.z2 = (a.z2 + 0.035 + 0.04 * a.q27 + 0.35 * a.se) % 6283.1853; a.z3 = (a.z3 + 0.04 + 0.05 * a.q28 + 0.3 * a.he) % 6283.1853;',
            'a.q11 = a.z1; a.q14 = a.z2; a.q17 = a.z3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05PistonComp,
        }),
      },
      {
        name: 'AtriHord - Tape Reels',
        preset: preset(C, {
          init: 'a.zt=0;a.z1=0;a.z2=0;a.z3=0;',
          frame: [
            'a.zt += 0.004; a.q12 = a.zt;',
            'a.z1 = (a.z1 + 0.012 + 0.02 * Math.min(1.5, a.energy) + 0.06 * a.ke) % 6283.1853; a.z2 = (a.z2 + 0.015 + 0.02 * Math.min(1.5, a.energy) + 0.06 * a.se) % 6283.1853;',
            'a.z3 = (a.z3 + 0.08 + 0.15 * a.q28 + 0.5 * a.he) % 6283.1853;',
            'a.q11 = a.z1; a.q14 = a.z2; a.q13 = a.z3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05ReelComp,
        }),
      },
      {
        name: 'AtriHord - Turntable',
        preset: preset(C, {
          init: 'a.zt=0;a.z1=0;a.z3=0;',
          frame: [
            'a.zt += 0.006; a.q12 = a.zt;',
            'a.z3 = (a.z3 + 0.03 + 0.012 * Math.min(1.5, a.energy)) % 6283.1853; a.q13 = a.z3;',
            'a.z1 = (a.z1 + 0.05 + 0.6 * a.ke) % 6283.1853; a.q11 = a.z1;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05TurnComp,
        }),
      },
      {
        name: 'AtriHord - Needle Meters',
        preset: preset(C, {
          init: 'a.n1=0;a.n2=0;a.n3=0;a.w1=0;a.w2=0;a.w3=0;',
          frame: [
            // a spring per needle: it runs after its band and overshoots on a hit
            'a.w1 += (Math.min(1.1, 0.12 + 1.2 * a.q29 + 0.5 * a.ke) - a.n1) * 0.22 - a.w1 * 0.32; a.n1 += a.w1;',
            'a.w2 += (Math.min(1.1, 0.12 + 1.2 * a.q27 + 0.5 * a.se) - a.n2) * 0.22 - a.w2 * 0.32; a.n2 += a.w2;',
            'a.w3 += (Math.min(1.1, 0.12 + 1.3 * a.q28 + 0.5 * a.he) - a.n3) * 0.22 - a.w3 * 0.32; a.n3 += a.w3;',
            'a.q11 = a.n1; a.q14 = a.n2; a.q17 = a.n3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05MeterComp,
        }),
      },
      {
        name: 'AtriHord - Piano Roll',
        preset: preset(C, {
          init: 'a.z3=0;',
          frame: 'a.z3 = (a.z3 + 0.008 + 0.012 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 4096; a.q13 = a.z3;',
          warpSrc: AURORA_WARP, compSrc: f05RollComp,
        }),
      },
      {
        name: 'AtriHord - Turbine',
        preset: preset(C, {
          init: 'a.z1=0;a.z2=0;a.c3=0;',
          frame: [
            'a.z1 = (a.z1 + 0.015 + 0.04 * Math.min(1.5, a.energy) + 0.22 * a.ke) % 4096; a.z2 = (a.z2 + 0.012 + 0.03 * a.q27 + 0.2 * a.se) % 4096; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.z1; a.q14 = a.z2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f05TurbineComp,
        }),
      },
      {
        name: 'AtriHord - Petal Bloom',
        preset: preset(C, {
          init: 'a.f6a=0;',
          frame: 'a.f6a = (a.f6a + 0.003 + 0.004 * a.q27 + 0.012 * a.ke) % 6283.1853; a.q12 = a.f6a;',
          warpSrc: AURORA_WARP, compSrc: f06petalComp,
        }),
      },
      {
        name: 'AtriHord - Tree Rings',
        preset: preset(C, {
          init: 'a.f6a=0;a.f6g=0;a.f6c1=0;a.f6c2=0;a.f6c3=0;',
          frame: [
            'a.f6a += 0.004; a.q12 = a.f6a;',
            'a.f6g = (a.f6g + 0.006 + 0.012 * Math.min(1.5, a.energy) + 0.06 * a.ke) % 3000; a.q13 = a.f6g;',
            'a.f6c1 = (a.f6c1 + a.kick) % 64; a.f6c2 = (a.f6c2 + a.snare) % 64; a.f6c3 = (a.f6c3 + a.hat) % 64;',
            'a.q11 = a.f6c1; a.q14 = a.f6c2; a.q17 = a.f6c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f06ringsComp,
        }),
      },
      {
        name: 'AtriHord - Firefly Meadow',
        preset: preset(C, {
          init: 'a.f6a=0;a.f6c1=0;a.f6c2=0;a.f6c3=0;',
          frame: [
            'a.f6a += 0.004 + 0.003 * a.q27; a.q12 = a.f6a;',
            'a.f6c1 = (a.f6c1 + a.kick) % 64; a.f6c2 = (a.f6c2 + a.snare) % 64; a.f6c3 = (a.f6c3 + a.hat) % 64;',
            'a.q11 = a.f6c1; a.q14 = a.f6c2; a.q17 = a.f6c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f06fireflyComp,
        }),
      },
      {
        name: 'AtriHord - Kelp Sway',
        preset: preset(C, {
          init: 'a.f6a=0;a.f6p1=0;a.f6p2=0;a.f6p3=0;a.f6x1=0;a.f6x2=0;a.f6x3=0;a.f6v1=0;a.f6v2=0;a.f6v3=0;',
          frame: [
            'a.f6a += 0.006 + 0.006 * a.q29; a.q12 = a.f6a;',
            // the lean of each band's strands: pushed by its onsets, pulled back by a spring, so it swings past and settles
            'a.f6v1 += 0.05 * a.kick - 0.03 * a.f6x1 - 0.1 * a.f6v1; a.f6x1 += a.f6v1;',
            'a.f6v2 += -0.05 * a.snare - 0.03 * a.f6x2 - 0.1 * a.f6v2; a.f6x2 += a.f6v2;',
            'a.f6v3 += 0.025 * a.hat - 0.04 * a.f6x3 - 0.12 * a.f6v3; a.f6x3 += a.f6v3;',
            'a.q13 = a.f6x1; a.q30 = a.f6x2; a.q31 = a.f6x3;',
            'a.f6p1 = (a.f6p1 + 0.03 + 0.03 * a.q29 + 0.3 * a.ke) % 6283.1853; a.f6p2 = (a.f6p2 + 0.03 + 0.03 * a.q27 + 0.3 * a.se) % 6283.1853; a.f6p3 = (a.f6p3 + 0.035 + 0.03 * a.q28 + 0.25 * a.he) % 6283.1853;',
            'a.q11 = a.f6p1; a.q14 = a.f6p2; a.q17 = a.f6p3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f06kelpComp,
        }),
      },
      {
        name: 'AtriHord - Shell Spiral',
        preset: preset(C, {
          init: 'a.f6a=0;a.f6g=0;a.f6c1=0;a.f6c2=0;a.f6c3=0;',
          frame: [
            'a.f6a = (a.f6a + 0.002 + 0.002 * a.q27) % 6283.1853; a.q12 = a.f6a;',
            'a.f6g = (a.f6g + 0.004 + 0.008 * Math.min(1.5, a.energy) + 0.05 * a.ke) % 3000; a.q13 = a.f6g;',
            'a.f6c1 = (a.f6c1 + a.kick) % 64; a.f6c2 = (a.f6c2 + a.snare) % 64; a.f6c3 = (a.f6c3 + a.hat) % 64;',
            'a.q11 = a.f6c1; a.q14 = a.f6c2; a.q17 = a.f6c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f06shellComp,
        }),
      },
      // Shelved (1.12.13, owner): Vine Climb. Its shader stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Vine Climb',
        shelved: '1.12.13',
        preset: preset(C, {
          init: 'a.f6g=0;a.f6c1=0;a.f6c2=0;a.f6c3=0;',
          frame: [
            // 2.5132741 = 18 leaves = two waves of the stem: the wrap does not show
            'a.f6g = (a.f6g + 0.0012 + 0.0025 * Math.min(1.5, a.energy) + 0.008 * a.ke) % 2.5132741; a.q13 = a.f6g;',
            'a.f6c1 = (a.f6c1 + a.kick) % 64; a.f6c2 = (a.f6c2 + a.snare) % 64; a.f6c3 = (a.f6c3 + a.hat) % 64;',
            'a.q11 = a.f6c1; a.q14 = a.f6c2; a.q17 = a.f6c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f06vineComp,
        }),
      },
      {
        name: 'AtriHord - Caustic Pool',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;',
          frame: 'a.av += 0.006 + 0.006 * Math.min(1.5, a.energy) + 0.02 * a.ke; a.q12 = a.av; a.g1 = (a.g1 + 0.05 + 0.4 * a.ke) % 6283.1853; a.q11 = a.g1;',
          warpSrc: AURORA_WARP, compSrc: f07CausticComp,
        }),
      },
      {
        name: 'AtriHord - Crystal Split',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.sp=0;',
          frame: [
            'a.av += 0.006 + 0.004 * a.q27; a.q12 = a.av; a.g1 = (a.g1 + 0.08 + 0.08 * a.q29 + 0.35 * a.ke) % 6283.1853; a.q11 = a.g1;',
            'a.sp += (Math.min(1, 0.6 * a.energy + 0.5 * a.ke) - a.sp) * 0.15; a.q13 = a.sp;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f07CrystalComp,
        }),
      },
      {
        name: 'AtriHord - Flare Chain',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.004 + 0.004 * Math.min(1.5, a.energy) + 0.015 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f07FlareComp,
        }),
      },
      {
        name: 'AtriHord - Bokeh Field',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.003 + 0.003 * Math.min(1.5, a.energy) + 0.008 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f07BokehComp,
        }),
      },
      {
        name: 'AtriHord - Slat Light',
        preset: preset(C, {
          init: 'a.av=0;a.dr=0;',
          frame: 'a.av += 0.005 + 0.004 * a.q27; a.q12 = a.av; a.dr = (a.dr + 0.0015 + 0.003 * Math.min(1.5, a.energy) + 0.012 * a.ke) % 3000; a.q13 = a.dr;',
          warpSrc: AURORA_WARP, compSrc: f07ShaftComp,
        }),
      },
      {
        name: 'AtriHord - Neon Sign',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av = (a.av + 0.004) % 6283.1853; a.q12 = a.av;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f07NeonComp,
        }),
      },
      {
        name: 'AtriHord - Soap Film',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;',
          frame: 'a.av += 0.004 + 0.005 * Math.min(1.5, a.energy) + 0.02 * a.ke + 0.008 * a.se; a.q12 = a.av; a.g1 = (a.g1 + 0.05 + 0.4 * a.ke) % 6283.1853; a.q11 = a.g1;',
          warpSrc: AURORA_WARP, compSrc: f07SoapComp,
        }),
      },
      // Shelved (1.10.3): Basket Weave - the idea may be worth keeping, but the design needs an overhaul first.
      // Its shader (f08WeaveComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Basket Weave',
        shelved: '1.10.3',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: 'a.av += 0.003 + 0.003 * a.q27; a.q12 = a.av; ' + f08Phases('0.03', '0.45'),
          warpSrc: AURORA_WARP, compSrc: f08WeaveComp,
        }),
      },
      {
        name: 'AtriHord - Paper Folds',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: 'a.av += 0.003 + 0.004 * Math.min(1.5, a.energy) + 0.012 * a.ke; a.q12 = a.av; a.q13 = 0.3 * Math.sin(a.time * 0.06); ' + f08Counts,
          warpSrc: AURORA_WARP, compSrc: f08FoldComp,
        }),
      },
      {
        name: 'AtriHord - Patchwork',
        preset: preset(C, {
          init: 'a.av=0;a.sl=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: 'a.av += 0.003 + 0.003 * a.q27; a.q12 = a.av; a.sl = (a.sl + 0.004 + 0.006 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 64; a.q13 = a.sl; ' + f08Counts,
          warpSrc: AURORA_WARP, compSrc: f08QuiltComp,
        }),
      },
      // Shelved (1.12.7, owner): Knit Rows. Its shader (f08KnitComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Knit Rows',
        shelved: '1.12.7',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: 'a.av = (a.av + 0.004 + 0.004 * Math.min(1.5, a.energy) + 0.012 * a.ke) % 900; a.q12 = a.av; ' + f08Phases('0.04', '0.5'),
          warpSrc: AURORA_WARP, compSrc: f08KnitComp,
        }),
      },
      // Shelved (1.12.1, owner: it should go): Ribbon Twirl. Its shader (f08RibbonComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Ribbon Twirl',
        shelved: '1.12.1',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: 'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av; ' + f08Phases('0.012', '0.3'),
          warpSrc: AURORA_WARP, compSrc: f08RibbonComp,
        }),
      },
      {
        name: 'AtriHord - Cross Stitch',
        preset: preset(C, {
          init: 'a.g1=0;a.g2=0;a.c3=0;',
          frame: 'a.g1 = (a.g1 + 0.03 + 0.03 * a.q29 + 0.45 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.03 + 0.03 * a.q27 + 0.45 * a.se) % 6283.1853; a.c3 = (a.c3 + a.hat) % 64; a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.c3;',
          warpSrc: AURORA_WARP, compSrc: f08StitchComp,
        }),
      },
      {
        name: 'AtriHord - Scallop Drift',
        preset: preset(C, {
          init: 'a.av=0;a.x1=0;a.x2=0;a.x3=0;a.v1=0;a.v2=0;a.v3=0;',
          frame: [
            'a.gd = 1 / Math.max(30, a.fps || 60); a.av += a.gd * (0.5 + 0.5 * Math.min(1.5, a.energy)) + 0.02 * a.ke + 0.01 * a.se; a.q12 = a.av;',
            'a.v1 += 7 * a.kick - (46 * a.x1 + 5.5 * a.v1) * a.gd; a.x1 += a.v1 * a.gd; a.v2 += 7 * a.snare - (46 * a.x2 + 5.5 * a.v2) * a.gd; a.x2 += a.v2 * a.gd; a.v3 += 5 * a.hat - (46 * a.x3 + 5.5 * a.v3) * a.gd; a.x3 += a.v3 * a.gd;',
            'a.q11 = a.x1; a.q14 = a.x2; a.q17 = a.x3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f08CutComp,
        }),
      },
      {
        name: 'AtriHord - Paper Fan',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: 'a.av = (a.av + 0.012 + 0.01 * a.q27) % 6283.1853; a.q12 = a.av; ' + f08Phases('0.02', '0.3'),
          warpSrc: AURORA_WARP, compSrc: f08FanComp,
        }),
      },
      {
        name: 'AtriHord - Dot Matrix',
        preset: preset(C, {
          init: 'a.av=0;a.g2=0;',
          frame: 'a.av += 0.004 + 0.004 * a.q27 + 0.01 * a.ke; a.q12 = a.av; a.g2 = (a.g2 + 0.03 + 0.45 * a.se) % 6283.1853; a.q14 = a.g2;',
          warpSrc: AURORA_WARP, compSrc: f09dotComp,
        }),
      },
      {
        name: 'AtriHord - Radar Sweep',
        preset: preset(C, {
          init: 'a.g1=0;a.c1=0;a.c3=0;',
          frame: [
            'a.g1 = (a.g1 + 0.012 + 0.01 * Math.min(1.5, a.energy) + 0.05 * a.ke) % 6283.1853; a.q11 = a.g1;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c3 = (a.c3 + a.hat) % 64; a.q14 = a.c1; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f09radarComp,
        }),
      },
      {
        name: 'AtriHord - Phosphor Trace',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av = (a.av + 0.006 + 0.006 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 6283.1853; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f09scopeComp,
        }),
      },
      {
        name: 'AtriHord - Glyph Ticker',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.c1=0;a.c2=0;a.c3=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.tr = (a.tr + 0.004 + 0.007 * Math.min(1.5, a.energy) + 0.025 * a.ke) % 4096; a.q13 = a.tr;',
            'a.c1 = (a.c1 + a.kick) % 64; a.c2 = (a.c2 + a.snare) % 64; a.c3 = (a.c3 + a.hat) % 64;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f09glyphComp,
        }),
      },
      {
        name: 'AtriHord - Segment Bars',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.004 + 0.004 * a.q27 + 0.012 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f09barsComp,
        }),
      },
      {
        name: 'AtriHord - Dither Plasma',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.005 + 0.006 * Math.min(1.5, a.energy) + 0.04 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f09ditherComp,
        }),
      },
      {
        name: 'AtriHord - Vector Solids',
        preset: preset(C, {
          init: 'a.av=0;a.g2=0;',
          frame: [
            'a.av = (a.av + 0.006 + 0.006 * Math.min(1.5, a.energy) + 0.04 * a.ke) % 6283.1853; a.q12 = a.av;',
            'a.g2 = (a.g2 + 0.004 + 0.03 * a.se) % 6283.1853; a.q13 = a.g2;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f09vecComp,
        }),
      },
      {
        name: 'AtriHord - Plotter Rose',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;a.g2=0;a.g3=0;',
          frame: [
            'a.av += 0.002 + 0.002 * a.q27; a.q12 = a.av;',
            'a.g1 = (a.g1 + 0.018 + 0.02 * a.q29 + 0.14 * a.ke) % 6283.1853; a.g2 = (a.g2 + 0.022 + 0.02 * a.q27 + 0.14 * a.se) % 6283.1853; a.g3 = (a.g3 + 0.028 + 0.02 * a.q28 + 0.1 * a.he) % 6283.1853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f09plotComp,
        }),
      },
      {
        name: 'AtriHord - Pole Lines',
        preset: preset(C, {
          init: 'a.av=0;a.fw=0;',
          frame: [
            'a.av += 0.004 + 0.004 * a.q27; a.q12 = a.av;',
            'a.fw = (a.fw + 0.03 + 0.05 * Math.min(1.5, a.energy) + 0.5 * a.ke) % 6283.1853; a.q13 = a.fw;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f10PoleComp,
        }),
      },
      // Shelved (1.12.2, owner): Well Grid. Its shader (f10WellComp) stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Well Grid',
        shelved: '1.12.2',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.005 + 0.005 * Math.min(1.5, a.energy) + 0.012 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f10WellComp,
        }),
      },
      {
        name: 'AtriHord - Murmuration',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.012 + 0.012 * Math.min(1.5, a.energy) + 0.03 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f10SwarmComp,
        }),
      },
      {
        name: 'AtriHord - Sand Plate',
        preset: preset(C, {
          init: 'a.c1=0;a.c2=0;a.c3=0;a.jt=0;',
          frame: [
            'a.c1 = (a.c1 + a.kick) % 60; a.c2 = (a.c2 + a.snare) % 60; a.c3 = (a.c3 + a.hat) % 60;',
            'a.q11 = a.c1; a.q14 = a.c2; a.q17 = a.c3;',
            'a.jt = (a.jt + 0.5 * Math.min(1, a.ke + a.se + a.he)) % 1000; a.q13 = a.jt;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: f10SandComp,
        }),
      },
      {
        name: 'AtriHord - Filigree Fold',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.003 + 0.003 * Math.min(1.5, a.energy) + 0.01 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f10FoldComp,
        }),
      },
      {
        name: 'AtriHord - Maze Drift',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.006 + 0.006 * Math.min(1.5, a.energy) + 0.03 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f10MazeComp,
        }),
      },
      {
        name: 'AtriHord - Compass Field',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av += 0.005 + 0.005 * Math.min(1.5, a.energy) + 0.012 * a.ke; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: f10NeedleComp,
        }),
      },
      // Shelved (1.14.2, owner): Chop Slices. Its shader stays; no playlist has it; the scene explorer can show it.
      {
        name: 'AtriHord - Chop Slices',
        shelved: '1.14.2',
        preset: preset(C, {
          init: 'a.av=0;a.c1=0;a.c2=0;a.c3=0;a.g1v=0;a.g1x=0;',
          frame: [
            'a.av = (a.av + 0.012 + 0.02 * Math.min(1.5, a.energy) + 0.06 * a.ke) % 6283.1853; a.q12 = a.av;',
            'a.g1v += 0.07 * a.kick - 0.12 * a.g1x - 0.18 * a.g1v; a.g1x += a.g1v; a.q13 = a.g1x;',
            f03Counts,
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: g11ChopComp,
        }),
      },
      {
        name: 'AtriHord - Reese Coil',
        preset: preset(C, {
          init: 'a.av=0;',
          frame: 'a.av = (a.av + 0.02 + 0.03 * Math.min(1.5, a.energy) + 0.08 * a.ke) % 6283.1853; a.q12 = a.av;',
          warpSrc: AURORA_WARP, compSrc: g11ReeseComp,
        }),
      },
      {
        name: 'AtriHord - Strobe Ladders',
        preset: preset(C, {
          init: 'a.tr=0;a.c1=0;a.c2=0;a.c3=0;',
          // the pace: slow in silence, with the loudness, a push on every kick
          frame: 'a.tr = (a.tr + 0.006 + 0.04 * Math.min(1.5, a.energy) + 0.1 * a.ke) % 4096; a.q13 = a.tr; ' + f03Counts,
          warpSrc: AURORA_WARP, compSrc: g11LadderComp,
        }),
      },
      {
        name: 'AtriHord - Stomp Marks',
        preset: preset(C, {
          init: 'a.g0=9;a.g1=9;a.g2=9;a.kn=0;a.gtr=0;a.gse=0;',
          frame: [
            'if (a.kick) { a.g2 = a.g1; a.g1 = a.g0; a.g0 = 0; a.kn = (a.kn + 1) % 64; }',
            'a.gd = 0.9 / Math.max(20, a.fps || 60); a.g0 += a.gd; a.g1 += a.gd; a.g2 += a.gd;',
            'a.q11 = a.g0; a.q12 = a.g1; a.q13 = a.g2; a.q14 = a.kn;',
            // the haze: its drift (a quarter of the pace in silence) and a slow snare envelope
            'a.gtr = (a.gtr + (0.25 + 0.75 * Math.min(1.5, a.energy)) / Math.max(20, a.fps || 60)) % 4096; a.q17 = a.gtr;',
            'a.gse = a.snare ? 1 : a.gse * 0.93; a.q31 = a.gse;',
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: g11StompComp,
        }),
      },
      {
        name: 'AtriHord - Saw Wall',
        preset: preset(C, {
          init: 'a.av=0;a.g1=0;',
          frame: 'a.av = (a.av + 0.006 + 0.008 * Math.min(1.5, a.energy)) % 4096; a.q12 = a.av; a.g1 = (a.g1 + 0.004 + 0.09 * a.ke) % 4096; a.q11 = a.g1;',
          warpSrc: AURORA_WARP, compSrc: g11SawComp,
        }),
      },
      {
        name: 'AtriHord - Stage Rig',
        preset: preset(C, {
          init: 'a.av=0;a.hz=0;a.rp=0;a.bp=0;a.hc=0;',
          frame: [
            'a.av = (a.av + 0.01 + 0.015 * Math.min(1.5, a.energy) + 0.03 * a.se) % 6283.1853; a.q12 = a.av;',
            'a.hz = (a.hz + 0.004 + 0.004 * Math.min(1.5, a.energy)) % 4096; a.q13 = a.hz;',                 // the haze drifts
            'a.rp = (a.rp + 0.02 + 0.03 * a.q29 + 0.22 * a.ke) % 6283.1853; a.q11 = a.rp;',                  // the wall's rings
            'a.bp = (a.bp + 0.015 + 0.03 * a.q27 + 0.2 * a.se) % 6283.1853; a.q14 = a.bp;',                  // the wall's bars
            'a.hc = (a.hc + a.hat) % 64; a.q17 = a.hc;',                                                     // which lights twinkle
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: g11RigComp,
        }),
      },
      {
        name: 'AtriHord - Halo Rise',
        preset: preset(C, {
          init: 'a.tr=0;',
          frame: 'a.tr = (a.tr + 0.006 + 0.01 * Math.min(1.5, a.energy) + 0.03 * a.ke) % 4096; a.q13 = a.tr;',
          warpSrc: AURORA_WARP, compSrc: g11HaloComp,
        }),
      },
      {
        name: 'AtriHord - Confetti',
        preset: preset(C, {
          init: 'a.av=0;a.tr=0;a.c1=0;a.c2=0;a.c3=0;a.g1v=0;a.g1x=0;',
          frame: [
            'a.av = (a.av + 0.03 + 0.04 * Math.min(1.5, a.energy) + 0.1 * a.se) % 6283.1853; a.q12 = a.av;',
            'a.tr = (a.tr + 0.004 + 0.006 * Math.min(1.5, a.energy)) % 4096; a.q13 = a.tr;',
            'a.g1v += 0.06 * a.kick - 0.1 * a.g1x - 0.2 * a.g1v; a.g1x += a.g1v; a.q30 = a.g1x;',
            f03Counts,
          ].join(' '),
          warpSrc: AURORA_WARP, compSrc: g11ConfettiComp,
        }),
      },
      // -- Frame Fall: three frames the shape of the screen, drawn every frame, fall away behind each other: a large
      //    one for the low end, a smaller one for the mids, the waveform round the rim for the highs. None is switched
      //    on and off (that left gaps between the bundles of frames): each bends with its part of the music, and the
      //    kick, the snare and the hats make theirs brighter and a little larger. The hats light the corners.
      {
        name: 'AtriHord - Frame Fall',
        preset: preset(C, {
          sym: [1], zoom: [1.016, -0.007, -0.012], decay: [0.988, 0.985, 0.97],
          warpSrc: recedeWarp(RECEDE.roll),
          waves: [
            frameWave('r', '0.1 + 0.25 * a.q29 + 0.75 * a.q10', '0.93', '0.025 * a.q10 + 0.07 * a.v * (0.4 + a.q29)', { smoothing: 0.7 }),
            frameWave('g', '0.08 + 0.25 * a.q27 + 0.75 * a.q15', '0.7', '0.03 * a.q15 + 0.06 * a.v * (0.4 + a.q27)', { smoothing: 0.4 }, 'a.value2'),
            frameWave('b', '0.03 + 0.1 * a.q28 + 0.25 * a.q16', '0.97', '0.04 * a.v', { smoothing: 0.3 }),
          ],
          shapes: [
            blob('b', 4, 'a.x = 0.5 + (a.instance % 2 < 0.5 ? -0.46 : 0.46); a.y = 0.5 + (a.instance < 1.5 ? -0.46 : 0.46); a.rad = 0.012 + 0.02 * a.q16; a.a = Math.min(1, 0.15 * a.q28 + 0.9 * a.q16);'),
          ],
        }),
      },
      // -- Echo Well: the waveform as a wide ring, drawn every frame, sinks into a well and turns as it sinks; the
      //    spectrum stands on a ring just outside it (lows at the bottom, highs at the top, the same on both sides),
      //    sparks of the highs between them. Both rings are closed: no break where a line's ends meet. No screen flash:
      //    most of this picture is the dark ground.
      {
        name: 'AtriHord - Echo Well',
        preset: preset(C, {
          sym: [1, 2, 3], zoom: [1.014, -0.007, -0.012], decay: [0.985, 0.98, 0.96], flash: 0,
          warpSrc: recedeWarp(RECEDE.drain), compSrc: recedeComp,
          waves: [
            wave({
              ch: 'r', base: { samples: 512, smoothing: 0.2 },
              frame: 'a.a = Math.min(1, 0.3 + 0.5 * a.q29 + 0.4 * a.q10);',
              point: [`a.t = ${TAU} * a.sample;`, closed('a.value1', 'a.v'), 'a.rr = 0.4 + 0.03 * a.q10 + 0.09 * a.v;', pos('a.rr')].join('\n'),
            }),
            spectrumHalf('+', '0.455', '0.1', '0.05 + 0.25 * a.q27 + 0.5 * a.q15'),
            spectrumHalf('-', '0.455', '0.1', '0.05 + 0.25 * a.q27 + 0.5 * a.q15'),
            wave({
              ch: 'b', base: { samples: 90, usedots: 1 },
              frame: 'a.a = Math.min(1, 0.1 + 0.4 * a.q28 + 0.8 * a.q16);',
              point: [hash('a.sample * 97.1 + a.time', 'a.h1'), hash('a.sample * 61.7 + a.time * 1.7', 'a.h2', 78.233), `a.t = ${TAU} * a.h1; a.rr = 0.36 + 0.14 * a.h2;`, pos('a.rr')].join('\n'),
            }),
          ],
        }),
      },
      // -- Deep Fold: a large star figure (its lobes change as in the tunnels) and a smaller one turning the other
      //    way are drawn on the beat and fall away behind each other, swaying.
      {
        name: 'AtriHord - Deep Fold',
        preset: preset(C, {
          sym: [1, 2], lobes: [3, 4, 5, 6], spike: 0.3, zoom: [1.015, -0.007, -0.014], decay: [0.987, 0.984, 0.965],
          warpSrc: recedeWarp(RECEDE.roll), compSrc: recedeComp,
          waves: [
            mainShape({ scale: 0.33, alpha: 'Math.min(1, 0.12 + 0.2 * a.q29 + 0.9 * a.q10)' }),
            mainShape({ ch: 'g', scale: 0.22, spin: -1, alpha: 'Math.min(1, 0.08 + 0.2 * a.q27 + 0.8 * a.q15)' }),
            wave({
              ch: 'b', base: { samples: 360, smoothing: 0.3 },
              frame: 'a.a = Math.min(1, 0.03 * a.q28 + 0.5 * a.q16 * a.q16);',
              point: [`a.t = ${TAU} * a.sample;`, 'a.rr = 0.46 + 0.03 * a.value1;', pos('a.rr')].join('\n'),
            }),
          ],
        }),
      },
      // -- Far Lines: the waveform as a line along the lower edge (low end) and one along the upper edge (mids),
      //    drawn every frame; they run away toward the middle like a floor and a ceiling. The side walls are drawn
      //    every frame too (uprights that came and went with the hats left gaps): they bristle with the highs of
      //    their channel, and the hats make them brighter.
      {
        name: 'AtriHord - Far Lines',
        preset: preset(C, {
          sym: [1], zoom: [1.013, -0.007, -0.012], decay: [0.988, 0.986, 0.97],
          warpSrc: recedeWarp(RECEDE.straight, true),
          waves: [
            wave({
              ch: 'r', base: { samples: 400, smoothing: 0.25 },
              frame: 'a.a = Math.min(1, 0.25 + 0.5 * a.q29 + 0.4 * a.q10);',
              point: scrPoint('-0.98 + 1.96 * a.sample', '-0.9 + 0.22 * a.value1 * (0.5 + a.q29)'),
            }),
            wave({
              ch: 'g', base: { samples: 400, smoothing: 0.25 },
              frame: 'a.a = Math.min(1, 0.2 + 0.5 * a.q27 + 0.4 * a.q15);',
              point: scrPoint('-0.98 + 1.96 * a.sample', '0.9 + 0.22 * a.value2 * (0.5 + a.q27)'),
            }),
            farWall(-1, 'a.value1'),
            farWall(1, 'a.value2'),
          ],
        }),
      },
      // -- Comet Drain: three lights circle near the rim, one per band, each pushed on by its onsets (q11, q14,
      //    q17 are their angles); their trails wind down into the middle.
      {
        name: 'AtriHord - Comet Drain',
        preset: preset(C, {
          sym: [1, 2], zoom: [1.012, -0.006, -0.01], decay: [0.99, 0.988, 0.985],
          init: 'a.g1=0;a.g2=2.1;a.g3=4.2;',
          frame: [
            'a.g1 = (a.g1 + 0.02 + 0.02 * a.q29 + 0.1 * a.ke) % 6.2831853; a.g2 = (a.g2 + 0.025 + 0.02 * a.q27 + 0.1 * a.se) % 6.2831853; a.g3 = (a.g3 + 0.03 + 0.02 * a.q28 + 0.08 * a.he) % 6.2831853;',
            'a.q11 = a.g1; a.q14 = a.g2; a.q17 = a.g3;',
          ].join(' '),
          warpSrc: recedeWarp(RECEDE.drain), compSrc: recedeComp,
          waves: [
            // the three lights: small rings, so their trails are tubes (a soft blob's trail fades at once)
            wave({
              ch: 'r', base: { samples: 40 },
              frame: 'a.a = Math.min(1, 0.55 + 0.3 * a.q29 + 0.5 * a.q10);',
              point: `a.t = ${TAU} * a.sample; a.rr = 0.012 + 0.022 * a.q29 + 0.02 * a.q10; a.x = 0.5 + (0.4 * Math.cos(a.q11) + a.rr * Math.cos(a.t)) * a.q32; a.y = 0.5 + (0.4 * Math.sin(a.q11) + a.rr * Math.sin(a.t)) * a.q32;`,
            }),
            wave({
              ch: 'g', base: { samples: 40 },
              frame: 'a.a = Math.min(1, 0.55 + 0.3 * a.q27 + 0.5 * a.q15);',
              point: `a.t = ${TAU} * a.sample; a.rr = 0.012 + 0.022 * a.q27 + 0.02 * a.q15; a.x = 0.5 + (0.33 * Math.cos(-a.q14) + a.rr * Math.cos(a.t)) * a.q32; a.y = 0.5 + (0.33 * Math.sin(-a.q14) + a.rr * Math.sin(a.t)) * a.q32;`,
            }),
            wave({
              ch: 'b', base: { samples: 40 },
              frame: 'a.a = Math.min(1, 0.55 + 0.3 * a.q28 + 0.5 * a.q16);',
              point: `a.t = ${TAU} * a.sample; a.rr = 0.012 + 0.022 * a.q28 + 0.02 * a.q16; a.x = 0.5 + (0.45 * Math.cos(a.q17) + a.rr * Math.cos(a.t)) * a.q32; a.y = 0.5 + (0.45 * Math.sin(a.q17) + a.rr * Math.sin(a.t)) * a.q32;`,
            }),
            // dust of the highs (blue): dots near the rim, drawn with the hats only
            wave({
              ch: 'b', base: { samples: 60, usedots: 1 },
              frame: 'a.a = Math.min(1, 0.05 * a.q28 + 0.7 * a.q16);',
              point: [hash('a.sample * 97.1 + a.time', 'a.h1'), hash('a.sample * 61.7 + a.time * 1.7', 'a.h2', 78.233), `a.t = ${TAU} * a.h1; a.rr = 0.3 + 0.18 * a.h2;`, pos('a.rr')].join('\n'),
            }),
          ],
        }),
      },
    ];
  }

  // the scenes the playlists use: all but the shelved ones
  // Scenes of other files (scenes-2.js): VisPresets.add(build, modified) hands in a function that builds its scenes
  // for a design, like allScenes, and the dates they last changed. They follow the scenes of this file.
  const MORE = [], MORE_MODIFIED = {};
  const everyScene = (D) => allScenes(D).concat(...MORE.map((build) => build(D)));
  const scenes = (D) => everyScene(D).filter((sc) => !sc.shelved);

  // when each scene last changed ('YYYY-MM-DD HH:MM', by name without the prefix): the scene explorer sorts by it
  // MODIFIED:BEGIN (written by tools/vis_scene_dates.js - do not edit)
  const MODIFIED = {
    "Arc Storm": '2026-12-13 11:45',
    "Arch Corridor": '2026-12-13 12:17',
    "Aurora Veil": '2026-11-29 12:26',
    "Basket Weave": '2026-12-21 19:00',
    "Block Tide": '2026-12-12 14:34',
    "Bokeh Field": '2026-12-13 12:24',
    "Bounce Line": '2026-12-13 12:17',
    "Bubble Tubes": '2026-12-21 19:00',
    "Cable Bridge": '2026-12-21 19:00',
    "Cascade": '2027-01-01 20:54',
    "Caustic Pool": '2026-12-13 12:17',
    "Chevron Drift": '2026-12-13 12:17',
    "Chop Slices": '2026-12-21 23:13',
    "Clockwork Rings": '2026-12-13 12:17',
    "Cloud Deck": '2026-12-13 12:17',
    "Coffered Dome": '2026-12-13 12:36',
    "Comet Drain": '2026-12-24 13:28',
    "Comet Run": '2026-12-13 12:17',
    "Compass Field": '2026-12-13 12:17',
    "Confetti": '2026-12-21 23:13',
    "Cross Stitch": '2026-12-21 19:00',
    "Crystal Split": '2026-12-13 12:17',
    "Dance Floor": '2026-12-13 12:17',
    "Deep Fold": '2026-12-24 13:28',
    "Dither Plasma": '2026-12-13 12:17',
    "Dot Matrix": '2026-12-13 12:17',
    "Echo Ridges": '2026-12-13 12:17',
    "Echo Well": '2026-12-24 13:28',
    "Ember Drift": '2026-12-12 14:34',
    "Event Horizon": '2026-12-13 12:17',
    "Far Lines": '2026-12-24 13:28',
    "Ferris Wheel": '2026-12-13 12:17',
    "Filigree Fold": '2026-12-13 12:17',
    "Firefly Meadow": '2026-12-13 12:17',
    "Flare Chain": '2026-12-13 12:17',
    "Fog Lanterns": '2026-12-13 12:17',
    "Fold Tree": '2027-01-02 16:00',
    "Frame Fall": '2026-12-24 13:28',
    "Frost Fern": '2026-12-13 12:17',
    "Glass Tide": '2026-12-12 14:34',
    "Glyph Ticker": '2026-12-13 12:17',
    "Halo Rise": '2026-12-24 13:32',
    "Harp Strings": '2026-12-13 12:17',
    "Helix Engine": '2026-12-12 14:34',
    "Hex Hive": '2026-12-13 12:17',
    "Ink Bloom": '2026-12-12 14:34',
    "Kelp Sway": '2026-12-13 12:39',
    "Knit Rows": '2026-12-13 12:17',
    "Lamp Avenue": '2026-12-20 11:42',
    "Laser Fan": '2026-12-13 12:17',
    "Lissajous Loom": '2026-11-29 12:26',
    "Maelstrom": '2026-12-13 12:17',
    "Mandala Bloom": '2026-11-14 12:06',
    "Maze Drift": '2026-12-13 12:17',
    "Mercury Pool": '2026-12-13 11:45',
    "Meteor Shower": '2026-12-13 12:17',
    "Moon Swell": '2026-12-13 12:34',
    "Mosaic Glass": '2026-12-13 11:45',
    "Murmuration": '2026-12-13 12:17',
    "Nebula Drift": '2026-12-13 12:17',
    "Needle Meters": '2026-12-13 12:17',
    "Neon Horizon": '2026-11-29 12:26',
    "Neon Sign": '2026-12-13 12:25',
    "Night Skyline": '2026-12-21 22:25',
    "Orbit Garden": '2026-12-13 11:45',
    "Scallop Drift": '2027-01-01 20:54',
    "Paper Fan": '2026-12-13 12:17',
    "Paper Folds": '2026-12-13 12:17',
    "Patchwork": '2026-12-13 12:17',
    "Pendulum Wave": '2026-12-13 12:17',
    "Petal Bloom": '2026-12-13 12:17',
    "Phosphor Trace": '2026-12-13 12:17',
    "Piano Roll": '2026-12-13 12:17',
    "Pinwheel Field": '2026-12-13 12:17',
    "Piston Row": '2026-12-13 12:17',
    "Plotter Rose": '2026-12-13 12:17',
    "Pole Lines": '2026-12-13 12:17',
    "Poly Cage": '2026-12-13 12:17',
    "Polygon Whirl": '2026-12-13 12:17',
    "Prism Lattice": '2026-11-29 12:26',
    "Pulsar Beam": '2026-12-13 12:17',
    "Pulse Field": '2026-11-14 12:06',
    "Radar Sweep": '2026-12-13 12:17',
    "Rail Rush": '2026-12-13 12:17',
    "Rain Glass": '2026-12-24 15:50',
    "Reese Coil": '2026-12-21 23:13',
    "Ribbon Twirl": '2026-12-21 19:00',
    "Ring Tunnel": '2026-11-14 12:06',
    "Ringed Giant": '2026-12-13 12:33',
    "Rose Window": '2026-12-13 12:17',
    "Sand Plate": '2026-12-13 12:17',
    "Saw Wall": '2026-12-21 23:13',
    "Segment Bars": '2026-12-13 12:17',
    "Shard Crown": '2026-12-21 22:21',
    "Shell Spiral": '2026-12-13 12:17',
    "Shockwave Reactor": '2026-12-21 22:18',
    "Silk Currents": '2026-11-29 12:26',
    "Slat Light": '2026-12-13 12:17',
    "Snow Flurry": '2026-12-13 12:17',
    "Soap Film": '2026-12-13 12:17',
    "Speaker Wall": '2027-01-01 20:54',
    "Spiral Lathe": '2026-12-21 22:25',
    "Stage Rig": '2026-12-24 13:37',
    "Stairwell": '2026-12-21 22:25',
    "Star Chart": '2026-12-21 22:25',
    "Star Gate": '2026-11-14 12:06',
    "Stomp Marks": '2026-12-24 13:31',
    "Strobe Ladders": '2026-12-24 15:15',
    "Tape Reels": '2026-12-13 12:17',
    "Tower Lights": '2026-12-13 12:17',
    "Tree Rings": '2026-12-13 12:17',
    "Truchet Run": '2026-12-13 12:17',
    "Tumbling Blocks": '2026-12-13 12:17',
    "Turbine": '2026-12-21 22:28',
    "Turntable": '2026-12-13 12:17',
    "Vector Solids": '2026-12-13 12:17',
    "Vine Climb": '2026-12-13 12:17',
    "Well Grid": '2026-12-21 19:00',
    "Wire Globe": '2026-12-13 11:45',
  };
  // MODIFIED:END
  window.VisPresets = Object.assign(window.VisPresets || {}, {
    set: scenes,
    all: everyScene,                     // with the shelved ones (the scene explorer)
    modified: (name) => { const n = String(name).replace(/^AtriHord - /, ''); return MODIFIED[n] || MORE_MODIFIED[n] || ''; },
    add(build, modified) { MORE.push(build); Object.assign(MORE_MODIFIED, modified || {}); },
    // what a scene is built from, for the scene files that follow this one
    kit: { fn, TAU, list, preset, wave, shape, mainShape, pos, sf, tail, hash, scr, scrPoint, frameWave, warpShader, recedeWarp,
      WARPS, RECEDE, SHORT, BLUR, BAND3, BAND_LVL, BAND_CNT, STARS, SEG, HASH1, HASH2, CLEAR_WARP: AURORA_WARP },
    rings: (D) => scenes(D)[0].preset,   // the first scene on its own (older callers)
  });
})();
