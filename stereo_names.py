"""Which files can be 3D at all, and which already are: decided by the file name alone.

Used by server.py (the 3D-only filter of the lists finds files that are 3D by nature with or without the 2D -> 3D
module) and by that module (modules/stereo3d, which never converts such a file). No other import on purpose.
"""
import os
import re

VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v")
# The worker's batch mode reads jpg/jpeg/png/webp/bmp; a .jfif is a JPEG and goes as .jpg.
PICTURE_EXTS = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp")


def kind_of(path):
    ext = os.path.splitext(path or "")[1].lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in PICTURE_EXTS:
        return "picture"
    return None


# A file that is already stereo says so in its name. Files carry no stereo metadata here (ffprobe finds none
# on the YouTube VR180 downloads) and comparing the two halves of a frame misses most of them, so only explicit
# tags count: a bare "3D" or "VR" is usually a title ("My 3D Model"), and "360" a 2D panorama.
NATIVE_3D_NAME = re.compile(r"(?<![a-z0-9])(?:vr[ _-]?180|180[ _-]?vr|3d[ _-]?180(?:vr)?|(?:full|half|h)?[ _-]?sbs|3dh|3dv)(?![a-z0-9])", re.I)


def is_native_3d(path):
    return kind_of(path) is not None and bool(NATIVE_3D_NAME.search(os.path.basename(path or "")))
