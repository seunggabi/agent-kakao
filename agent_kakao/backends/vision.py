"""macOS text recognition: Apple's Vision (VNRecognizeTextRequest) called in process through the Objective-C runtime
with ctypes, so no pyobjc and no helper process. Ported from kakaotalk-ax's vision_ocr: accurate level, ko-KR then
en-US, language correction off (it "fixes" names and slang). Nothing is loaded at import.
kakaotalk-ax: Copyright (c) 2026 HyunSeob Lee, MIT License: see THIRD_PARTY_NOTICES."""
import ctypes
import platform
import threading
from ctypes import c_bool, c_char_p, c_double, c_float, c_long, c_ulong, c_void_p

from ..errors import KakaoError
from .ocr import MAX_SIDE

LANGUAGES = ("ko-KR", "en-US")
ACCURATE = 0  # VNRequestTextRecognitionLevelAccurate
UTF8 = 4  # NSUTF8StringEncoding
P = c_void_p

_L = None
_L_LOCK = threading.Lock()


class CGRect(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double), ("width", c_double), ("height", c_double)]


class _ObjC:
    """libobjc plus Foundation and Vision. objc_msgSend is cast to an exact prototype per call: calling it as a
    variadic function passes float and struct arguments wrongly on arm64."""

    def __init__(self):
        self.objc = objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        try:
            ctypes.CDLL("/System/Library/Frameworks/Vision.framework/Vision")
        except OSError as e:
            raise KakaoError("ocr_unavailable", "the Vision framework is missing (macOS 10.15 or later)") from e
        fw = "/System/Library/Frameworks/{0}.framework/{0}"
        self.CF = CF = ctypes.CDLL(fw.format("CoreFoundation"))
        self.IO = IO = ctypes.CDLL(fw.format("ImageIO"))
        self.CG = CG = ctypes.CDLL(fw.format("CoreGraphics"))
        for lib, name, res, args in (
                (objc, "objc_getClass", P, [c_char_p]), (objc, "sel_registerName", P, [c_char_p]),
                (objc, "objc_autoreleasePoolPush", P, []), (objc, "objc_autoreleasePoolPop", None, [P]),
                (CF, "CFRelease", None, [P]), (CF, "CFDictionaryGetValue", P, [P, P]),
                (CF, "CFNumberGetValue", c_bool, [P, c_long, P]),
                (IO, "CGImageSourceCreateWithURL", P, [P, P]),
                (IO, "CGImageSourceCopyPropertiesAtIndex", P, [P, c_ulong, P]),
                (IO, "CGImageSourceCreateThumbnailAtIndex", P, [P, c_ulong, P]),
                (CG, "CGImageGetWidth", c_ulong, [P]), (CG, "CGImageGetHeight", c_ulong, [P])):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
        self.key = lambda name: P.in_dll(IO, name).value  # ImageIO's CFString constants
        self.send_addr = ctypes.cast(objc.objc_msgSend, P).value
        # A 32-byte struct comes back through a hidden pointer on Intel, which needs the _stret entry point.
        self.stret_addr = (ctypes.cast(objc.objc_msgSend_stret, P).value if platform.machine() == "x86_64"
                           else self.send_addr)
        self._protos = {}

    def cls(self, name):
        ref = self.objc.objc_getClass(name.encode())
        if not ref:
            raise KakaoError("ocr_unavailable", f"{name} is missing; text recognition needs macOS 10.15 or later")
        return ref

    def send(self, receiver, selector, *args, restype=P, argtypes=()):
        """[receiver selector args...] through objc_msgSend with an exact C prototype."""
        address = self.stret_addr if restype is CGRect else self.send_addr
        key = (address, restype, tuple(argtypes))
        if key not in self._protos:
            self._protos[key] = ctypes.CFUNCTYPE(restype, P, P, *argtypes)(address)
        return self._protos[key](receiver, self.objc.sel_registerName(selector.encode()), *args)

    def responds(self, receiver, selector):
        """[receiver respondsToSelector:], so a selector newer than this macOS is never sent."""
        return bool(self.send(receiver, "respondsToSelector:", self.objc.sel_registerName(selector.encode()),
                              restype=c_bool, argtypes=(P,)))

    def new(self, name, init="init", *args, argtypes=()):
        """An autoreleased [[name alloc] init...]: the pool around the call frees it."""
        ref = self.send(self.send(self.cls(name), "alloc"), init, *args, argtypes=argtypes)
        return self.send(ref, "autorelease") if ref else ref

    def string(self, text):
        data = text.encode("utf-8")
        return self.new("NSString", "initWithBytes:length:encoding:", data, len(data), UTF8,
                        argtypes=(c_char_p, c_ulong, c_ulong))

    def text(self, ns):
        raw = self.send(ns, "UTF8String", restype=c_char_p) if ns else None
        return raw.decode("utf-8", "replace") if raw else ""

    @staticmethod
    def array_raw(refs):
        return (P * len(refs))(*refs)

    def array(self, refs):
        items = self.array_raw(refs)
        return self.send(self.cls("NSArray"), "arrayWithObjects:count:", items, len(refs), argtypes=(P, c_ulong))

    def items(self, ns_array):
        n = self.send(ns_array, "count", restype=c_ulong) if ns_array else 0
        return [self.send(ns_array, "objectAtIndex:", i, argtypes=(c_ulong,)) for i in range(n)]


