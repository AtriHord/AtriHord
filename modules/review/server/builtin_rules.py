"""The rules that come with the module, as data (rules.py says what a rule is).

They say what the review queue always said: `reason` is what the queue, the labels and config.json call a rule, `say` is
how the line under it is made ("nobody in the picture (no_humans, food)"). The first that applies decides, so their order
is part of what they mean. What each threshold and each exception was measured on stands beside it; review_check.py holds
them against the code they were before.
"""

# A photograph. Every one of these is 0.0% on pixiv, the ground truth for "drawn".
# NOT cosplay. On danbooru `cosplay` means "character A wearing character B's outfit" and is applied to DRAWINGS
# constantly - 277 of 1054 files carrying it have no other photographic marker at all. It cost a false positive on a pixiv
# illustration of Lumine, which the rule announced as a photograph. It is a costume marker, not a camera one.
PHOTO_MARKERS = {"realistic": 1.0, "photo_background": 0.9, "lips": 0.7, "depth_of_field": 0.5}

# A drawing. Weak individually - these are ~1% of anything - so two are wanted before this counts as evidence.
DRAWN_MARKERS = {"comic": 0.8, "monochrome": 0.6, "sketch": 1.0, "traditional_media": 1.0, "greyscale": 0.4}

# What rides along in the line of the no-subject rule: "no humans, food" reads better in a queue than "no humans".
NO_SUBJECT_MARKERS = ("food", "english_text", "comic", "text_focus", "still_life", "animal", "scenery")

# Unfinished work. An artist's black-and-white sketch is workbench output, not what the feed is followed for - but manga
# and 4-koma are black and white by convention, so they are excluded rather than caught.
SKETCH_MARKERS = ("monochrome", "greyscale", "sketch", "traditional_media")
MANGA_MARKERS = ("comic", "4koma")

# A photograph OF printed photographs: a convention stall, a photobook cover, a price list, a poster wall. Advertising
# rather than a cosplay photo, and wrong in an art feed too.
# NOT multiple_views: 6 of 322 pixiv files carry it, because artists really do post multi-view sheets of their own
# characters. It supports a verdict, it cannot make one.
MERCH_MARKERS = ("photo_(object)", "poster_(object)", "poster_(medium)", "magazine_cover", "magazine_(object)",
                 "merchandise", "collage", "album_cover")

# Official or promotional art: a company credit line, a game logo, a voice actor billing. The tell is the copyright,
# which is what an artist's own work does not have - copyright_name is on 1 pixiv file of 322, and logo on 0.
PROMO_MARKERS = ("copyright_name", "logo")

# A game screenshot. Thin - `gameplay_mechanics` is on 106 files and `video_game` on 18 - so this catches the ones with UI
# furniture and misses a clean character render.
FAKE_SCREENSHOTS = ("fake_screenshot", "fake_phone_screenshot")
SCREENSHOT_MARKERS = ("gameplay_mechanics", "video_game") + FAKE_SCREENSHOTS

# `meme` is on 172 twitter files and exactly 1 pixiv file, but alone it is not enough. It scored 0.29 against the labels:
# five of seven were ordinary cosplay photos of the poster herself that WD14 called a meme at up to 0.97, so no
# threshold separates them. What a reaction image actually has is a CAPTION, and none of those five did.
MEME_CAPTION_MARKERS = ("english_text", "text_focus", "subtitled", "speech_bubble", "chinese_text", "korean_text")
# A like-goal / strip-game post ("every 1,000 likes...") is the artist's OWN drawing with counters written on it, not a
# reaction image. WD14 names the format, and the user marked both such files as misfires.
STRIP_GAME_MARKERS = ("twitter_strip_game_(meme)", "like_and_retweet")
# What makes a meme a GENERIC reaction image - a photographed person or an animal. An account exempt from the meme rule
# posts game-render and anime memes on purpose, but its generic memes are still unwanted (user, 2026-09-11, about
# @example_memes: "keep the anime and/or game ones and discard the rest").
# NOT photo_background or lips: 3D game renders carry both, and with them in the list 13 of that account's 17
# still-flagged files were game renders. On the 79 files classified by eye this list flags 14 of 20 generic memes and 0
# of 59 renders; a CGI film still and a cartoon clip slip through as kept.
PHOTOGRAPHIC_MEME_MARKERS = ("realistic", "photorealistic", "cat", "animal", "animal_focus")

# Cues that a picture with a person as its subject was photographed. Weak as photo DETECTORS (see PHOTO_MARKERS for why
# cosplay is not one), but here they only have to say "not a drawing" about a picture that already has a person in it.
PERSON_PHOTO_CUES = ("realistic", "photorealistic", "photo_background", "lips", "cosplay", "selfie", "asian")

