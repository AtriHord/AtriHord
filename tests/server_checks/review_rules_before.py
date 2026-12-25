"""The review rules as they were in code before they became data (modules/review/server/media_review.py at commit 9ddc4f5):
judge() and what it needs, word for word, the reasoning beside the tag lists left out (builtin_rules.py has it).

review_check.py holds the built-in rules against it: on a server where nobody used the rule designer they have to say
exactly what this says. Not to be changed with the rules: when a built-in rule is changed on purpose, take its files out
of the comparison there.
"""

PHOTO_MARKERS = {
    "realistic": 1.0,
    "photo_background": 0.9,
    "lips": 0.7,
    "depth_of_field": 0.5,
}

DRAWN_MARKERS = {
    "comic": 0.8,
    "monochrome": 0.6,
    "sketch": 1.0,
    "traditional_media": 1.0,
    "greyscale": 0.4,
}

NO_SUBJECT_MARKERS = ("food", "english_text", "comic", "text_focus",
                      "still_life", "animal", "scenery")

SKETCH_MARKERS = ("monochrome", "greyscale", "sketch", "traditional_media")
MANGA_MARKERS = ("comic", "4koma")

MERCH_MARKERS = ("photo_(object)", "poster_(object)", "poster_(medium)",
                 "magazine_cover", "magazine_(object)", "merchandise",
                 "collage", "album_cover")

PROMO_MARKERS = ("copyright_name", "logo")

SCREENSHOT_MARKERS = ("gameplay_mechanics", "video_game", "fake_screenshot",
                      "fake_phone_screenshot")

MEME_MARKERS = ("meme",)
MEME_CAPTION_MARKERS = ("english_text", "text_focus", "subtitled", "speech_bubble",
                        "chinese_text", "korean_text")
STRIP_GAME_MARKERS = ("twitter_strip_game_(meme)", "like_and_retweet")
PHOTOGRAPHIC_MEME_MARKERS = ("realistic", "photorealistic", "cat", "animal", "animal_focus")

DRAWN_PROFILE_MARKERS = ("blush", "sketch", "monochrome", "greyscale",
                         "traditional_media", "comic", "4koma", "chibi")

MIN_MARKER_P = 0.5          # below this the tagger is guessing
STRONG_MARKER_P = 0.6       # what a suggestion needs

KIND_PHOTO = "cosplayer"
KIND_ANIME = "anime"
KIND_MIXED = "mixed"


def photo_evidence(tags: dict):
    """(score, [markers]) - how strongly this looks like a photograph."""
    hits = [(t, tags[t]) for t in PHOTO_MARKERS if tags.get(t, 0) >= MIN_MARKER_P]
    if not hits:
        return 0.0, []
    score = max(p * PHOTO_MARKERS[t] for t, p in hits)
    return score, [t for t, _ in sorted(hits, key=lambda h: -h[1])]


def drawn_evidence(tags: dict):
    """(score, [markers]) - how strongly this looks drawn.

    Deliberately harder to satisfy than photo_evidence: these markers are rare
    and individually unconvincing, so one of them is not enough.
    """
    hits = [(t, tags[t]) for t in DRAWN_MARKERS if tags.get(t, 0) >= MIN_MARKER_P]
    if len(hits) < 2:
        return 0.0, []
    score = max(p * DRAWN_MARKERS[t] for t, p in hits)
    return score, [t for t, _ in sorted(hits, key=lambda h: -h[1])]


def _any_marker(tags: dict, markers, threshold=MIN_MARKER_P):
    """(score, [markers]) for the strongest of a set that is present."""
    hits = [(t, tags[t]) for t in markers if tags.get(t, 0) >= threshold]
    if not hits:
        return 0.0, []
    hits.sort(key=lambda h: -h[1])
    return hits[0][1], [t for t, _ in hits]

PERSON_PHOTO_CUES = ("realistic", "photorealistic", "photo_background", "lips",
                     "cosplay", "selfie", "asian")


def person_with_decor(tags: dict) -> bool:
    """A photographed person with printed goods only in the background.

    The merch rule's commonest misfire - 14 of its first 19 'wrong' answers:
    a cosplayer in their room or at a shop, posters on the wall, figures on a
    shelf. Unlike a booth (see judge), this one is separable: either the only
    strong merch marker is a poster and there is one strong subject, or it is
    a selfie / mirror selfie. It must also look photographic, so a drawing
    with a poster in it stays flagged - the user called those toss-ups.
    """
    strong = {m for m in MERCH_MARKERS if tags.get(m, 0) >= STRONG_MARKER_P}
    decor = strong <= {"poster_(object)"} and max(
        tags.get("solo", 0), tags.get("1girl", 0), tags.get("1boy", 0)) >= 0.85
    selfie = tags.get("selfie", 0) >= MIN_MARKER_P or (
        tags.get("holding_phone", 0) >= MIN_MARKER_P
        and max(tags.get("mirror", 0), tags.get("reflection", 0)) >= MIN_MARKER_P)
    photo = max(tags.get(t, 0) for t in PERSON_PHOTO_CUES) >= MIN_MARKER_P
    return (decor or selfie) and photo