def _lib():
    global _L
    with _L_LOCK:
        if _L is None:
            _L = _ObjC()
        return _L


def _source(o, path):
    """A CGImageSource for the file (the caller releases it), or image_unreadable. Reads no pixels yet."""
    url = o.send(o.cls("NSURL"), "fileURLWithPath:", o.string(str(path)), argtypes=(P,))  # bridged to CFURLRef
    source = o.IO.CGImageSourceCreateWithURL(url, None)
    if not source:
        raise KakaoError("image_unreadable", "ImageIO cannot open this file")
    return source


def pixel_size(path):
    """(width, height) from ImageIO's header properties without decoding the pixels, or None."""
    o = _lib()
    pool = o.objc.objc_autoreleasePoolPush()
    source = props = None
    try:
        source = _source(o, path)
        props = o.IO.CGImageSourceCopyPropertiesAtIndex(source, 0, None)
        if not props:
            return None
        size = []
        for key in ("kCGImagePropertyPixelWidth", "kCGImagePropertyPixelHeight"):
            number, value = o.CF.CFDictionaryGetValue(props, o.key(key)), ctypes.c_int64()
            if not number or not o.CF.CFNumberGetValue(number, 4, ctypes.byref(value)):  # kCFNumberSInt64Type
                return None
            size.append(value.value)
        return tuple(size)
    except KakaoError:
        return None
    finally:
        for ref in (props, source):
            if ref:
                o.CF.CFRelease(ref)
        o.objc.objc_autoreleasePoolPop(pool)


def _decode(o, path, size):
    """A CGImage (the caller releases it) decoded by ImageIO at most the checked size's longer side (never over
    MAX_SIDE), EXIF orientation applied, and verified to have the checked size (either way round, for orientation).
    Vision gets this image instead of the file, so it never decodes more than the size check allowed."""
    if not size:
        raise KakaoError("image_unreadable", "no checked size; nothing was decoded")
    source = _source(o, path)
    try:
        number = o.send(o.cls("NSNumber"), "numberWithLong:", min(max(size), MAX_SIDE), argtypes=(c_long,))
        yes = o.send(o.cls("NSNumber"), "numberWithBool:", True, argtypes=(c_bool,))
        keys = [o.key("kCGImageSourceCreateThumbnailFromImageAlways"), o.key("kCGImageSourceThumbnailMaxPixelSize"),
                o.key("kCGImageSourceCreateThumbnailWithTransform")]
        options = o.send(o.cls("NSDictionary"), "dictionaryWithObjects:forKeys:count:", o.array_raw([yes, number, yes]),
                         o.array_raw(keys), 3, argtypes=(P, P, c_ulong))
        image = o.IO.CGImageSourceCreateThumbnailAtIndex(source, 0, options)
    finally:
        o.CF.CFRelease(source)
    if not image:
        raise KakaoError("image_unreadable", "ImageIO could not decode this file")
    got = (o.CG.CGImageGetWidth(image), o.CG.CGImageGetHeight(image))
    if sorted(got) != sorted(size):
        o.CF.CFRelease(image)
        raise KakaoError("image_unreadable", f"the decoded image is {got[0]}x{got[1]}, not the checked "
                         f"{size[0]}x{size[1]}")
    return image


