/*
 * The music follows the drive. The phone app calls window.AtriDrive.setStep(1..4)
 * while its Drive mode runs, and setStep(null) when it stops; in a browser nothing
 * calls it and nothing changes.
 *
 * Every song gets an energy 1..4: a value for its style, plus how dense it is
 * mastered (peak-to-loudness), half smoothed over its neighbours on the genre
 * map. The library's own distribution is cut into the four steps (15/45/75 %).
 *
 * window.AtriDrive.play() starts a radio from a song picked for the mood (the
 * app's button, and switching Drive mode on).
 *
 * Only what the player picked by itself is steered: a radio, autoplay, and a
 * shuffled list. A list played in order and songs put in the queue by hand stay
 * as they are. A calmer mood applies from the next song; a more energetic one
 * cuts over at once (the app raises its mood only after some 8 s of evidence).
 */
(function () {
  'use strict';

  const STYLE = {
    'ambient': 1.0, 'new age': 1.0, 'dark ambient': 1.0, 'neofolk': 1.3, 'folk': 1.5, 'nordic': 1.5, 'medieval': 1.5,
    'downtempo': 1.5, 'vaporwave': 1.5, 'soundtrack': 2.0, 'score': 2.0, 'chillwave': 2.0, 'deep house': 2.0,
    'tropical house': 2.2, 'cloud rap': 2.2, 'experimental': 2.3, 'synthwave': 2.5, 'synth-pop': 2.5, 'glitch': 2.5,
    'reggaeton': 2.6, 'dance-pop': 2.7, 'house': 2.8, 'progressive house': 2.8, 'k-pop': 2.8, 'trap': 2.8, 'electro': 2.8,
    'grime': 3.0, 'alternative rock': 3.0, 'symphonic rock': 3.0, 'techno': 3.2, 'halftime': 3.2, 'big beat': 3.2,
    'electro house': 3.3, 'bassline': 3.3, 'trance': 3.3, 'industrial': 3.3, 'dubstep': 3.4, 'tech trance': 3.5,
    'hands up': 3.5, 'psy-trance': 3.6, 'heavy metal': 3.6, 'drum n bass': 3.7, 'metalcore': 3.8, 'hardstyle': 3.9,
    'happy hardcore': 3.9, 'hardcore': 4.0,
  };
  const DEFAULT_STYLE = 2.5;
  const NEIGHBOURS = 10;
  const SHARES = [0.15, 0.45, 0.75];
  const TOP = 5;          // weighted choice among this many best fits
  const POOL = 200;       // how far a radio is searched for a fitting song
  const NEAR = 30;        // play() picks among this many fitting songs next to what was heard

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  function ownEnergy(s) {
    const style = String(s.genre || '').split('---').pop().toLowerCase();
    const plr = s.level ? -s.level[1] : 10;
    return (STYLE[style] ?? DEFAULT_STYLE) + 0.6 * clamp((10 - plr) / 3, -1, 1);
  }

  // { energy: Float64Array, step: Uint8Array } for one library.
  function rate(songs) {
    const own = songs.map(ownEnergy);
    const placed = songs.map((s, i) => i).filter((i) => songs[i].p3);
    const energy = Float64Array.from(own);
    for (const i of placed) {
      const [x, y, z] = songs[i].p3;
      const near = [];          // [distance, song], nearest first
      for (const j of placed) {
        if (j === i) continue;
        const p = songs[j].p3;
        const d = (p[0] - x) ** 2 + (p[1] - y) ** 2 + (p[2] - z) ** 2;
        if (near.length === NEIGHBOURS && d >= near[NEIGHBOURS - 1][0]) continue;
        let at = near.length;
        while (at && near[at - 1][0] > d) at -= 1;
        near.splice(at, 0, [d, j]);
        if (near.length > NEIGHBOURS) near.pop();
      }
      if (near.length) {
        const mean = near.reduce((sum, n) => sum + own[n[1]], 0) / near.length;
        energy[i] = clamp(0.5 * own[i] + 0.5 * mean, 1, 4);
      }
    }
    const sorted = Array.from(energy).sort((a, b) => a - b);
    const borders = SHARES.map((q) => sorted[Math.floor(q * (sorted.length - 1))]);
    const step = Uint8Array.from(energy, (e) => 1 + borders.filter((b) => e > b).length);
    return { energy, step };
  }

  // A song of `pool` for the wanted step: an exact one if there is one, else the
  // nearest step (never more than one away); weighted random among the first few.
  function choose(pool, step, wanted, avoid, random = Math.random) {
    for (const off of [0, 1]) {
      let fit = pool.filter((i) => Math.abs(step[i] - wanted) === off);
      const other = fit.filter((i) => !avoid(i));
      if (other.length) fit = other;
      if (!fit.length) continue;
      const top = fit.slice(0, TOP);      // the pool comes nearest first
      let r = random() * top.reduce((sum, _, n) => sum + (TOP - n), 0);
      for (let n = 0; n < top.length; n++) { r -= TOP - n; if (r <= 0) return top[n]; }
      return top[top.length - 1];
    }
    return undefined;
  }

  // The song a drive radio starts from: of the wanted step, not heard lately,
  // near `anchor` on the genre map so that it stays with the listener's taste.
  function opener(songs, step, wanted, anchor, heard, random = Math.random) {
    const placed = songs.map((s, i) => i).filter((i) => songs[i].p3);
    for (const off of [0, 1]) {
      const fit = placed.filter((i) => Math.abs(step[i] - wanted) === off);
      let pool = fit.filter((i) => !heard.has(i));
      if (!pool.length) pool = fit;
      if (!pool.length) continue;
      const at = anchor >= 0 && songs[anchor] && songs[anchor].p3;
      if (at) {
        const d = (i) => songs[i].p3.reduce((sum, v, n) => sum + (v - at[n]) ** 2, 0);
        pool = pool.sort((a, b) => d(a) - d(b)).slice(0, NEAR);
      }
      return pool[Math.floor(random() * pool.length)];
    }
    return undefined;
  }

  let wanted = null;
  let player = null;
  let rated = null;       // { songs, ...rate(songs) }

  function ratings() {
    const songs = player.songs();
    if (!rated || rated.songs !== songs) rated = { songs, ...rate(songs) };
    return rated;
  }

  // Put a fitting song right after the one playing. True when the queue changed.
  function arrange() {
    if (!wanted || !player || !player.songs().length) return false;
    const Q = player.queue();
    if (!Q || Q.pos < 0 || Q.repeat === 'one') return false;
    const next = Q.pos + 1;
    if (player.pinned(Q.items[next])) return false;
    const radio = Q.radio && (Q.autoStart < 0 || next >= Q.autoStart);
    if (!radio && !(Q.shuffle && next < Q.items.length)) return false;
    const { step } = ratings();
    if (step[Q.items[next]] === wanted) return false;
    const playing = player.songs()[Q.items[Q.pos]];
    const sameArtist = (i) => player.songs()[i].artist === playing.artist;
    // A shuffled list is reordered within itself: autoplay's songs stay behind it.
    const end = !radio && Q.autoStart >= next ? Q.autoStart : Q.items.length;
    const rest = Q.items.slice(next, end).filter((i) => !player.pinned(i));
    const pool = radio ? [...rest, ...player.more(POOL)] : rest;
    const pick = choose(pool, step, wanted, sameArtist);
    if (pick === undefined || pick === Q.items[next]) return false;
    if (step[Q.items[next]] !== undefined && Math.abs(step[pick] - wanted) >= Math.abs(step[Q.items[next]] - wanted)) return false;
    const at = Q.items.indexOf(pick, next);
    if (at >= 0) Q.items.splice(at, 1);
    Q.items.splice(next, 0, pick);
    return true;
  }

  // The mood went up: leave a calmer song now instead of at its end. Never for a
  // paused player, a song picked or queued by hand, or a list before its autoplay.
  function stepUp() {
    const Q = player && player.queue();
    if (!Q || Q.pos < 0 || !player.playing()) return;
    const now = Q.items[Q.pos];
    const next = Q.items[Q.pos + 1];
    if (next === undefined || player.byHand() || player.pinned(next)) return;
    const steered = (Q.radio && (Q.autoStart < 0 || Q.pos >= Q.autoStart)) || Q.shuffle;
    if (!steered || Q.repeat === 'one') return;
    const { step } = ratings();
    if (step[now] < wanted && step[next] > step[now]) player.skip();
  }

  window.AtriDrive = {
    attach(p) { player = p; },
    arrange,
    setStep(step) {
      const s = step >= 1 && step <= 4 ? Math.round(step) : null;
      if (s === wanted) return;
      const up = s !== null && s > (wanted || 2);      // no mood yet counts as town, as in play()
      wanted = s;
      if (arrange()) player.changed();
      if (up) stepUp();
    },
    // False when there is nothing to start from (library not loaded, or in a room).
    play() {
      if (!player || !player.songs().length || !player.queue()) return false;
      const songs = player.songs();
      const recent = player.recent();
      const playing = player.current();
      const heard = new Set(playing >= 0 ? [...recent, playing] : recent);
      const anchor = playing >= 0 ? playing : (recent.length ? recent[recent.length - 1] : -1);
      // Not moving yet: town music.
      const pick = opener(songs, ratings().step, wanted || 2, anchor, heard);
      if (pick === undefined) return false;
      player.start(pick);
      return true;
    },
    state: () => ({ wanted, step: player && rated ? (i) => rated.step[i] : null }),
    rate, choose, opener,
  };
})();
