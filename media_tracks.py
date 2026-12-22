"""Audio and subtitle tracks of a video file, for the browser players.

Pure module: no Flask, no catalogue. It takes a file path and answers
  probe(path)                 -> what audio and subtitle tracks the file has (embedded + sidecar files)
  Extractor(cache_dir)        -> embedded subtitles pulled out once per file version, in the background
  subtitle_payload(...)       -> the bytes for one subtitle track: WebVTT for text, raw PGS (.sup) for pictures
  audio_stream_cmd(path, n, t)-> the ffmpeg command that streams audio track n from t seconds as AAC (ADTS)

Why the pieces look like this:
- Browsers cannot switch the audio track of an MKV/MP4 (Chrome has no audioTracks), and the library's
  Blu-ray remuxes carry DTS, which Chrome cannot decode at all. So the video keeps playing from its own
  file and the sound comes from a separate stream of the chosen track, transcoded to AAC from the position
  the player asks for; the player keeps it on the video's clock (web_files/js/tracks-core.js).
- Text subtitles (SRT, ASS/SSA, mov_text, WebVTT) are all extracted as ASS - ffmpeg turns every text format
  into ASS events, tags like {\\an8} included - and converted here to WebVTT that keeps what matters for
  reading: line breaks, italics/bold, top/middle/bottom placement and \\pos positions. Full ASS typesetting
  (fonts, karaoke, moving signs) is not rendered.
- PGS (Blu-ray picture subtitles) is served as the raw stream and decoded in the browser, which draws the
  bitmaps over the 2D player and onto a plane in VR. DVD (VobSub) and DVB picture subtitles are listed but
  marked unsupported.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time

FFPROBE = os.environ.get("FFPROBE", "ffprobe")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")

# Bump when what extraction writes changes: older cache entries are then made again.
EXTRACT_VERSION = 1

TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "microdvd", "subviewer",
                   "subviewer1", "sami", "realtext", "jacosub", "mpl2", "pjs", "vplayer", "stl"}
PICTURE_SUB_CODECS = {"hdmv_pgs_subtitle"}                       # decoded in the browser
UNSUPPORTED_SUB_CODECS = {"dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext", "arib_caption"}

# Audio codecs every browser the players run in decodes itself. Anything else (AC-3, E-AC-3, DTS, TrueHD,
# PCM in Matroska) only plays through the transcoded stream.
BROWSER_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac"}

SIDECAR_TEXT_EXTS = {".srt", ".ass", ".ssa", ".vtt"}
SIDECAR_PICTURE_EXTS = {".sup"}
SIDECAR_UNSUPPORTED_EXTS = {".idx", ".sub"}
SIDECAR_EXTS = SIDECAR_TEXT_EXTS | SIDECAR_PICTURE_EXTS | SIDECAR_UNSUPPORTED_EXTS

# ISO 639 names a sidecar's file name may carry (Movie.en.srt, Movie.German.forced.srt, Movie.pt-BR.srt).
LANG_ALIASES = {
    "en": "eng", "english": "eng", "de": "ger", "deu": "ger", "german": "ger", "deutsch": "ger",
    "ja": "jpn", "jp": "jpn", "japanese": "jpn", "fr": "fre", "fra": "fre", "french": "fre",
    "es": "spa", "spanish": "spa", "it": "ita", "italian": "ita", "pt": "por", "portuguese": "por",
    "ru": "rus", "russian": "rus", "zh": "chi", "zho": "chi", "chinese": "chi", "ko": "kor", "korean": "kor",
    "nl": "dut", "nld": "dut", "dutch": "dut", "pl": "pol", "polish": "pol", "sv": "swe", "swedish": "swe",
}
LANG_CODES3 = {"eng", "ger", "jpn", "fre", "spa", "ita", "por", "rus", "chi", "kor", "dut", "pol", "swe", "nor",
               "dan", "fin", "tur", "ara", "hin", "tha", "vie", "ind", "hun", "cze", "gre", "heb", "ukr", "und"}
# ffprobe reports bibliographic and terminology codes alike; one name per language keeps preferences simple.
LANG_CANON = {"deu": "ger", "fra": "fre", "zho": "chi", "nld": "dut", "ces": "cze", "ell": "gre"}
SIDECAR_FLAGS = {"forced", "sdh", "cc", "hi", "default", "signs", "full"}


def canon_lang(code):
    c = (code or "").strip().lower()
    if not c:
        return "und"
    c = LANG_ALIASES.get(c, c)
    return LANG_CANON.get(c, c)


def file_version(path):
    st = os.stat(path)
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"


def version_key(path):
    return hashlib.sha256(f"{EXTRACT_VERSION}\n{os.path.abspath(path)}\n{file_version(path)}".encode()).hexdigest()[:32]


# --------------------------------------------------------------------------------------------- probing

def _ffprobe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "ffprobe failed").strip()[-300:])
    return json.loads(r.stdout or "{}")


def _flag(stream, name):
    return bool((stream.get("disposition") or {}).get(name))


def _tags(stream):
    return {k.lower(): v for k, v in (stream.get("tags") or {}).items()}


def sidecar_files(video_path):
    """Subtitle files beside the video that belong to it: same base name plus optional language/flag parts
    ("Movie.srt", "Movie.en.forced.srt"), also inside a Subs/ or Subtitles/ folder (as Subs/<base>/*.srt
    the way many releases ship them). -> [(absolute path, name relative to the video's folder)]"""
    folder, name = os.path.split(os.path.abspath(video_path))
    base = os.path.splitext(name)[0]
    low = base.lower()
    found = []

    def scan(d, rel, any_name):
        try:
            entries = sorted(os.listdir(d), key=str.lower)
        except OSError:
            return
        for e in entries:
            stem, ext = os.path.splitext(e)
            if ext.lower() not in SIDECAR_EXTS:
                continue
            sl = stem.lower()
            if not (any_name or sl == low or sl.startswith(low + ".")):
                continue
            full = os.path.join(d, e)
            if os.path.isfile(full):
                found.append((full, (rel + "/" + e) if rel else e))

    seen = set()

    def scan(d, rel, any_name, _scan=scan):
        key = os.path.normcase(os.path.realpath(d))      # Subs/ and subs/ are one folder on Windows
        if key not in seen:
            seen.add(key)
            _scan(d, rel, any_name)

    scan(folder, "", False)
    for sub in ("Subs", "subs", "Subtitles", "subtitles"):
        d = os.path.join(folder, sub)
        if os.path.isdir(d):
            scan(d, sub, False)
            if os.path.isdir(os.path.join(d, base)):
                scan(os.path.join(d, base), sub + "/" + base, True)
    # .idx + .sub is one VobSub track: list it once, by its .idx.
    idx = {os.path.splitext(p)[0].lower() for p, _ in found if p.lower().endswith(".idx")}
    return [(p, r) for p, r in found if not (p.lower().endswith(".sub") and os.path.splitext(p)[0].lower() in idx)]


def _sidecar_meta(rel, base):
    """Language, flags and a title out of a sidecar's name: the parts after the video's base name."""
    stem = os.path.splitext(os.path.basename(rel))[0]
    rest = stem[len(base):] if stem.lower().startswith(base.lower()) else stem
    parts = [p for p in re.split(r"[._\-\s]+", rest) if p]
    lang, flags, other = "und", set(), []
    for p in parts:
        pl = p.lower()
        if pl in SIDECAR_FLAGS:
            flags.add(pl)
        elif lang == "und" and (pl in LANG_ALIASES or pl in LANG_CODES3):
            lang = canon_lang(pl)
        elif lang == "und" and re.fullmatch(r"[a-z]{2}-[a-z]{2}", pl) and pl[:2] in LANG_ALIASES:
            lang = canon_lang(pl[:2])
        elif not p.isdigit():                            # "2_English.srt": the number only orders the files
            other.append(p)
    return lang, flags, " ".join(other)


def _label(lang, title, extra=()):
    bits = [LANG_NAMES.get(lang, lang if lang != "und" else "Unknown")]
    if title:
        bits.append(title)
    bits.extend(x for x in extra if x)
    return " · ".join(bits)


LANG_NAMES = {"eng": "English", "ger": "German", "jpn": "Japanese", "fre": "French", "spa": "Spanish",
              "ita": "Italian", "por": "Portuguese", "rus": "Russian", "chi": "Chinese", "kor": "Korean",
              "dut": "Dutch", "pol": "Polish", "swe": "Swedish", "nor": "Norwegian", "dan": "Danish",
              "fin": "Finnish", "tur": "Turkish", "ara": "Arabic", "hin": "Hindi", "und": "Unknown"}


def _channels_label(n):
    return {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}.get(n or 0, f"{n} ch" if n else "")


# Telling same-language subtitle tracks apart. Blu-ray remuxes often carry two PGS tracks of one language with
# no title and no forced flag: the full dialogue and a "signs and songs" track. mkvmerge writes per-track
# statistics tags (NUMBER_OF_FRAMES, also as NUMBER_OF_FRAMES-<lang>), so the event count is known at probe
# time without reading the file: a track with at most SIGNS_RATIO of the largest one's events is the signs
# track (measured: Gate 145 vs 487, Violet Evergarden movie 10 vs 1500).
SIGNS_RATIO = 0.5
_SIGNS_WORDS = ("sign", "song", "forced", "lied", "schild")
_FULL_WORDS = ("full", "dialog", "complete", "voll")


def _event_count(tags):
    for k, v in tags.items():
        if k == "number_of_frames" or k.startswith("number_of_frames-"):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None
    return None


def _title_role(title):
    t = (title or "").lower()
    if any(w in t for w in _SIGNS_WORDS):
        return "signs"
    if any(w in t for w in _FULL_WORDS):
        return "full"
    return None


def mark_roles(subs):
    """Sets role ("full" | "signs" | None) on same-language tracks from their event counts where titles and
    flags left it open, and makes every label unique: "German · full" / "German · signs", else "German 1" /
    "German 2". A forced track keeps its "Forced" label."""
    groups = {}
    for x in subs:
        if x["kind"] != "unsupported":
            groups.setdefault(x["lang"], []).append(x)
    for group in groups.values():
        if len(group) < 2:
            continue
        counts = [x.get("events") for x in group if x.get("events")]
        top = max(counts) if counts else 0
        if top and len(counts) == len(group):
            small = [x for x in group if x["events"] <= top * SIGNS_RATIO]
            if small:
                for x in group:
                    if x["role"] is None:
                        x["role"] = "signs" if x in small else "full" if x["events"] == top else None
        for x in group:
            if x["role"] and not x["title"] and not x["forced"]:
                head, _, rest = x["label"].partition(" · ")
                x["label"] = " · ".join(b for b in (head, x["role"], rest) if b)
        seen = {}
        for x in group:
            seen.setdefault(x["label"], []).append(x)
        for same in seen.values():
            if len(same) > 1:
                for i, x in enumerate(same, 1):
                    head, sep, rest = x["label"].partition(" · ")
                    x["label"] = f"{head} {i}{sep}{rest}"
    return subs


def probe(path):
    """-> {duration, start_time, audio: [...], subtitles: [...]}. Audio entries: n (the audio ordinal, what
    the stream route takes), index (ffprobe stream index), lang, title, codec, channels, default, forced,
    native (the browser decodes it), label. Subtitle entries: id ("s<stream index>" embedded, "f:<name>"
    sidecar), lang, title, codec, kind ("text" | "picture" | "unsupported"), default, forced, source, label."""
    info = _ffprobe(path)
    fmt = info.get("format") or {}
    audio, subs = [], []
    an = 0
    for s in info.get("streams") or []:
        t = s.get("codec_type")
        tags = _tags(s)
        lang = canon_lang(tags.get("language"))
        title = (tags.get("title") or "").strip()
        codec = (s.get("codec_name") or "").lower()
        if t == "audio":
            ch = int(s.get("channels") or 0)
            audio.append({"n": an, "index": s.get("index"), "lang": lang, "title": title, "codec": codec,
                          "channels": ch, "default": _flag(s, "default"), "forced": _flag(s, "forced"),
                          "native": codec in BROWSER_AUDIO_CODECS,
                          "label": _label(lang, title, [codec.upper().replace("_", " "), _channels_label(ch)])})
            an += 1
        elif t == "subtitle":
            kind = ("text" if codec in TEXT_SUB_CODECS else "picture" if codec in PICTURE_SUB_CODECS
                    else "unsupported")
            forced = _flag(s, "forced") or "forced" in title.lower()
            subs.append({"id": f"s{s.get('index')}", "index": s.get("index"), "lang": lang, "title": title,
                         "codec": codec, "kind": kind, "default": _flag(s, "default"), "forced": forced,
                         "source": "embedded", "events": _event_count(tags), "role": _title_role(title),
                         "label": _label(lang, title, ["Forced" if forced and "forced" not in title.lower() else "",
                                                       "picture" if kind == "picture" else ""])})
    base = os.path.splitext(os.path.basename(path))[0]
    for full, rel in sidecar_files(path):
        ext = os.path.splitext(full)[1].lower()
        lang, flags, title = _sidecar_meta(rel, base)
        kind = ("text" if ext in SIDECAR_TEXT_EXTS else "picture" if ext in SIDECAR_PICTURE_EXTS
                else "unsupported")
        subs.append({"id": "f:" + rel, "index": None, "lang": lang, "title": title, "codec": ext[1:],
                     "kind": kind, "default": "default" in flags, "forced": "forced" in flags,
                     "source": "sidecar", "events": None,
                     "role": "signs" if "signs" in flags else "full" if "full" in flags else _title_role(title),
                     "label": _label(lang, title, ["Forced" if "forced" in flags else "",
                                                   "SDH" if flags & {"sdh", "cc", "hi"} else "",
                                                   "picture" if kind == "picture" else "", "file"])})
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0.0
    try:
        start = float(fmt.get("start_time") or 0)
    except ValueError:
        start = 0.0
    mark_roles(subs)
    return {"duration": duration, "start_time": start, "audio": audio, "subtitles": subs}


class ProbeCache:
    """probe() per file version, in memory: the players ask once per opened file, and a header probe of a
    multi-GB Matroska is cheap but not free."""

    def __init__(self, limit=512):
        self.limit = limit
        self.lock = threading.Lock()
        self.items = {}

    def get(self, path):
        key = (os.path.abspath(path), file_version(path))
        with self.lock:
            hit = self.items.get(key)
        if hit is not None:
            return hit
        out = probe(path)
        with self.lock:
            if len(self.items) >= self.limit:
                self.items.pop(next(iter(self.items)))
            self.items[key] = out
        return out


# ------------------------------------------------------------------------------------ text conversion

_ASS_TIME = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[.:](\d{1,3})")
_SRT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _ass_seconds(s):
    m = _ASS_TIME.match(s.strip())
    if not m:
        return None
    h, mi, se, frac = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(se) + int(frac) / (10 ** len(frac))


def _vtt_time(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _escape_vtt(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_OVERRIDE = re.compile(r"\{([^}]*)\}")
_SSA_ALIGN = {1: 1, 2: 2, 3: 3, 5: 7, 6: 8, 7: 9, 9: 4, 10: 5, 11: 6}


def _ass_text(raw, style_italic=False, style_bold=False):
    """ASS event text -> (VTT cue text with <i>/<b>, alignment or None, (x, y) or None, drawing).
    Override blocks are read for \\an/\\a, \\pos, \\move (its start), \\i, \\b and \\p (drawing mode,
    which is vector art, not text); everything else in them is dropped."""
    align = pos = None
    drawing = False
    italic, bold = style_italic, style_bold
    out = []
    open_i = open_b = False

    def set_style(i, b):
        nonlocal open_i, open_b
        if open_b and not b:
            out.append("</b>"); open_b = False
        if open_i and not i:
            out.append("</i>"); open_i = False
        if i and not open_i:
            out.append("<i>"); open_i = True
        if b and not open_b:
            out.append("<b>"); open_b = True

    pos_ = 0
    set_style(italic, bold)
    for m in _OVERRIDE.finditer(raw):
        chunk = raw[pos_:m.start()]
        if chunk and not drawing:
            out.append(_escape_vtt(chunk))
        pos_ = m.end()
        block = m.group(1)
        for tag in re.findall(r"\\([a-zA-Z]+)(\([^)]*\)|[^\\]*)", block):
            name, arg = tag[0].lower(), tag[1].strip()
            if name == "an" and arg[:1].isdigit():
                align = align or int(arg[0])
            elif name == "a" and arg.isdigit():          # legacy SSA alignment: 1-3 bottom, +4 top, +8 middle
                align = align or _SSA_ALIGN.get(int(arg))
            elif name in ("pos", "move") and arg.startswith("("):
                nums = re.findall(r"-?\d+(?:\.\d+)?", arg)
                if len(nums) >= 2 and pos is None:
                    pos = (float(nums[0]), float(nums[1]))
            elif name == "i" and arg in ("0", "1", ""):
                italic = arg == "1" if arg else style_italic
                set_style(italic, bold)
            elif name == "b" and (arg.isdigit() or arg == ""):
                bold = (arg != "0") if arg else style_bold
                set_style(italic, bold)
            elif name == "p" and arg.isdigit():
                drawing = int(arg) > 0
            elif name == "r":
                italic, bold = style_italic, style_bold
                set_style(italic, bold)
    tail = raw[pos_:]
    if tail and not drawing:
        out.append(_escape_vtt(tail))
    if open_b:
        out.append("</b>")
    if open_i:
        out.append("</i>")
    text = "".join(out)
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", "\u00a0")
    lines = [ln.strip() for ln in text.split("\n")]
    text = "\n".join(ln for ln in lines if ln and ln not in ("<i></i>", "<b></b>"))
    # A cue of tags only (an emptied sign) carries nothing to read.
    if not re.sub(r"</?[ib]>", "", text).strip():
        text = ""
    return text, align, pos, drawing


def ass_to_vtt(ass_text):
    """ASS/SSA script -> WebVTT. Cue settings carry the placement: top (\\an7-9) and middle (\\an4-6) lines
    as line:%, \\pos as line:% + position:%. Comments, empty events and drawings are left out."""
    play_x, play_y = 384.0, 288.0                        # the ASS default when a script names none
    styles, style_fmt, event_fmt = {}, None, None
    section = ""
    cues = []
    for line in ass_text.splitlines():
        line = line.lstrip("\ufeff").rstrip("\r")
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s.lower()
            continue
        key, _, val = s.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if section == "[script info]":
            if key == "playresx":
                try: play_x = float(val) or play_x
                except ValueError: pass
            elif key == "playresy":
                try: play_y = float(val) or play_y
                except ValueError: pass
        elif section in ("[v4+ styles]", "[v4 styles]", "[v4 styles+]"):
            if key == "format":
                style_fmt = [x.strip().lower() for x in val.split(",")]
            elif key == "style" and style_fmt:
                parts = val.split(",", len(style_fmt) - 1)
                st = dict(zip(style_fmt, (p.strip() for p in parts)))
                if section == "[v4 styles]":         # SSA: legacy alignment numbers
                    try:
                        st["alignment"] = str(_SSA_ALIGN.get(int(st.get("alignment") or 2), 2))
                    except ValueError:
                        pass
                styles[st.get("name", "").lower()] = st
        elif section == "[events]":
            if key == "format":
                event_fmt = [x.strip().lower() for x in val.split(",")]
            elif key == "dialogue":
                fmt_ = event_fmt or ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv",
                                     "effect", "text"]
                parts = val.split(",", len(fmt_) - 1)
                if len(parts) < len(fmt_):
                    continue
                ev = dict(zip(fmt_, parts))
                start, end = _ass_seconds(ev.get("start", "")), _ass_seconds(ev.get("end", ""))
                if start is None or end is None or end <= start:
                    continue
                st = styles.get((ev.get("style") or "").strip().lstrip("*").lower(), {})
                italic = st.get("italic", "0") not in ("0", "")
                bold = st.get("bold", "0") not in ("0", "")
                text, align, pos, drawing = _ass_text(ev.get("text", ""), italic, bold)
                if drawing and not text:
                    continue
                if not text:
                    continue
                if align is None:
                    try:
                        a = int(st.get("alignment") or 2)
                    except ValueError:
                        a = 2
                    align = a if 1 <= a <= 9 else 2
                cues.append((start, end, text, align, pos))
    cues.sort(key=lambda c: (c[0], c[1]))
    out = ["WEBVTT", ""]
    for start, end, text, align, pos in cues:
        settings = []
        h = (align - 1) % 3                              # 0 left, 1 centre, 2 right
        if pos is not None:
            x = max(0.0, min(100.0, pos[0] / play_x * 100))
            y = max(0.0, min(100.0, pos[1] / play_y * 100))
            v = 0 if align >= 7 else 1 if align >= 4 else 2   # the anchor: top, middle or bottom of the text
            settings.append(f"line:{y:.1f}%," + ("start", "center", "end")[v])
            settings.append(f"position:{x:.1f}%")
            settings.append("align:" + ("start" if h == 0 else "end" if h == 2 else "center"))
        elif align >= 7:
            settings.append("line:5%,start")
        elif align >= 4:
            settings.append("line:50%,center")
        if pos is None and h != 1:
            settings.append("align:" + ("start" if h == 0 else "end"))
            settings.append("position:" + ("5%" if h == 0 else "95%"))
        out.append(f"{_vtt_time(start)} --> {_vtt_time(end)}" + ((" " + " ".join(settings)) if settings else ""))
        out.append(text)
        out.append("")
    return "\n".join(out)


def srt_to_vtt(srt_text):
    """SRT -> WebVTT through the ASS converter, so {\\an8} and <i> in SRT files are honoured the same way."""
    events = []
    for block in re.split(r"\r?\n\s*\r?\n", srt_text.lstrip("\ufeff")):
        lines = [ln for ln in block.splitlines()]
        i = 0
        while i < len(lines) and "-->" not in lines[i]:
            i += 1
        if i >= len(lines):
            continue
        a, _, b = lines[i].partition("-->")
        ma, mb = _SRT_TIME.search(a), _SRT_TIME.search(b)
        if not ma or not mb:
            continue
        to_s = lambda m: int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / (10 ** len(m[4]))
        text = "\\N".join(lines[i + 1:]).strip()
        # SRT's HTML-ish tags -> ASS overrides; font/colour tags are dropped.
        text = re.sub(r"(?i)<i>", r"{\\i1}", text)
        text = re.sub(r"(?i)</i>", r"{\\i0}", text)
        text = re.sub(r"(?i)<b>", r"{\\b1}", text)
        text = re.sub(r"(?i)</b>", r"{\\b0}", text)
        text = re.sub(r"(?i)</?(u|font|span|c)[^>]*>", "", text)
        events.append((to_s(ma), to_s(mb), text))
    ass = ["[Script Info]", "PlayResX: 384", "PlayResY: 288", "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def t(x):
        cs = int(round(x * 100))
        h, cs = divmod(cs, 360000)
        m, cs = divmod(cs, 6000)
        s, cs = divmod(cs, 100)
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"
    for a, b, text in events:
        ass.append(f"Dialogue: 0,{t(a)},{t(b)},Default,,0,0,0,,{text}")
    return ass_to_vtt("\n".join(ass))


def read_text_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                raise UnicodeError
            return text
        except UnicodeError:
            continue
    return raw.decode("cp1252", "replace")


def text_file_to_vtt(path):
    ext = os.path.splitext(path)[1].lower()
    text = read_text_file(path)
    if ext == ".vtt":
        return text if text.lstrip().startswith("WEBVTT") else "WEBVTT\n\n" + text
    if ext in (".ass", ".ssa"):
        return ass_to_vtt(text)
    return srt_to_vtt(text)


# --------------------------------------------------------------------------------- embedded extraction

class Extractor:
    """Pulls every embedded text and PGS subtitle track of a file out in ONE ffmpeg pass (it reads the
    whole file, which for a 7 GB Blu-ray remux is the slow part), in a background thread, into
    cache_dir/<version key>/. Text tracks end up as .vtt, PGS as .sup.

    state(path, tracks) -> "done" | "running" | "failed: <why>" | "idle"; start(path, tracks) begins it."""

    def __init__(self, cache_dir, max_parallel=2):
        self.cache_dir = cache_dir
        self.lock = threading.Lock()
        self.running = {}                    # key -> started at
        self.failed = {}                     # key -> reason
        self.slots = threading.Semaphore(max_parallel)

    def folder(self, path):
        return os.path.join(self.cache_dir, version_key(path))

    def track_file(self, path, sub):
        ext = ".vtt" if sub["kind"] == "text" else ".sup"
        return os.path.join(self.folder(path), f"s{sub['index']}{ext}")

    @staticmethod
    def wanted(tracks):
        return [s for s in tracks.get("subtitles") or [] if s["source"] == "embedded" and s["kind"] in ("text", "picture")]

    def state(self, path, tracks):
        subs = self.wanted(tracks)
        if not subs:
            return "done"
        key = version_key(path)
        if all(os.path.exists(self.track_file(path, s)) for s in subs):
            return "done"
        with self.lock:
            if key in self.running:
                return "running"
            if key in self.failed:
                return "failed: " + self.failed[key]
        return "idle"

    def start(self, path, tracks):
        subs = self.wanted(tracks)
        key = version_key(path)
        with self.lock:
            if not subs or key in self.running or key in self.failed:
                return
            if all(os.path.exists(self.track_file(path, s)) for s in subs):
                return
            self.running[key] = time.time()
        threading.Thread(target=self._run, args=(path, subs, key), daemon=True, name="subs-extract").start()

    def _run(self, path, subs, key):
        try:
            with self.slots:
                self.extract(path, subs)
        except Exception as exc:            # noqa: BLE001 - a reason for the player, never a crash
            with self.lock:
                self.failed[key] = str(exc)[-300:] or exc.__class__.__name__
        finally:
            with self.lock:
                self.running.pop(key, None)

    def extract(self, path, subs):
        folder = self.folder(path)
        os.makedirs(folder, exist_ok=True)
        # -copyts: the stream's own timestamps, which are the player's clock. Without it ffmpeg shifts the output
        # by the file's start time (and a Matroska whose audio starts early has a negative one).
        cmd = [FFMPEG, "-nostdin", "-v", "error", "-y", "-copyts", "-i", path]
        parts = []
        for s in subs:
            final = self.track_file(path, s)
            if os.path.exists(final):
                continue
            if s["kind"] == "text":
                part = os.path.join(folder, f"s{s['index']}.part.ass")
                cmd += ["-map", f"0:{s['index']}", "-c:s", "ass", "-f", "ass", part]
            else:
                part = os.path.join(folder, f"s{s['index']}.part.sup")
                cmd += ["-map", f"0:{s['index']}", "-c:s", "copy", "-f", "sup", part]
            parts.append((s, part, final))
        if not parts:
            return
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3 * 3600)
        if r.returncode != 0:
            for _, part, _ in parts:
                try:
                    os.remove(part)
                except OSError:
                    pass
            raise RuntimeError((r.stderr or "ffmpeg failed").strip()[-300:])
        for s, part, final in parts:
            if s["kind"] == "text":
                vtt = ass_to_vtt(read_text_file(part))
                with open(final + ".tmp", "w", encoding="utf-8") as f:
                    f.write(vtt)
                os.replace(final + ".tmp", final)
                os.remove(part)
            else:
                if not os.path.exists(part):
                    open(part, "wb").close()          # a track without a single picture
                os.replace(part, final)
        with open(os.path.join(folder, "source.json"), "w", encoding="utf-8") as f:
            json.dump({"path": path, "version": file_version(path), "at": time.time()}, f)

    def forget_failure(self, path):
        with self.lock:
            self.failed.pop(version_key(path), None)


def sidecar_path(video_path, sub_id):
    """The sidecar file a "f:<name>" id names, only if it really is one of this video's sidecars."""
    if not sub_id.startswith("f:"):
        return None
    rel = sub_id[2:]
    for full, r in sidecar_files(video_path):
        if r == rel:
            return full
    return None


def subtitle_payload(video_path, tracks, sub_id, extractor):
    """-> ("ready", bytes, mimetype) | ("pending", state, None) | ("missing", why, None)."""
    sub = next((s for s in tracks.get("subtitles") or [] if s["id"] == sub_id), None)
    if not sub:
        return "missing", "no such subtitle track", None
    if sub["kind"] == "unsupported":
        return "missing", f"{sub['codec']} subtitles are not supported", None
    if sub["source"] == "sidecar":
        full = sidecar_path(video_path, sub_id)
        if not full:
            return "missing", "the subtitle file is gone", None
        if sub["kind"] == "picture":
            with open(full, "rb") as f:
                return "ready", f.read(), "application/octet-stream"
        return "ready", text_file_to_vtt(full).encode("utf-8"), "text/vtt; charset=utf-8"
    final = extractor.track_file(video_path, sub)
    if os.path.exists(final):
        with open(final, "rb") as f:
            data = f.read()
        return "ready", data, ("text/vtt; charset=utf-8" if sub["kind"] == "text" else "application/octet-stream")
    state = extractor.state(video_path, tracks)
    if state == "idle":
        extractor.start(video_path, tracks)
        state = "running"
    return "pending", state, None


# --------------------------------------------------------------------------------------- audio stream

def audio_stream_cmd(path, n, start=0.0, bitrate="192k"):
    """ffmpeg command: audio track n (the audio ordinal) from `start` seconds, downmixed to stereo and
    encoded as AAC in ADTS on stdout - a format every browser plays progressively. Input seeking keeps it
    quick on long files; with transcoding ffmpeg decodes from the seek point and drops what lies before
    `start`, so the first sample really is `start`."""
    cmd = [FFMPEG, "-nostdin", "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path, "-map", f"0:a:{int(n)}", "-vn", "-sn", "-dn", "-ac", "2", "-c:a", "aac",
            "-b:a", bitrate, "-f", "adts", "pipe:1"]
    return cmd


def stream_process(cmd, chunk=1 << 15):
    """Runs cmd and yields its stdout; the process is killed when the consumer stops (the browser seeks,
    switches track, closes the player)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            data = proc.stdout.read(chunk)
            if not data:
                break
            yield data
    finally:
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()


# --------------------------------------------------------------------------------------- preferences

PREF_KEY = "tracks"
DEFAULT_TRACK_PREFS = {"audio_lang": None, "sub_lang": None, "subs_on": False}
_LANG_RE = re.compile(r"^[a-z]{2,3}$")


def clean_track_prefs(data):
    """Validated updates to the viewer's track preferences, or raises ValueError. audio_lang / sub_lang:
    a 2-3 letter language code or null (no preference); subs_on: bool."""
    out = {}
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    for k in ("audio_lang", "sub_lang"):
        if k in data:
            v = data[k]
            if v is None or v == "":
                out[k] = None
            elif isinstance(v, str) and _LANG_RE.match(v.strip().lower()):
                out[k] = canon_lang(v)
            else:
                raise ValueError(f"{k} must be a language code or null")
    if "subs_on" in data:
        if not isinstance(data["subs_on"], bool):
            raise ValueError("subs_on must be true or false")
        out["subs_on"] = data["subs_on"]
    if not out:
        raise ValueError("nothing to set")
    return out


def merged_prefs(stored):
    out = dict(DEFAULT_TRACK_PREFS)
    if isinstance(stored, dict):
        out.update({k: stored[k] for k in DEFAULT_TRACK_PREFS if k in stored})
    return out