def check_languages(o, request, languages):
    """ocr_unavailable unless this Vision reads every language. The selector exists from macOS 12 only: an unknown
    selector raises an Objective-C exception that ctypes cannot catch and the process aborts, so ask first."""
    selector = "supportedRecognitionLanguagesAndReturnError:"
    if not o.responds(request, selector):
        raise KakaoError("ocr_unavailable", "this macOS cannot list Vision's languages; Korean needs macOS 13 or later")
    error = P()
    supported = {o.text(s) for s in o.items(o.send(request, selector, ctypes.byref(error), argtypes=(P,)))}
    missing = [lang for lang in languages if lang not in supported]
    if missing:
        raise KakaoError("ocr_unavailable", f"Vision on this Mac cannot read {', '.join(missing)}")


def reads(language="ko-KR"):
    """Whether Vision on this Mac reads language at the accurate level. Cheap: a request is made, no image read."""
    o = _lib()
    pool = o.objc.objc_autoreleasePoolPush()
    try:
        request = o.new("VNRecognizeTextRequest")
        if not request:
            return False
        o.send(request, "setRecognitionLevel:", ACCURATE, restype=None, argtypes=(c_long,))
        try:
            check_languages(o, request, (language,))
        except KakaoError as e:
            if e.code != "ocr_unavailable":
                raise
            return False
        return True
    finally:
        o.objc.objc_autoreleasePoolPop(pool)


def recognize(path, size, languages=LANGUAGES):
    """[(text, confidence, box)] for an image ImageIO can open (PNG, JPEG, HEIC ...). The box is in pixels of the
    decoded image with the origin top left; Vision's own box is normalised with the origin bottom left. size is
    the checked header size; the decode is capped at MAX_SIDE anyway. Objects live in one autorelease pool."""
    o = _lib()
    pool = o.objc.objc_autoreleasePoolPush()
    image = None
    try:
        image = _decode(o, path, size)
        width, height = o.CG.CGImageGetWidth(image), o.CG.CGImageGetHeight(image)
        handler = o.new("VNImageRequestHandler", "initWithCGImage:options:", image,
                        o.send(o.cls("NSDictionary"), "dictionary"), argtypes=(P, P))
        request = o.new("VNRecognizeTextRequest")
        if not handler or not request:
            raise KakaoError("ocr_unavailable", "Vision could not start a text request")
        o.send(request, "setRecognitionLevel:", ACCURATE, restype=None, argtypes=(c_long,))
        o.send(request, "setUsesLanguageCorrection:", False, restype=None, argtypes=(c_bool,))
        error = P()
        check_languages(o, request, languages)
        o.send(request, "setRecognitionLanguages:", o.array([o.string(lang) for lang in languages]),
               restype=None, argtypes=(P,))
        if not o.send(handler, "performRequests:error:", o.array([request]), ctypes.byref(error),
                      restype=c_bool, argtypes=(P, P)):
            reason = o.text(o.send(error.value, "localizedDescription")) if error.value else "unknown error"
            raise KakaoError("ocr_failed", f"Vision could not read the image: {reason}")
        found = []
        for observation in o.items(o.send(request, "results")):
            best = o.items(o.send(observation, "topCandidates:", 1, argtypes=(c_ulong,)))
            if not best:
                continue
            r = o.send(observation, "boundingBox", restype=CGRect)
            box = (r.x * width, (1 - r.y - r.height) * height, r.width * width, r.height * height)
            found.append((o.text(o.send(best[0], "string")), o.send(best[0], "confidence", restype=c_float), box))
        return found
    finally:
        if image:
            o.CF.CFRelease(image)
        o.objc.objc_autoreleasePoolPop(pool)
