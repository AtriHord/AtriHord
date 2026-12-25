"""The "live_upscale" block of config.json and its section on the settings page (core.settings)."""
# An image looked at for view_seconds is upscaled on the vision worker until a zoom of zoom_factor on the viewer's
# screen stays sharp; results are cached and evicted cache_days after they were last looked at.
DEFAULTS = {
    "enabled": True,
    # Share pages too (public_share_upscale): visitors of a link get the same
    # upscaling, on the same GPU queue. Only while "enabled" is on as well.
    "shares": True,
    "view_seconds": 5,
    "zoom_factor": 2,
    "max_factor": 4,
    "max_output_megapixels": 64,
    # A song cover's copy fits this box, "none" = no box (cover_size_cap).
    "cover_max_size": "7680x4320",
    "cache_days": 7,
    "cache_max_gb": 20,
    # "" = beside the downloads on the media disk (hdd1, thick-provisioned).
    "cache_dir": "",
    "quality": 92,
    "tag_min_confidence": 0.35,
    # When no tag or caption decides, a face InsightFace detected at least
    # this surely means a photograph: drawn faces score lower. At 0.8, 47% of
    # photos and 2.5% of drawings have one. 1 = never.
    "face_min_score": 0.8,
    # Checked in this order; the first that matches picks the model.
    "photo_tags": ["realistic", "photorealistic", "photo_(medium)", "cosplay",
                   "photo_background", "3d", "asian", "selfie"],
    "anime_tags": ["anime_coloring", "1girl", "1boy", "2girls", "multiple_girls",
                   "chibi", "comic", "manga", "monochrome", "greyscale", "sketch"],
    # "general" here means the photo upscaler below.
    "default_model": "general",
    # One of UPSCALE_PHOTO_MODELS: what photos, cosplay and renders get.
    "photo_model": "nomoswebphoto-realplksr",
    # Artwork only: the vision worker measures the film grain an artist laid
    # over the picture and puts back what the anime model painted out
    # (vision/grain.py).
    "restore_grain": True,
    # Song covers larger than they are sharp ("Soft covers" in plan_upscale):
    # folders, "Root / path" or a path in any root, whose covers count as
    # at most soft_cover_height pixels on their short side - and no soft
    # cover, listed or measured, is taken smaller than that.
    "soft_cover_folders": [],
    "soft_cover_height": 1440,
    # And covers anywhere whose edges measure no steeper than this ("Soft
    # covers, found by measuring"): 0.40 is a sharp cover limited to half
    # its size. Measured from soft_cover_auto_min_long pixels on the long
    # side up: 0 = every cover, 3800 = 4K covers only.
    "soft_cover_auto": True,
    "soft_cover_auto_edge": 0.40,
    "soft_cover_auto_min_long": 0
}

# The photo upscalers the vision worker offers (vision/upscaler.py MODEL_SPECS),
# in the order Settings lists them: the user's shortlist from a side-by-side on
# their own photos, 2026-09-14. Artwork keeps the anime model,
# which was fine; "general" (Real-ESRGAN x2plus) was the photo model before and
# wiped skin texture.
UPSCALE_PHOTO_MODELS = {
    "nomoswebphoto-realplksr": "4xNomosWebPhoto RealPLKSR",
    "nmkd-siax": "4x NMKD Siax CX",
    "ultrasharp": "4x-UltraSharp",
    "nomos2-otf-esrgan": "4xNomos2 otf ESRGAN",
}
COVER_SIZE_CHOICES = ("3840x2160", "5120x2880", "7680x4320", "15360x8640", "none")