# Somebody is in the picture. Used to VETO the no-subject rule rather than to support anything, for videos: merge_video
# unions the tags of four sampled frames, so one frame of a chopping board and one of the cosplayer produce `no_humans`
# 0.99 AND `1girl` 1.00 on the same record. A still cannot say both, so this only bites where the union happens.
PERSON_MARKERS = ("1girl", "1boy", "2girls", "multiple_girls", "multiple_boys", "solo", "solo_focus")

MIN_MARKER_P = 0.5          # below this the tagger is guessing
STRONG_MARKER_P = 0.6       # what a suggestion needs


def tag(names, least, turned=False, count=1):
    out = {"fact": "tag", "tags": dict(names) if isinstance(names, dict) else dict.fromkeys(
        (names,) if isinstance(names, str) else names, 1), "min": least}
    if count > 1:
        out["count"] = count
    if turned:
        out["not"] = True
    return out


def every(*of):
    return {"match": "all", "of": list(of)}


def posts(*kinds):
    return {"fact": "account_kind", "in": list(kinds)}


def excused(key):
    return every({"fact": "excused", "in": [key]})


def say(text, tags=None, most=3, as_listed=False):
    out = {"text": text}
    if tags:
        out.update(tags=list(tags), most=most)
        if as_listed:
            out["as_listed"] = True
    return out


PIXIV = {"fact": "source", "in": ["pixiv"]}
# Only where an expectation exists. A youtube video with no people and some on-screen text is a video the user chose to
# download, not a mistake - the first dry run flagged 149 files and most were exactly that. These rules are about a file
# disagreeing with the profile it came from, so no profile means nothing to disagree with.
EXPECTED = {"match": "any", "of": [posts("cosplayer", "anime", "mixed"), PIXIV]}
A_PHOTO = tag(PHOTO_MARKERS, STRONG_MARKER_P)
# photo_background is a photo marker because the background IS a photo; when it is the only one (no realistic, no lips)
# and the picture carries drawn cues, the subject is drawn. The user marked the example a misfire.
DRAWN_ON_A_PHOTO = every(tag("photo_background", MIN_MARKER_P), tag(("realistic", "lips"), MIN_MARKER_P, turned=True),
                         tag(("spot_color", "speech_bubble", "blush", "english_text"), MIN_MARKER_P))
PHOTO_CUE = tag(PERSON_PHOTO_CUES, MIN_MARKER_P)

