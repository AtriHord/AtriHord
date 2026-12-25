"""libchromaprint through ctypes: audio fingerprints without a Python package. For everything that compares sound: the
song merge (modules/music/server/song_merge.py) and the watch site's intros and outros (modules/watch/server/watch_skip.py)."""
_cp = None


def library():
    """The loaded library, or False when this computer has none."""
    global _cp
    if _cp is None:
        import ctypes
        try:
            lib = ctypes.CDLL("libchromaprint.so.1")
        except OSError:
            _cp = False
            return _cp
        lib.chromaprint_new.restype = ctypes.c_void_p
        lib.chromaprint_new.argtypes = [ctypes.c_int]
        lib.chromaprint_start.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.chromaprint_feed.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.chromaprint_finish.argtypes = [ctypes.c_void_p]
        lib.chromaprint_get_raw_fingerprint.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32)),
                                                       ctypes.POINTER(ctypes.c_int)]
        lib.chromaprint_free.argtypes = [ctypes.c_void_p]
        lib.chromaprint_dealloc.argtypes = [ctypes.c_void_p]
        _cp = lib
    return _cp