def drawn_on_photo_background(tags: dict) -> bool:
    """A drawing composited onto a photographed background.

    photo_background is a photo marker because the background IS a photo; when
    it is the only one (no realistic, no lips) and the picture carries drawn
    cues, the subject is drawn. The user marked the example a misfire.
    """
    return (tags.get("photo_background", 0) >= MIN_MARKER_P
            and max(tags.get("realistic", 0), tags.get("lips", 0)) < MIN_MARKER_P
            and max(tags.get(t, 0) for t in ("spot_color", "speech_bubble", "blush",
                                              "english_text")) >= MIN_MARKER_P)


def sketch_evidence(tags: dict):
    """Black and white, and not a comic. See SKETCH_MARKERS."""
    if _any_marker(tags, MANGA_MARKERS)[0]:
        return 0.0, []          # manga is meant to be black and white
    return _any_marker(tags, SKETCH_MARKERS)

PERSON_MARKERS = ("1girl", "1boy", "2girls", "multiple_girls", "multiple_boys",
                  "solo", "solo_focus")


def no_subject_evidence(tags: dict):
    """(score, [markers]) - nobody is in this picture.

    `no_humans` ALONE is enough, and the labels are what settled that. This
    rule used to demand a second marker - food, text - on the theory that a
    landscape in a cosplayer's feed is still theirs. The user's own answers
    disagree: `no_humans` is on 22.7% of the files they said do not fit and
    on 0.2% of the files they kept, a lift of 120. It was the single largest
    blind spot, 20 of 88 misses.

    The supporting markers still ride along in the detail line, because "no
    humans, food" reads better in a queue than "no humans".
    """
    if tags.get("no_humans", 0) < MIN_MARKER_P:
        return 0.0, []
    if _any_marker(tags, PERSON_MARKERS)[0]:
        return 0.0, []          # some frame of this had a person in it
    hits = [(t, tags[t]) for t in NO_SUBJECT_MARKERS if tags.get(t, 0) >= MIN_MARKER_P]
    return tags["no_humans"], ["no_humans"] + [t for t, _ in hits]

EXEMPT_SKETCH = "sketch"
EXEMPT_MEME = "meme"
EXEMPT_SCREENSHOT = "screenshot"
EXEMPT_PROMO = "promo"
EXEMPT_KEYS = (EXEMPT_SKETCH, EXEMPT_MEME, EXEMPT_SCREENSHOT, EXEMPT_PROMO)


