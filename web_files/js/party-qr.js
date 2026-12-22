/* A small QR code writer for the watch-together invite link: byte mode, error correction M, versions 1-15
 * (up to 412 bytes). No dependency and nothing is sent anywhere - the link holds the room's secret.
 * AtriQR.matrix(text) -> rows of booleans; AtriQR.svg(text) -> an <svg> element with its quiet zone. */
(function (root) {
  "use strict";

  // Per version 1..15 at level M: error correction codewords per block, number of blocks (ISO 18004).
  const ECC_LEN = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24];
  const BLOCKS = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10];
  const MASKS = [
    (x, y) => (x + y) % 2 === 0, (x, y) => y % 2 === 0, (x) => x % 3 === 0, (x, y) => (x + y) % 3 === 0,
    (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0, (x, y) => (x * y) % 2 + (x * y) % 3 === 0,
    (x, y) => ((x * y) % 2 + (x * y) % 3) % 2 === 0, (x, y) => ((x + y) % 2 + (x * y) % 3) % 2 === 0,
  ];

  function rawModules(ver) {
    let n = (16 * ver + 128) * ver + 64;
    if (ver >= 2) {
      const align = Math.floor(ver / 7) + 2;
      n -= (25 * align - 10) * align - 55;
      if (ver >= 7) n -= 36;
    }
    return n;
  }
  const dataLength = (ver) => Math.floor(rawModules(ver) / 8) - ECC_LEN[ver - 1] * BLOCKS[ver - 1];

  function gfMul(x, y) {
    let z = 0;
    for (let i = 7; i >= 0; i--) {
      z = (z << 1) ^ ((z >>> 7) * 0x11d);
      z ^= ((y >>> i) & 1) * x;
    }
    return z;
  }

  function divisor(degree) {
    const out = new Array(degree).fill(0);
    out[degree - 1] = 1;
    let r = 1;
    for (let i = 0; i < degree; i++) {
      for (let j = 0; j < degree; j++) {
        out[j] = gfMul(out[j], r);
        if (j + 1 < degree) out[j] ^= out[j + 1];
      }
      r = gfMul(r, 2);
    }
    return out;
  }

  function remainder(data, div) {
    const out = div.map(() => 0);
    for (const byte of data) {
      const factor = byte ^ out.shift();
      out.push(0);
      div.forEach((c, i) => { out[i] ^= gfMul(c, factor); });
    }
    return out;
  }

  /* The data codewords of `bytes`: mode, length, content, terminator, padding. */
  function codewords(bytes, ver) {
    const bits = [];
    const put = (value, len) => { for (let i = len - 1; i >= 0; i--) bits.push((value >>> i) & 1); };
    put(4, 4);
    put(bytes.length, ver < 10 ? 8 : 16);
    for (const b of bytes) put(b, 8);
    const capacity = dataLength(ver) * 8;
    put(0, Math.min(4, capacity - bits.length));
    put(0, (8 - (bits.length % 8)) % 8);
    for (let pad = 0xec; bits.length < capacity; pad ^= 0xec ^ 0x11) put(pad, 8);
    const out = [];
    for (let i = 0; i < bits.length; i += 8) out.push(bits.slice(i, i + 8).reduce((a, b) => (a << 1) | b, 0));
    return out;
  }

  /* Split into blocks, add each block's error correction, interleave. */
  function interleave(data, ver) {
    const count = BLOCKS[ver - 1], eccLen = ECC_LEN[ver - 1];
    const total = Math.floor(rawModules(ver) / 8);
    const shortCount = count - (total % count);
    const shortLen = Math.floor(total / count);
    const div = divisor(eccLen);
    const blocks = [];
    for (let i = 0, k = 0; i < count; i++) {
      const part = data.slice(k, k + shortLen - eccLen + (i < shortCount ? 0 : 1));
      k += part.length;
      const ecc = remainder(part, div);
      if (i < shortCount) part.push(0);          // a placeholder, skipped below
      blocks.push(part.concat(ecc));
    }
    const out = [];
    for (let i = 0; i < blocks[0].length; i++) {
      blocks.forEach((b, j) => { if (i !== shortLen - eccLen || j >= shortCount) out.push(b[i]); });
    }
    return out;
  }

  function alignmentPositions(ver, size) {
    if (ver === 1) return [];
    const n = Math.floor(ver / 7) + 2;
    const step = Math.ceil((ver * 4 + 4) / (n * 2 - 2)) * 2;
    const out = [6];
    for (let pos = size - 7; out.length < n; pos -= step) out.splice(1, 0, pos);
    return out;
  }

  function penalty(m) {
    const size = m.length;
    let score = 0, dark = 0;
    const line = (at) => {
      let run = 0, color = null, text = "";
      for (let i = 0; i < size; i++) {
        const v = at(i);
        text += v ? "1" : "0";
        if (v === color) { run += 1; if (run === 5) score += 3; else if (run > 5) score += 1; }
        else { color = v; run = 1; }
      }
      for (const pattern of ["10111010000", "00001011101"]) {
        for (let i = text.indexOf(pattern); i >= 0; i = text.indexOf(pattern, i + 1)) score += 40;
      }
    };
    for (let a = 0; a < size; a++) { line((i) => m[a][i]); line((i) => m[i][a]); }
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        if (m[y][x]) dark += 1;
        if (y + 1 < size && x + 1 < size && m[y][x] === m[y][x + 1] && m[y][x] === m[y + 1][x] && m[y][x] === m[y + 1][x + 1]) score += 3;
      }
    }
    return score + Math.floor(Math.abs(dark * 20 - size * size * 10) / (size * size)) * 10;
  }

  function matrix(text) {
    const bytes = Array.from(new TextEncoder().encode(String(text)));
    let ver = 1;
    while (ver <= 15 && bytes.length + (ver < 10 ? 2 : 3) > dataLength(ver)) ver += 1;
    if (ver > 15) throw new Error("too long for a QR code");
    const size = ver * 4 + 17;
    const m = Array.from({ length: size }, () => new Array(size).fill(false));
    const fixed = Array.from({ length: size }, () => new Array(size).fill(false));
    const set = (x, y, v) => { m[y][x] = !!v; fixed[y][x] = true; };

    for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }   // timing
    for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {                     // finders + separators
      for (let dy = -4; dy <= 4; dy++) {
        for (let dx = -4; dx <= 4; dx++) {
          const d = Math.max(Math.abs(dx), Math.abs(dy)), x = cx + dx, y = cy + dy;
          if (x >= 0 && x < size && y >= 0 && y < size) set(x, y, d !== 2 && d !== 4);
        }
      }
    }
    const align = alignmentPositions(ver, size);
    const last = align.length - 1;
    align.forEach((ax, i) => align.forEach((ay, j) => {
      if ((i === 0 && j === 0) || (i === 0 && j === last) || (i === last && j === 0)) return;
      for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(ax + dx, ay + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
    }));
    if (ver >= 7) {
      let rem = ver;
      for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      const bits = (ver << 12) | rem;
      for (let i = 0; i < 18; i++) {
        const a = size - 11 + (i % 3), b = Math.floor(i / 3);
        set(a, b, (bits >>> i) & 1);
        set(b, a, (bits >>> i) & 1);
      }
    }
    const format = (mask) => {
      const data = mask;                          // level M is 00, so only the mask
      let rem = data;
      for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
      const bits = ((data << 10) | rem) ^ 0x5412;
      const bit = (i) => (bits >>> i) & 1;
      for (let i = 0; i <= 5; i++) set(8, i, bit(i));
      set(8, 7, bit(6)); set(8, 8, bit(7)); set(7, 8, bit(8));
      for (let i = 9; i < 15; i++) set(14 - i, 8, bit(i));
      for (let i = 0; i < 8; i++) set(size - 1 - i, 8, bit(i));
      for (let i = 8; i < 15; i++) set(8, size - 15 + i, bit(i));
      set(8, size - 8, 1);
    };
    format(0);                                    // reserves the places before the data goes in

    const all = interleave(codewords(bytes, ver), ver);
    let i = 0;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let v = 0; v < size; v++) {
        for (let j = 0; j < 2; j++) {
          const x = right - j;
          const y = ((right + 1) & 2) === 0 ? size - 1 - v : v;
          if (!fixed[y][x] && i < all.length * 8) {
            m[y][x] = !!((all[i >>> 3] >>> (7 - (i & 7))) & 1);
            i += 1;
          }
        }
      }
    }

    const apply = (mask) => {
      for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (!fixed[y][x] && MASKS[mask](x, y)) m[y][x] = !m[y][x];
    };
    let best = 0, bestScore = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      apply(mask);
      format(mask);
      const score = penalty(m);
      if (score < bestScore) { best = mask; bestScore = score; }
      apply(mask);                                // XOR again: undone
    }
    apply(best);
    format(best);
    return m;
  }

  function svg(text) {
    const m = matrix(text);
    const size = m.length + 8;
    const NS = "http://www.w3.org/2000/svg";
    const el = document.createElementNS(NS, "svg");
    el.setAttribute("viewBox", "0 0 " + size + " " + size);
    el.setAttribute("shape-rendering", "crispEdges");
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", "QR code of the invite link");
    const bg = document.createElementNS(NS, "rect");
    bg.setAttribute("width", size);
    bg.setAttribute("height", size);
    bg.setAttribute("fill", "#fff");
    const path = document.createElementNS(NS, "path");
    let d = "";
    m.forEach((row, y) => row.forEach((v, x) => { if (v) d += "M" + (x + 4) + " " + (y + 4) + "h1v1h-1z"; }));
    path.setAttribute("d", d);
    path.setAttribute("fill", "#000");
    el.append(bg, path);
    return el;
  }

  root.AtriQR = { matrix, svg };
})(typeof globalThis !== "undefined" ? globalThis : this);