RULES = [
    # A reaction image is not what any of these accounts are for, and the marker is as clean as the photographic ones -
    # so it goes first.
    {"id": "reaction-meme", "reason": "reaction meme",
     "when": every(EXPECTED, tag("meme", STRONG_MARKER_P), tag(MEME_CAPTION_MARKERS, MIN_MARKER_P)),
     "unless": [every(tag(STRIP_GAME_MARKERS, MIN_MARKER_P)),
                every({"fact": "excused", "in": ["meme"]}, tag(PHOTOGRAPHIC_MEME_MARKERS, MIN_MARKER_P, turned=True))],
     "say": say("a meme with a caption", MEME_CAPTION_MARKERS, 2)},

    # A game announcement card, a character sheet with a voice-actor credit. It IS a drawing, so no drawn/photo rule
    # would ever catch it, and it is not the artist's own work.
    {"id": "promotional-art", "reason": "official or promotional art",
     "when": every(EXPECTED, tag(PROMO_MARKERS, STRONG_MARKER_P)), "unless": [excused("promo")],
     "say": say("carries a company credit", PROMO_MARKERS, 2)},

    # Wrong in either kind of profile, so it is not gated on kind.
    #
    # A cosplayer standing at their own booth is wanted, but nothing here can tell that from a table of prints. Three
    # gates were measured on the 282 files with merch markers and somebody in frame: no_humans < 0.5 kept all 282 (a HAND
    # holding polaroids counts as a human); 275 carry a person tag (the printed photos are OF people); 210 have a
    # detected face (the ones on the prints). So booths are excluded outright, which is what the user asked for if it
    # proved too hard: the ones where they really are present get Keep-anyway in the review queue.
    #
    # The exceptions are its commonest misfire, 14 of its first 19 'wrong' answers: a photographed person with printed
    # goods only in the background. Unlike a booth this is separable: either the only strong merch marker is a poster
    # and there is one strong subject, or it is a selfie / mirror selfie. It must also look photographic, so a drawing
    # with a poster in it stays flagged - the user called those toss-ups.
    {"id": "merchandise", "reason": "merchandise, not a photo of a person",
     "when": every(EXPECTED, tag(MERCH_MARKERS, STRONG_MARKER_P)),
     "unless": [every(PHOTO_CUE, tag([m for m in MERCH_MARKERS if m != "poster_(object)"], STRONG_MARKER_P, turned=True),
                      tag(("solo", "1girl", "1boy"), 0.85)),
                every(PHOTO_CUE, tag("selfie", MIN_MARKER_P)),
                every(PHOTO_CUE, tag("holding_phone", MIN_MARKER_P), tag(("mirror", "reflection"), MIN_MARKER_P))],
     "say": say("printed goods on display", MERCH_MARKERS)},

    # `no_humans` ALONE is enough, and the labels are what settled that. This rule used to demand a second marker - food,
    # text - on the theory that a landscape in a cosplayer's feed is still theirs. The user's own answers disagree:
    # `no_humans` is on 22.7% of the files they said do not fit and on 0.2% of the files they kept, a lift of 120.
    {"id": "no-subject", "reason": "no subject",
     "when": every(EXPECTED, tag("no_humans", STRONG_MARKER_P), tag(PERSON_MARKERS, MIN_MARKER_P, turned=True)),
     "unless": [], "say": say("nobody in the picture", ("no_humans",) + NO_SUBJECT_MARKERS, as_listed=True)},

    # Said separately when there is nobody in it: a photograph of the desk or the con hall is the commonest stray in an
    # art feed, and naming it that way makes the queue quicker to work through.
    {"id": "photo-of-no-one", "reason": "photo of no-one in an art profile",
     "when": every(posts("anime"), A_PHOTO, tag("no_humans", MIN_MARKER_P)), "unless": [DRAWN_ON_A_PHOTO],
     "say": say("photographic, nobody in it", PHOTO_MARKERS, 2)},
    {"id": "photo-in-drawn", "reason": "photo in a drawn profile",
     "when": every(posts("anime"), A_PHOTO), "unless": [DRAWN_ON_A_PHOTO], "say": say("photographic", PHOTO_MARKERS)},
    {"id": "sketch-in-art", "reason": "sketch in an art profile",
     "when": every(posts("anime"), tag(SKETCH_MARKERS, STRONG_MARKER_P), tag(MANGA_MARKERS, MIN_MARKER_P, turned=True)),
     "unless": [excused("sketch")], "say": say("black and white, not a comic", SKETCH_MARKERS)},

    # One marker, not two: `chibi` is on 12.5% of the missed files and 1.5% of the kept ones, and a chibi drawing in a
    # feed of photographs is not ambiguous the way a lone `monochrome` is.
    # ...unless it is a sticker ON a photo: chibi_inset / reference_inset mean a small drawing pasted onto the picture.
    # The user marked all three such photos as misfires, and the nine discarded ones were the same thing slipping past.
    {"id": "chibi-in-photos", "reason": "drawing in a photo profile", "name": "drawing in a photo profile (chibi)",
     "when": every(posts("cosplayer"), tag("chibi", STRONG_MARKER_P)),
     "unless": [every(tag(("chibi_inset", "reference_inset"), MIN_MARKER_P))], "say": say("a chibi drawing")},

    # A cosplay video with a game HUD edited over it fires through gameplay_mechanics while the tagger does not think it
    # is a screenshot at all. The one such file was a misfire; nothing discarded matched.
    {"id": "screenshot-in-photos", "reason": "screenshot in a photo profile",
     "when": every(posts("cosplayer"), tag(SCREENSHOT_MARKERS, STRONG_MARKER_P)),
     "unless": [excused("screenshot"), every(tag("cosplay", 0.9), tag(FAKE_SCREENSHOTS, STRONG_MARKER_P, turned=True))],
     "say": say("game or app capture", SCREENSHOT_MARKERS)},

    # Deliberately harder to satisfy than the photo rule: these markers are rare and individually unconvincing, so one
    # of them is not enough.
    {"id": "drawing-in-photos", "reason": "drawing in a photo profile",
     "when": every(posts("cosplayer"), tag(DRAWN_MARKERS, STRONG_MARKER_P, count=2)), "unless": [],
     "say": say("drawn", DRAWN_MARKERS)},

    # pixiv is illustration by definition - the user's own rule - so a photograph there is wrong regardless of any
    # profile shape.
    {"id": "photo-on-pixiv", "reason": "photo on pixiv",
     "when": every(PIXIV, A_PHOTO), "unless": [], "say": say("photographic", PHOTO_MARKERS)},
]

BY_ID = {r["id"]: r for r in RULES}
