"""Beat Saber level generator: a synthetic 4-on-the-floor track through beatsaber_gen.generate(), then the
JSON/timing validation, and deliberately broken levels to prove the validator catches them.
Needs ffmpeg/ffprobe on PATH plus librosa, numpy and soundfile (a local venv is enough).

  python beatsaber_gen_check.py [server.py]
"""
import json
import os
import shutil
import sys
import tempfile

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(BASE, "server.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_part  # noqa: E402
try:
    import numpy as np
    import soundfile
    bg = module_part.files_of(SERVER, "music")("beatsaber_gen")
except ImportError as e:
    print("skip: %s" % e)
    sys.exit(0)

fails = 0


def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    fails += 0 if cond else 1


def track(path, bpm=124.0, seconds=80, lead=0.23, sr=44100):
    """Kick on every beat, hat on every off-beat, `lead` seconds of silence first."""
    y = np.zeros(int(seconds * sr), dtype="float32")
    period = 60.0 / bpm
    rng = np.random.default_rng(3)
    for k in range(int((seconds - lead) / period / 0.5)):
        t = lead + k * period / 2
        if 24 <= t < 34 or 44 <= t < 52 or 60 <= t < 72:    # silent breakdowns, and a pad with no onsets
            continue
        i = int(t * sr)
        n = int(0.09 * sr) if k % 2 == 0 else int(0.03 * sr)
        if i + n >= len(y):
            break
        x = np.arange(n) / sr
        body = (np.sin(2 * np.pi * 60 * x) * np.exp(-x * 40) if k % 2 == 0
                else rng.standard_normal(n) * np.exp(-x * 150) * 0.4)
        y[i:i + n] += body.astype("float32")
    a, b = int(60 * sr), int(72 * sr)
    pad = np.arange(b - a) / sr
    y[a:b] += (0.3 * np.sin(2 * np.pi * 220 * pad) * np.minimum(1, pad * 4)).astype("float32")   # audible, no onsets
    soundfile.write(path, y * 0.8, sr)


def structured_track(path, bpm=124.0, sr=44100):
    """quiet (soft kicks) / build-up (loud snare roll, no bass) / drop (kick + hats + sustained bass) / quiet,
    8 bars each. The build-up has far more onsets than the drop's kicks but less energy."""
    period = 60.0 / bpm
    bar = 4 * period
    lead = 0.1
    total = lead + 4 * 8 * bar
    y = np.zeros(int(total * sr), dtype="float32")
    rng = np.random.default_rng(5)

    def add(t, x):
        i = int(t * sr)
        if i + len(x) < len(y):
            y[i:i + len(x)] += x.astype("float32")

    def kick(amp):
        x = np.arange(int(0.09 * sr)) / sr
        return amp * np.sin(2 * np.pi * 60 * x) * np.exp(-x * 40)

    def snare(amp):
        x = np.arange(int(0.04 * sr)) / sr
        return amp * rng.standard_normal(len(x)) * np.exp(-x * 90)
    for k in range(8 * 4):                                   # beats of the quiet intro
        add(lead + k * period, kick(0.15))
    t0 = lead + 8 * bar
    for k in range(8 * 16):                                  # build-up: 16ths
        add(t0 + k * period / 4, snare(0.35 + 0.4 * k / 128))
    t1 = lead + 16 * bar
    for k in range(8 * 4):                                   # drop
        add(t1 + k * period, kick(1.0))
        add(t1 + k * period + period / 2, snare(0.25))
    x = np.arange(int(8 * bar * sr)) / sr
    y[int(t1 * sr):int(t1 * sr) + len(x)] += (0.5 * np.sin(2 * np.pi * 55 * x)).astype("float32")[:len(y) - int(t1 * sr)]
    t2 = lead + 24 * bar
    for k in range(8 * 4):                                   # quiet outro
        add(t2 + k * period, kick(0.15))
    soundfile.write(path, y * 0.8, sr)
    return {"quiet": lead + 4 * bar, "build": t0 + 4 * bar, "drop": t1 + 4 * bar, "outro": t2 + 4 * bar}


def spearman(a, b):
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1])


