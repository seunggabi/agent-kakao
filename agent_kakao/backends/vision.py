"""macOS text recognition: Apple's Vision (VNRecognizeTextRequest) called in process through the Objective-C runtime
with ctypes, so no pyobjc and no helper process. Ported from kakaotalk-ax's vision_ocr: accurate level, ko-KR then
en-US, language correction off (it "fixes" names and slang). Nothing is loaded at import."""
import ctypes
import platform
import threading
from ctypes import c_bool, c_char_p, c_double, c_float, c_long, c_ulong, c_void_p

from ..errors import KakaoError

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
        for name, res, args in (("objc_getClass", P, [c_char_p]), ("sel_registerName", P, [c_char_p]),
                                ("objc_autoreleasePoolPush", P, []), ("objc_autoreleasePoolPop", None, [P])):
            fn = getattr(objc, name)
            fn.restype, fn.argtypes = res, args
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

    def array(self, refs):
        items = (P * len(refs))(*refs)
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


def recognize(path, size, languages=LANGUAGES):
    """[(text, confidence, box)] for an image file Vision can open (PNG, JPEG, HEIC ...). The box is in pixels with
    the origin top left when the PNG size is known; Vision's own box is normalised with the origin bottom left.
    Every object lives in one autorelease pool, drained before returning."""
    o = _lib()
    pool = o.objc.objc_autoreleasePoolPush()
    try:
        url = o.send(o.cls("NSURL"), "fileURLWithPath:", o.string(str(path)), argtypes=(P,))
        handler = o.new("VNImageRequestHandler", "initWithURL:options:", url,
                        o.send(o.cls("NSDictionary"), "dictionary"), argtypes=(P, P))
        request = o.new("VNRecognizeTextRequest")
        if not handler or not request:
            raise KakaoError("ocr_unavailable", "Vision could not start a text request")
        o.send(request, "setRecognitionLevel:", ACCURATE, restype=None, argtypes=(c_long,))
        o.send(request, "setUsesLanguageCorrection:", False, restype=None, argtypes=(c_bool,))
        error = P()
        supported = {o.text(s) for s in o.items(o.send(request, "supportedRecognitionLanguagesAndReturnError:",
                                                       ctypes.byref(error), argtypes=(P,)))}
        missing = [lang for lang in languages if lang not in supported]
        if missing:
            raise KakaoError("ocr_unavailable", f"Vision on this Mac cannot read {', '.join(missing)}")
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
            box = None
            if size:
                r = o.send(observation, "boundingBox", restype=CGRect)
                w, h = size
                box = (r.x * w, (1 - r.y - r.height) * h, r.width * w, r.height * h)
            found.append((o.text(o.send(best[0], "string")), o.send(best[0], "confidence", restype=c_float), box))
        return found
    finally:
        o.objc.objc_autoreleasePoolPop(pool)