FIELDS = [
    {"key": "live_upscale.enabled", "type": "bool", "label": "Upscale images you keep looking at"},
    {"key": "live_upscale.shares", "type": "bool", "label": "Also on shared links",
     "help": "Visitors of a share link get upscaled pictures and covers too, on the same GPU queue. "
             "Needs the setting above."},
    {"key": "live_upscale.view_seconds", "type": "float", "min": 1, "max": 120, "step": 0.5, "unit": "s",
     "label": "Looking time before upscaling"},
    {"key": "live_upscale.zoom_factor", "type": "float", "min": 1, "max": 4, "step": 0.5, "unit": "x",
     "label": "Zoom that must stay sharp",
     "help": "Upscaled until this much zoom on the viewer's screen shows no enlarged pixels."},
    {"key": "live_upscale.max_factor", "type": "int", "min": 2, "unit": "x",
     "label": "Largest upscale factor",
     "help": "Any whole number from 2. Each image gets the smallest factor that keeps the zoom sharp, "
             "up to this - and never a result larger than Largest result below."},
    {"key": "live_upscale.max_output_megapixels", "type": "int", "min": 4, "max": 256, "unit": "MP",
     "label": "Largest result",
     "help": "Upscaled pictures never pass this, nor the vision worker's own ceiling (shown under Cache "
             "below). When the zoom would need more, the largest picture within the lower of the two is made."},
    {"key": "live_upscale.cache_days", "type": "int", "min": 1, "max": 365, "unit": "days",
     "label": "Evict when not viewed for"},
    {"key": "live_upscale.cache_max_gb", "type": "float", "min": 0.5, "max": 2000, "step": 0.5, "unit": "GB",
     "label": "Cache size limit"},
    {"key": "live_upscale.quality", "type": "int", "min": 60, "max": 100, "label": "WebP quality"},
    {"key": "live_upscale.photo_model", "type": "select", "options": list(UPSCALE_PHOTO_MODELS),
     "labels": UPSCALE_PHOTO_MODELS, "label": "Photo upscaler",
     "help": "For photos, cosplay and renders; artwork keeps the anime model. From the side-by-side on "
             "your photos: RealPLKSR keeps colours closest, Siax CX is sharper and a little brighter, "
             "UltraSharp sharper still, Nomos2 otf softer. A change applies to every picture from then "
             "on; copies made with the previous model are not shown again and age out of the cache."},
    {"key": "live_upscale.restore_grain", "type": "bool", "label": "Keep film grain on artwork",
     "help": "The anime model paints out the film grain artists lay over a drawing. With this on, the "
             "vision worker measures the grain on the original - strength, size, colour - and lays a "
             "matching grain back over the upscale. Pictures without grain are left as they are. "
             "Copies made without it are made again the next time they are viewed."},
    {"key": "live_upscale.default_model", "type": "select", "options": ["general", "anime"],
     "labels": {"general": "Photo upscaler", "anime": "Anime model"},
     "label": "Model when tags and caption decide nothing"},
    {"key": "live_upscale.tag_min_confidence", "type": "float", "min": 0.05, "max": 0.95, "step": 0.05,
     "label": "Tag confidence needed"},
    {"key": "live_upscale.face_min_score", "type": "float", "min": 0.5, "max": 1, "step": 0.05,
     "label": "Face score meaning a photo",
     "help": "When no tag or caption decides, a face detected at least this surely gets the photo upscaler - "
             "drawn faces score lower. At 0.8: 47% of photos, 2.5% of drawings. 1 = off."},
    {"key": "live_upscale.photo_tags", "type": "tags",
     "label": "Tags meaning a photo or render (photo upscaler)", "help": "Checked first."},
    {"key": "live_upscale.anime_tags", "type": "tags", "label": "Tags meaning artwork (anime model)"},
    {"key": "live_upscale.cover_max_size", "type": "select", "options": list(COVER_SIZE_CHOICES),
     "labels": {"3840x2160": "4K (3840 × 2160)", "5120x2880": "5K (5120 × 2880)",
                "7680x4320": "8K (7680 × 4320)", "15360x8640": "16K (15360 × 8640)", "none": "No limit"},
     "label": "Largest song cover",
     "help": "An upscaled song cover is made and kept no larger than this, whatever the screen asks for: "
             "the upscaler still runs its whole factor and the result is shrunk to fit. On the short side "
             "too, so a square cover stops at the height. Copies over it are made again at this size "
             "the next time the song plays, and the larger ones leave the cache."},
    {"key": "live_upscale.soft_cover_folders", "type": "lines",
     "label": "Soft covers: folders whose song covers are upscaled as if smaller",
     "help": "One folder per line, as the info panel names it (Downloads / youtube_music/MHM), or just the "
             "path to count it in every library. For channels whose 4K uploads are stretched from a smaller "
             "picture: a cover in one of these folders, their subfolders, or a playlist's link to a song in "
             "one is shrunk to the size below and upscaled from there, instead of counting as sharp enough."},
    {"key": "live_upscale.soft_cover_height", "type": "int", "min": 144, "max": 4320, "unit": "px",
     "label": "Soft covers count as at most",
     "help": "On the short side: 1080 takes a 3840 × 2160 cover as 1920 × 1080. Smaller covers are left as "
             "they are."},
    {"key": "live_upscale.soft_cover_auto", "type": "bool",
     "label": "Soft covers: also find them by measuring",
     "help": "A song cover is measured once: if its edges are no steeper than the limit below, it is taken "
             "as the short side set above, like a cover in a soft-cover folder, and upscaled from there "
             "(never below half its own size, counted at 4K at most). The info panel says when this "
             "happened. Covers a soft-cover folder already shrinks, and covers too small to shrink to the "
             "short side above, are not measured."},
    {"key": "live_upscale.soft_cover_auto_min_long", "type": "int", "min": 0, "max": 8000, "unit": "px",
     "label": "Soft covers: measure covers from",
     "help": "Long side of the cover. 0 = every cover large enough to be shrunk, 3800 = only covers of 4K "
             "or more."},
    {"key": "live_upscale.soft_cover_auto_edge", "type": "float", "min": 0.2, "max": 0.8, "step": 0.01,
     "label": "Soft covers: measured edge steepness at most",
     "help": "How much of an edge's contrast its steepest pixel step holds, at the cover's own size (4K at "
             "most). 0.40 = no sharper than half that size, 0.47 = two thirds. Sharp 4K covers measure about "
             "0.45 to 0.75 (Geoxor's lowest: 0.42), MHM and Spirit covers about 0.30 to 0.50, most 1080p "
             "covers above 0.45."},
    {"key": "live_upscale.cache_dir", "type": "text", "label": "Cache folder",
     "help": "Empty = on the media disk beside the downloads. Avoid /data2: it is a thin pool."},
]