def judge(path: str, tags: dict, kind: str, exempt=()):
    """(reason, detail, score) if this file does not belong, else None.

    `kind` is what the profile is expected to contain. Every branch fires on a
    marker being PRESENT - see the module docstring for why the absence of one
    is never enough.

    `exempt` is the set of rules this account is excused from - see
    EXEMPT_KEYS. Some artists publish rough black-and-white work deliberately;
    some accounts exist to post captioned game-render memes. In each case the
    picture is exactly what the rule fires on and exactly what the account is
    for, and no tag separates "posted on purpose" from "escaped". Only a
    person knows, so it is recorded per account rather than inferred.
    """
    exempt = exempt if isinstance(exempt, (set, frozenset)) else set(exempt or ())
    # Only where an expectation exists. A youtube video with no people and
    # some on-screen text is a video the user chose to download, not a
    # mistake - the first dry run flagged 149 files and most were exactly
    # that. This whole feature is about a file disagreeing with the profile
    # it came from, so no profile means nothing to disagree with.
    if kind or path.startswith("pixiv/"):
        # A reaction image is not what any of these accounts are for, and the
        # marker is as clean as the photographic ones - so it goes first.
        score, markers = _any_marker(tags, MEME_MARKERS)
        caption, cap_markers = _any_marker(tags, MEME_CAPTION_MARKERS)
        photographic, _ = _any_marker(tags, PHOTOGRAPHIC_MEME_MARKERS)
        strip_game, _ = _any_marker(tags, STRIP_GAME_MARKERS)
        if ((EXEMPT_MEME not in exempt or photographic)
                and not strip_game
                and score >= STRONG_MARKER_P and caption >= MIN_MARKER_P):
            return ("reaction meme",
                    "a meme with a caption (%s)" % ", ".join(cap_markers[:2]), score)

        # Official or promotional art - a game announcement card, a character
        # sheet with a voice-actor credit. It IS a drawing, so no drawn/photo
        # rule would ever catch it, and it is not the artist's own work.
        score, markers = _any_marker(tags, PROMO_MARKERS)
        if EXEMPT_PROMO not in exempt and score >= STRONG_MARKER_P:
            return ("official or promotional art",
                    "carries a company credit (%s)" % ", ".join(markers[:2]), score)

        # A photograph OF printed photographs - a stall, a photobook, a price
        # list. Wrong in either kind of profile, so it is not gated on kind.
        #
        # A cosplayer standing at their own booth is wanted, but nothing here
        # can tell that from a table of prints. Three gates were measured on
        # the 282 files with merch markers and somebody in frame:
        #
        #   no_humans < 0.5     kept all 282 - a HAND holding polaroids counts
        #                       as a human, so the commonest unwanted shot
        #                       walked straight through
        #   a person tag        275 of 282 carry one - the printed photos are
        #                       OF people, so `1girl` fires on the print
        #   a detected face     210 of 282 - the detector finds the faces on
        #                       the prints too
        #
        # The subject and the merchandise are the same thing to every signal
        # available. So booths are excluded outright, which is what the user
        # asked for if it proved too hard: the ones where they really are
        # present get Keep-anyway in the review queue, and that now records as
        # a correct catch rather than a false positive.
        score, markers = _any_marker(tags, MERCH_MARKERS)
        if score >= STRONG_MARKER_P and not person_with_decor(tags):
            return ("merchandise, not a photo of a person",
                    "printed goods on display (%s)" % ", ".join(markers[:3]), score)

        score, markers = no_subject_evidence(tags)
        if score >= STRONG_MARKER_P:
            return ("no subject",
                    "nobody in the picture (%s)" % ", ".join(markers[:3]), score)

    if kind == KIND_ANIME:
        score, markers = photo_evidence(tags)
        if score >= STRONG_MARKER_P and not drawn_on_photo_background(tags):
            # Said separately when there is nobody in it: a photograph of the
            # desk or the con hall is the commonest stray in an art feed, and
            # naming it that way makes the queue quicker to work through.
            if tags.get("no_humans", 0) >= MIN_MARKER_P:
                return ("photo of no-one in an art profile",
                        "photographic, nobody in it (%s)" % ", ".join(markers[:2]),
                        score)
            return ("photo in a drawn profile",
                    "photographic (%s)" % ", ".join(markers[:3]), score)

        if EXEMPT_SKETCH not in exempt:
            score, markers = sketch_evidence(tags)
            if score >= STRONG_MARKER_P:
                return ("sketch in an art profile",
                        "black and white, not a comic (%s)" % ", ".join(markers[:3]),
                        score)

    if kind == KIND_PHOTO:
        # One marker, not two: `chibi` is on 12.5% of the missed files and 1.5%
        # of the kept ones, and a chibi drawing in a feed of photographs is not
        # ambiguous the way a lone `monochrome` is.
        # ...unless it is a sticker ON a photo: chibi_inset / reference_inset
        # mean a small drawing pasted onto the picture. The user marked all
        # three such photos as misfires, and the nine discarded ones were the
        # same thing slipping past.
        if (tags.get("chibi", 0) >= STRONG_MARKER_P
                and max(tags.get("chibi_inset", 0),
                        tags.get("reference_inset", 0)) < MIN_MARKER_P):
            return ("drawing in a photo profile", "a chibi drawing",
                    tags["chibi"])

        score, markers = _any_marker(tags, SCREENSHOT_MARKERS)
        # A cosplay video with a game HUD edited over it fires through
        # gameplay_mechanics while the tagger does not think it is a screenshot
        # at all. The one such file was a misfire; nothing discarded matched.
        overlay_on_cosplay = tags.get("cosplay", 0) >= 0.9 and max(
            tags.get("fake_screenshot", 0),
            tags.get("fake_phone_screenshot", 0)) < STRONG_MARKER_P
        if (EXEMPT_SCREENSHOT not in exempt and score >= STRONG_MARKER_P
                and not overlay_on_cosplay):
            return ("screenshot in a photo profile",
                    "game or app capture (%s)" % ", ".join(markers[:3]), score)

        score, markers = drawn_evidence(tags)
        if score >= STRONG_MARKER_P:
            return ("drawing in a photo profile",
                    "drawn (%s)" % ", ".join(markers[:3]), score)

    # pixiv is illustration by definition - the user's own rule - so a
    # photograph there is wrong regardless of any profile shape.
    if path.startswith("pixiv/"):
        score, markers = photo_evidence(tags)
        if score >= STRONG_MARKER_P:
            return ("photo on pixiv",
                    "photographic (%s)" % ", ".join(markers[:3]), score)

    return None