def nps_at(st, diff, t):
    for i, s in enumerate(st["sections"]):
        if s["t0"] <= t < s["t1"]:
            return st["section_nps"][diff][i], s["e"]
    return 0.0, 0.0


def stab_track(path, bpm=124.0, bars=24, sr=44100, varied=False):
    """Quarter-note kicks plus a loud chord stab on beat 1 and on the 'and' of 2 of every bar (the same stab
    each time, so it is a repeated accent and a bar-periodic figure). varied=True: each hit has its own
    own sound, all on the beat (no accent pair, no motif, nothing syncopated)."""
    period = 60.0 / bpm
    y = np.zeros(int((0.1 + bars * 4 * period) * sr), dtype="float32")
    rng = np.random.default_rng(11)

    def add(t, x):
        i = int(t * sr)
        if i + len(x) < len(y):
            y[i:i + len(x)] += x.astype("float32")
    n = int(0.12 * sr)
    x = np.arange(n) / sr
    for bar in range(bars):
        t0 = 0.1 + bar * 4 * period
        if varied:
            for k, f in enumerate((300, 1500, 3500, 700)):          # four different sounds, same bar after bar
                add(t0 + k * period, 0.8 * np.sin(2 * np.pi * f * x) * np.exp(-x * 30))
            continue
        for k in range(4):
            add(t0 + k * period, 0.35 * np.sin(2 * np.pi * 60 * x) * np.exp(-x * 40))
        stab = sum(np.sin(2 * np.pi * f * x) for f in (330, 415, 495, 660)) * np.exp(-x * 25) * 0.4
        add(t0, stab)
        add(t0 + 1.5 * period, stab)
    soundfile.write(path, y * 0.8, sr)


def same_direction_pairs(notes, bpm, max_beats=2.0):
    """(previous beat, beat) of every hand's consecutive notes with the identical cut direction."""
    out = []
    for hand in (0, 1):
        seq = [n for n in notes if n["c"] == hand]
        for a, b in zip(seq, seq[1:]):
            if a["d"] == b["d"] != 8 and 0 < b["b"] - a["b"] <= max_beats + 1e-9:       # a dot has no direction
                out.append((round(a["b"], 3), round(b["b"], 3)))
    return out


def check_repeats(label, folder, st):
    """Every same-direction repeat in the JSON is one the generator logged with a trigger, and has enough
    time to reset; Easy and Normal have none."""
    for d, rule in (("Easy", None), ("Normal", None), ("Hard", bg.REPEATS["Hard"]), ("Expert", bg.REPEATS["Expert"]),
                    ("ExpertPlus", bg.REPEATS["ExpertPlus"])):
        notes = json.load(open(os.path.join(folder, d + ".dat")))["colorNotes"]
        pairs = same_direction_pairs(notes, st["bpm"])
        logged = {(round(a, 3), round(b, 3)) for a, b, _ in st["repeat_log"][d]}
        if rule is None:
            check("%s %s: comfortable, no same-direction repeats (%d)" % (label, d, len(pairs)), not pairs)
            continue
        need = rule["reset_s"] * st["bpm"] / 60.0
        check("%s %s: every same-direction repeat is a logged trigger (%d repeats)" % (label, d, len(pairs)),
              set(pairs) == logged)
        check("%s %s: every repeat has the reset time (>= %.2f beats)" % (label, d, need),
              all(b - a >= need - 1e-6 for a, b in pairs))
        check("%s %s: at most %d repeats in a row per hand" % (label, d, rule["run"]), max_run(notes) <= rule["run"])


def max_run(notes):
    best = 0
    for hand in (0, 1):
        seq = [n for n in notes if n["c"] == hand]
        run = 0
        for a, b in zip(seq, seq[1:]):
            run = run + 1 if a["d"] == b["d"] != 8 and 0 < b["b"] - a["b"] <= 2.0 + 1e-9 else 0
            best = max(best, run)
    return best


def tempo_track(path, plan, sr=44100):
    """plan = [(seconds, bpm at start, bpm at end)]: kicks (a snare on every second one) following the
    tempo, abrupt where a segment starts at another bpm, a ramp where start and end differ. -> kick times."""
    t, kicks = 0.3, []
    for sec, b0, b1 in plan:
        t0 = t
        while t < t0 + sec:
            kicks.append(t)
            t += 60.0 / (b0 + (b1 - b0) * (t - t0) / sec)
    y = np.zeros(int((t + 1.0) * sr), dtype="float32")
    x = np.arange(int(0.09 * sr)) / sr
    kick = np.sin(2 * np.pi * 60 * x) * np.exp(-x * 40)
    snare = np.random.default_rng(2).standard_normal(len(x)) * np.exp(-x * 60) * 0.3
    for i, tk in enumerate(kicks):
        j = int(tk * sr)
        y[j:j + len(x)] += (kick + (snare if i % 2 else 0)).astype("float32")
    soundfile.write(path, y * 0.8, sr)
    return np.array(kicks)


work = tempfile.mkdtemp(prefix="bsgen_check_")
try:
    src = os.path.join(work, "click.wav")
    track(src)
    folder, st = bg.generate(src, work, "ogg", name="click-ogg", title="Click", artist="Test")
    check("tempo found within 1 bpm of 124 (got %.2f)" % st["bpm"], abs(st["bpm"] - 124.0) < 1.0)
    check("first beat found near the 0.23 s lead-in (got %.3f)" % st["phase"], abs(st["phase"] - 0.23) < 0.05
          or abs(st["phase"] - 0.23 + 60.0 / 124.0) < 0.05)
    check("every difficulty has notes", all(n > 20 for n in st["notes"].values()))
    check("density rises with the difficulty", list(st["notes"].values()) == sorted(st["notes"].values()))
    cap = {d[0]: d[10] for d in bg.DIFFICULTIES}
    for name_, g in st["gaps"].items():
        check("%s: no unexplained note-free stretch over %.1f beats (longest %.2f, %d explained)"
              % (name_, cap[name_], g["longest"], len(g["long"])), g["unexplained"] == 0)
    check("the quiet stretch got filler notes on Hard and up", all(st["filled"][k] > 0 for k in ("Hard", "Expert", "ExpertPlus")))
    check("generated level validates", bg.validate_level(folder) == [])
    check("default layout is nested atrihord/<name>", folder == os.path.join(work, "atrihord", "click-ogg"))
    flatf, _ = bg.generate(src, work, "ogg", name="click-flat", flat=True)
    check("flat option writes atrihord-<name>", flatf == os.path.join(work, "atrihord-click-flat") and bg.validate_level(flatf) == [])
    check("level folder has the expected files", sorted(os.listdir(folder)) == sorted(
        ["BPMInfo.dat", "Easy.dat", "Expert.dat", "ExpertPlus.dat", "Hard.dat", "Info.dat", "Normal.dat",
         "cover.png", "song.ogg"]))
    expert = json.load(open(os.path.join(folder, "Expert.dat")))
    beats = [n["b"] for n in expert["colorNotes"]]
    check("note times sit on the 1/4 beat grid", all(abs(b * 4 - round(b * 4)) < 1e-3 for b in beats))
    check("hands alternate", len({n["c"] for n in expert["colorNotes"]}) == 2)
    easy = json.load(open(os.path.join(folder, "Easy.dat")))
    check("Easy has no walls and no bombs", easy["obstacles"] == [] and easy["bombNotes"] == [])
    hard = json.load(open(os.path.join(folder, "ExpertPlus.dat")))
    check("walls and bombs are present on the top difficulty (%d walls, %d bombs)"
          % (len(hard["obstacles"]), len(hard["bombNotes"])), len(hard["obstacles"]) >= 1 and len(hard["bombNotes"]) >= 1)
    check("wall/bomb counts rise with the difficulty", st["walls"]["Normal"] <= st["walls"]["ExpertPlus"]
          and st["bombs"]["Normal"] <= st["bombs"]["ExpertPlus"])
    wavfolder, _ = bg.generate(src, work, "wav", name="click-wav")
    check("wav level validates and holds song.wav", bg.validate_level(wavfolder) == []
          and os.path.isfile(os.path.join(wavfolder, "song.wav")))

    st_by_bpm = {}
    # --- energy-following density -------------------------------------------------
    for bpm_ in (100.0, 150.0):
        s2 = os.path.join(work, "structured%d.wav" % bpm_)
        marks = structured_track(s2, bpm=bpm_)
        f2, st2 = bg.generate(s2, work, "ogg", name="structured-%d" % bpm_)
        check("structured %d bpm: tempo found (%.1f)" % (bpm_, st2["bpm"]), abs(st2["bpm"] - bpm_) < 2.0 or abs(st2["bpm"] - 2 * bpm_) < 2.0)
        check("structured %d bpm: several sections found (%d)" % (bpm_, len(st2["sections"])), len(st2["sections"]) >= 3)
        check("structured %d bpm: validates" % bpm_, bg.validate_level(f2) == [])
        if bpm_ == 150.0:
            for d in ("Hard", "Expert", "ExpertPlus"):
                quiet, e_q = nps_at(st2, d, marks["quiet"])
                build, e_b = nps_at(st2, d, marks["build"])
                drop, e_d = nps_at(st2, d, marks["drop"])
                check("%s: the drop is at least as dense as the build-up (%.1f vs %.1f n/s) and the quiet part is sparser (%.1f)"
                      % (d, drop, build, quiet), drop >= build - 0.05 and quiet < drop * 0.7)
                check("%s: the drop has more energy than the build-up and the quiet part (%.2f, %.2f, %.2f)" % (d, e_d, e_b, e_q),
                      e_d > e_b and e_d > e_q)
            en = [x["e"] for x in st2["sections"]]
            for d in ("Expert", "ExpertPlus"):
                r = spearman(en, st2["section_nps"][d])
                check("%s: section density rank follows energy rank (rho %.2f)" % (d, r), r >= 0.6)
        st_by_bpm[bpm_] = st2
    for d in ("Easy", "Normal", "Hard", "Expert", "ExpertPlus"):
        slow, fast = st_by_bpm[100.0]["notes"][d] / st_by_bpm[100.0]["duration"], st_by_bpm[150.0]["notes"][d] / st_by_bpm[150.0]["duration"]
        check("%s: the 100 bpm version is sparser than the 150 bpm one (%.1f < %.1f n/s)" % (d, slow, fast), slow < fast)

    # --- calm sections stay calm (numbers) -----------------------------------------
    st150 = st_by_bpm[150.0]
    f150 = os.path.join(work, "atrihord", "structured-150")
    en150 = [x["e"] for x in st150["sections"]]
    calm = [x for x in st150["sections"] if x["e"] < bg.GATE["repeat"]]
    loud = [x for x in st150["sections"] if x["e"] >= 0.6]
    check("structured 150: has calm sections (%d) and loud ones (%d)" % (len(calm), len(loud)), calm and loud)
    for d in ("Easy", "Normal", "Hard", "Expert", "ExpertPlus"):
        notes = sorted(json.load(open(os.path.join(f150, d + ".dat")))["colorNotes"], key=lambda n: n["b"])
        spb = 60.0 / st150["bpm"]

        def density(secs):
            n = sum(1 for x in notes for s_ in secs if s_["b0"] <= x["b"] < s_["b1"])
            return n / max(sum((s_["b1"] - s_["b0"]) * spb for s_ in secs), 1e-9)
        dc, dl = density(calm), density(loud)
        check("%s: calm sections average %.2f n/s, at most half of the loud ones (%.2f)" % (d, dc, dl), dc <= 0.5 * dl)
        if d in ("Hard", "Expert", "ExpertPlus"):
            inside = [x for x in notes if any(s_["b0"] <= x["b"] < s_["b1"] for s_ in calm)]
            beats_ = [x["b"] for x in inside]
            doubles = len(beats_) - len(set(beats_))
            quick = sum(1 for a_, b_ in zip(beats_, beats_[1:]) if 0 < b_ - a_ < 0.45)
            dots = sum(1 for x in inside if x["d"] == 8)
            check("%s: calm sections hold no doubles, streams or dot notes (%d, %d, %d)" % (d, doubles, quick, dots),
                  doubles == 0 and quick == 0 and dots == 0)

    # --- same-direction repeats come from the music ------------------------------
    check_repeats("click", folder, st)
    for label, varied in (("stab track", False), ("varied on-beat track", True)):
        s3 = os.path.join(work, "stab%d.wav" % varied)
        stab_track(s3, varied=varied)
        f3, st3 = bg.generate(s3, work, "ogg", name="stab-%d" % varied)
        check_repeats(label, f3, st3)
        total = sum(sum(v.values()) for v in st3["repeats"].values())
        if varied:
            check("%s: nothing repeats when no hit repeats (%d)" % (label, total), total == 0)
        else:
            check("%s: the repeated accent / figure produces same-direction repeats on Hard and up (%s)"
                  % (label, {k: sum(v.values()) for k, v in st3["repeats"].items()}),
                  all(sum(st3["repeats"][d].values()) > 0 for d in ("Expert", "ExpertPlus")))
            check("%s: Easy and Normal stay comfortable" % label, sum(st3["repeats"]["Easy"].values()) == 0
                  and sum(st3["repeats"]["Normal"].values()) == 0)

    # --- tempo changes ------------------------------------------------------------
    plan = [(24, 100, 100), (24, 130, 130), (24, 130, 160)]
    s4 = os.path.join(work, "tempo.wav")
    kicks = tempo_track(s4, plan)
    f4, st4 = bg.generate(s4, work, "ogg", name="tempo-change")
    regs = st4["tempo_regions"]
    check("tempo change: several tempo regions found (%d)" % len(regs), len(regs) >= 3)
    check("tempo change: slowest region near 100 bpm and fastest near 150+ (%.0f .. %.0f)"
          % (min(r[2] for r in regs), max(r[2] for r in regs)),
          min(r[2] for r in regs) < 108 and max(r[2] for r in regs) > 145)
    check("tempo change: level validates (BPMInfo regions contiguous, bpmEvents match)", bg.validate_level(f4) == [])
    bpmi = json.load(open(os.path.join(f4, "BPMInfo.dat")))
    check("tempo change: BPMInfo has %d regions and bpmEvents the same number" % len(bpmi["_regions"]),
          len(bpmi["_regions"]) == len(regs) and len(json.load(open(os.path.join(f4, "Expert.dat")))["bpmEvents"]) == len(regs))
    # notes must sit on the beat across the changes: convert the written beats back to seconds with the written
    # tempo events and compare with the kicks of the synthetic track (shifted by the trim)
    ev = json.load(open(os.path.join(f4, "Expert.dat")))["bpmEvents"]
    notes = json.load(open(os.path.join(f4, "Expert.dat")))["colorNotes"]

    def secs(beat):
        t, last_b, last_m = 0.0, 0.0, ev[0]["m"]
        for e in ev[1:]:
            if e["b"] >= beat:
                break
            t += (e["b"] - last_b) * 60.0 / last_m
            last_b, last_m = e["b"], e["m"]
        return t + (beat - last_b) * 60.0 / last_m
    trim = st4["phase"]
    err = [min(abs(secs(n["b"]) + trim - k) for k in kicks) for n in notes]
    check("tempo change: %.0f%% of the Expert notes are within 40 ms of a kick, median %.0f ms"
          % (100 * np.mean(np.array(err) < 0.04), 1000 * float(np.median(err))), np.mean(np.array(err) < 0.04) > 0.8)
    check("a constant-tempo track still gets one tempo region", len(st["tempo_regions"]) == 1)

    def broken(mutate):
        d = os.path.join(work, "broken")
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(folder, d)
        mutate(d)
        return bg.validate_level(d)

    def edit(name, fn):
        def inner(d):
            p = os.path.join(d, name)
            data = json.load(open(p))
            fn(data)
            json.dump(data, open(p, "w"))
        return inner
    check("validator: note after the song end", broken(edit("Hard.dat", lambda x: x["colorNotes"].append(
        {"b": 99999.0, "x": 0, "y": 0, "a": 0, "c": 0, "d": 1}))) != [])
    check("validator: wall over a note", broken(edit("ExpertPlus.dat", lambda x: x["obstacles"].append(
        {"b": x["colorNotes"][10]["b"], "x": 0, "y": 2, "d": 2.0, "w": 4, "h": 3}))) != [])
    check("validator: wall that cannot be dodged", broken(edit("ExpertPlus.dat", lambda x: x["obstacles"].__setitem__(
        0, dict(x["obstacles"][0], x=1, y=0, w=2, h=5)))) != [])
    check("validator: absurd wall duration", broken(edit("ExpertPlus.dat", lambda x: x["obstacles"].__setitem__(
        0, dict(x["obstacles"][0], d=50.0)))) != [])
    check("validator: bomb on a note", broken(edit("ExpertPlus.dat", lambda x: x["bombNotes"].append(
        {"b": x["colorNotes"][10]["b"], "x": x["colorNotes"][10]["x"], "y": x["colorNotes"][10]["y"]}))) != [])
    check("validator: bomb next to a note", broken(edit("Hard.dat", lambda x: x["bombNotes"].append(
        {"b": x["colorNotes"][10]["b"] + 0.25, "x": x["colorNotes"][10]["x"], "y": 2}))) != [])
    def two_notes(x):
        x["colorNotes"] = [{"b": 20.0, "x": 0, "y": 0, "a": 0, "c": 0, "d": 1}, {"b": 20.5, "x": 0, "y": 0, "a": 0, "c": 0, "d": 1},
                           {"b": 24.0, "x": 3, "y": 2, "a": 0, "c": 1, "d": 0}]
        x["bombNotes"], x["obstacles"] = [], []
    check("validator: same-hand same-direction cut too fast", broken(edit("ExpertPlus.dat", two_notes)) != [])

    def eye_bomb(x):
        two_notes(x)
        x["colorNotes"][1]["d"] = 0
        x["bombNotes"] = [{"b": 23.0, "x": 1, "y": 1}]
    check("validator: bomb at eye level in a middle lane before a note", broken(edit("ExpertPlus.dat", eye_bomb)) != [])

    def path_bomb(x):
        two_notes(x)
        x["colorNotes"][1]["d"] = 0
        x["colorNotes"][1].update(x=3, y=2, b=24.0)
        x["colorNotes"][2].update(b=30.0, c=1)
        x["bombNotes"] = [{"b": 22.0, "x": 2, "y": 1}]
    check("validator: bomb on the path between two notes of one hand", broken(edit("ExpertPlus.dat", path_bomb)) != [])
    check("validator: bad lane", broken(edit("Easy.dat", lambda x: x["colorNotes"][0].update(x=9))) != [])
    check("validator: BPMInfo sample count not matching", broken(edit("BPMInfo.dat", lambda x: x["_regions"][0].update(
        _endSampleIndex=5))) != [])
    check("validator: missing audio", broken(lambda d: os.remove(os.path.join(d, "song.ogg"))) != [])
    check("validator: wrong Info version", broken(edit("Info.dat", lambda x: x.update(_version="9"))) != [])
finally:
    shutil.rmtree(work, ignore_errors=True)
print("%d failed" % fails)
sys.exit(1 if fails else 0)
