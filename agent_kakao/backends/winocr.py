"""Windows text recognition: Windows.Media.Ocr through the WinRT COM ABI in combase.dll, with ctypes only.
Ported from kakaotalk-ax's win32_ocr.rs: the same activation factories, vtable slots, Bgra8 software bitmap, the
"ko" engine (it reads Latin letters too), a polled async result and the same failure cases. Other formats (JPEG ...)
go through Windows.Graphics.Imaging.BitmapDecoder, whose slots come from the Windows SDK metadata (the windows crate),
not kakaotalk-ax. Nothing loads at import. Unverified on a real KakaoTalk PC; CI runs it on windows-latest.
kakaotalk-ax: Copyright (c) 2026 HyunSeob Lee, MIT License: see THIRD_PARTY_NOTICES."""
import ctypes
import sys
import time
from ctypes import POINTER, byref, c_float, c_int32, c_uint32, c_void_p

from ..errors import KakaoError
from .ocr import PNG_SIGNATURE, check_size, read_png

LANGUAGE = "ko"
TIMEOUT_S = 10
P = c_void_p
RPC_E_CHANGED_MODE = -2147417850
BGRA8, ALPHA_PREMULTIPLIED, ALPHA_IGNORE = 87, 0, 2
STGM_READ_DENY_WRITE = 0x20  # STGM_READ | STGM_SHARE_DENY_WRITE


class GUID(ctypes.Structure):
    _fields_ = [("data1", c_uint32), ("data2", ctypes.c_uint16), ("data3", ctypes.c_uint16),
                ("data4", ctypes.c_ubyte * 8)]


class Rect(ctypes.Structure):
    _fields_ = [("x", c_float), ("y", c_float), ("width", c_float), ("height", c_float)]


def guid(text):
    a, b, c, d, e = text.split("-")
    return GUID(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*bytes.fromhex(d + e)))


IID_OCR_ENGINE_STATICS = guid("5bffa85a-3384-3540-9940-699120d428a8")
IID_LANGUAGE_FACTORY = guid("9b0252ac-0c27-44f8-b792-9793fb66c63e")
IID_SOFTWARE_BITMAP_STATICS = guid("df0385db-672f-4a9d-806e-c2442f343e86")
IID_BUFFER_FACTORY = guid("71af914d-c10f-484b-bc50-14bc623b3a27")
IID_BUFFER_BYTE_ACCESS = guid("905a0fef-bc53-11df-8c49-001e4fc686da")
IID_ASYNC_INFO = guid("00000036-0000-0000-c000-000000000046")
IID_RANDOM_ACCESS_STREAM = guid("905a0fe1-bc53-11df-8c49-001e4fc686da")
IID_BITMAP_DECODER_STATICS = guid("438ccb26-bcef-4e95-bad6-23a822e58d01")
IID_BITMAP_FRAME = guid("72a49a1c-8081-438d-91bc-94ecfc8185c6")
IID_BITMAP_FRAME_WITH_SOFTWARE_BITMAP = guid("fe287c9a-420c-4963-87ad-691436e08383")

_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)  # stdcall; the same as cdecl on x64


def check(hr, what):
    if hr < 0:
        raise KakaoError("ocr_failed", f"Windows OCR failed at {what} (0x{hr & 0xFFFFFFFF:08x})")


class _Com:
    """combase.dll plus every COM pointer one recognition creates, released in reverse order by close()."""

    def __init__(self):
        try:
            self.lib = lib = ctypes.WinDLL("combase.dll")
        except (AttributeError, OSError) as e:
            raise KakaoError("ocr_unavailable", "combase.dll is missing; Windows OCR needs Windows 10 or later") from e
        for name, res, args in (("RoInitialize", c_int32, [c_uint32]), ("RoUninitialize", None, []),
                                ("RoGetActivationFactory", c_int32, [P, POINTER(GUID), POINTER(P)]),
                                ("WindowsCreateString", c_int32, [ctypes.c_wchar_p, c_uint32, POINTER(P)]),
                                ("WindowsDeleteString", c_int32, [P]),
                                ("WindowsGetStringRawBuffer", P, [P, POINTER(c_uint32)])):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
        self.held, self.strings, self.ro = [], [], False

    def start(self):
        hr = self.lib.RoInitialize(1)  # RO_INIT_MULTITHREADED; an STA thread keeps its apartment
        if hr != RPC_E_CHANGED_MODE:
            check(hr, "RoInitialize")
            self.ro = True

    def close(self):
        for ptr in reversed(self.held):
            self.call(ptr, 2, c_uint32, ())  # IUnknown::Release
        for s in self.strings:
            self.lib.WindowsDeleteString(s)
        self.held, self.strings = [], []
        if self.ro:
            self.lib.RoUninitialize()
            self.ro = False

    def keep(self, ptr):
        if ptr:
            self.held.append(ptr)
        return ptr

    def hstring(self, text):
        out = P()
        check(self.lib.WindowsCreateString(text, len(text.encode("utf-16-le")) // 2, byref(out)), "WindowsCreateString")
        self.strings.append(out.value)
        return out.value

    def text(self, hstring):
        if not hstring:
            return ""
        n = c_uint32()
        raw = self.lib.WindowsGetStringRawBuffer(hstring, byref(n))
        value = ctypes.wstring_at(raw, n.value) if raw and n.value else ""
        self.lib.WindowsDeleteString(hstring)
        return value

    @staticmethod
    def call(ptr, slot, restype, args, argtypes=()):
        """this->vtable[slot](this, args...)."""
        vtable = ctypes.cast(ptr, POINTER(POINTER(P)))[0]
        fn = _FUNCTYPE(restype, P, *argtypes)(vtable[slot])
        return fn(ptr, *args)

    def out(self, ptr, slot, what, *args, argtypes=()):
        """A method whose last parameter receives a new COM pointer, kept for release."""
        result = P()
        check(self.call(ptr, slot, c_int32, (*args, byref(result)), (*argtypes, POINTER(P))), what)
        return self.keep(result.value)

    def factory(self, name, iid):
        result = P()
        check(self.lib.RoGetActivationFactory(self.hstring(name), byref(iid), byref(result)), f"factory {name}")
        return self.keep(result.value)

    def query(self, ptr, iid, what):
        result = P()
        check(self.call(ptr, 0, c_int32, (byref(iid), byref(result)), (POINTER(GUID), POINTER(P))), what)
        return self.keep(result.value)

    def wait(self, operation, what, sleep, clock):
        """The result of an IAsyncOperation<T>, polled through IAsyncInfo until it completes or TIMEOUT_S passes."""
        info = self.query(operation, IID_ASYNC_INFO, "IAsyncInfo")
        status, deadline = c_int32(), clock() + TIMEOUT_S
        while True:  # 0 started, 1 completed, 2 canceled, 3 error
            if self.call(info, 7, c_int32, (byref(status),), (POINTER(c_int32),)) >= 0 and status.value:
                break
            if clock() > deadline:
                self.call(info, 9, c_int32, ())  # Cancel
                raise KakaoError("ocr_failed", f"Windows OCR took longer than {TIMEOUT_S} s at {what}")
            sleep(0.01)
        if status.value != 1:
            raise KakaoError("ocr_failed", f"Windows OCR was canceled or failed at {what}")
        return self.out(operation, 8, f"{what} GetResults")  # IAsyncOperation<T>::GetResults

    def count(self, ptr, slot, what):
        n = c_uint32()
        check(self.call(ptr, slot, c_int32, (byref(n),), (POINTER(c_uint32),)), what)
        return n.value


def _language(com, language):
    languages = com.factory("Windows.Globalization.Language", IID_LANGUAGE_FACTORY)
    return com.out(languages, 6, "Language", com.hstring(language), argtypes=(P,))  # ILanguageFactory::CreateLanguage


def _max_side(com, engines, width, height):
    limit = c_uint32()
    check(com.call(engines, 6, c_int32, (byref(limit),), (POINTER(c_uint32),)), "MaxImageDimension")
    if max(width, height) > limit.value:
        raise KakaoError("image_too_large", f"the image is larger than Windows OCR reads ({limit.value} px a side)")


def _png_bitmap(com, engines, data):
    """A Bgra8 SoftwareBitmap of a PNG read_png reads, copied in through a WinRT Buffer."""
    width, height, bgra = read_png(data)
    _max_side(com, engines, width, height)
    buffers = com.factory("Windows.Storage.Streams.Buffer", IID_BUFFER_FACTORY)
    buffer = com.out(buffers, 6, "Buffer", len(bgra), argtypes=(c_uint32,))  # IBufferFactory::Create
    access = com.query(buffer, IID_BUFFER_BYTE_ACCESS, "IBufferByteAccess")
    address = P()
    check(com.call(access, 3, c_int32, (byref(address),), (POINTER(P),)), "IBufferByteAccess::Buffer")
    ctypes.memmove(address.value, bgra, len(bgra))
    check(com.call(buffer, 8, c_int32, (len(bgra),), (c_uint32,)), "IBuffer::put_Length")
    bitmaps = com.factory("Windows.Graphics.Imaging.SoftwareBitmap", IID_SOFTWARE_BITMAP_STATICS)
    return com.out(bitmaps, 10, "CreateCopyWithAlphaFromBuffer", buffer, BGRA8, width, height, ALPHA_IGNORE,
                   argtypes=(P, c_int32, c_int32, c_int32, c_int32))


def _decoded_bitmap(com, engines, path, size, sleep, clock):
    """A Bgra8 SoftwareBitmap from BitmapDecoder (JPEG, GIF, BMP, TIFF ...). The decoder's PixelWidth/PixelHeight
    come from the header; they are checked against the limits and the checked size before any pixel is decoded."""
    try:
        shlwapi, shcore = ctypes.WinDLL("shlwapi.dll"), ctypes.WinDLL("shcore.dll")
    except OSError as e:
        raise KakaoError("ocr_unavailable", "shlwapi.dll or shcore.dll is missing; Windows OCR needs Windows 10 or "
                         "later") from e
    shlwapi.SHCreateStreamOnFileEx.restype = shcore.CreateRandomAccessStreamOverStream.restype = c_int32
    shlwapi.SHCreateStreamOnFileEx.argtypes = [ctypes.c_wchar_p, c_uint32, c_uint32, c_int32, P, POINTER(P)]
    shcore.CreateRandomAccessStreamOverStream.argtypes = [P, c_int32, POINTER(GUID), POINTER(P)]
    stream, ras = P(), P()
    check(shlwapi.SHCreateStreamOnFileEx(str(path), STGM_READ_DENY_WRITE, 0x80, 0, None, byref(stream)), "open")
    com.keep(stream.value)
    check(shcore.CreateRandomAccessStreamOverStream(stream, 0, byref(IID_RANDOM_ACCESS_STREAM), byref(ras)),
          "CreateRandomAccessStreamOverStream")  # BSOS_DEFAULT
    com.keep(ras.value)
    decoders = com.factory("Windows.Graphics.Imaging.BitmapDecoder", IID_BITMAP_DECODER_STATICS)
    decoder = com.wait(com.out(decoders, 14, "BitmapDecoder::CreateAsync", ras.value, argtypes=(P,)),
                       "BitmapDecoder::CreateAsync", sleep, clock)
    frame = com.query(decoder, IID_BITMAP_FRAME, "IBitmapFrame")
    got = (com.count(frame, 12, "PixelWidth"), com.count(frame, 13, "PixelHeight"))
    check_size(*got)
    if size and tuple(size) != got:
        raise KakaoError("image_unreadable", f"the header says {size[0]}x{size[1]} but the decoder sees "
                         f"{got[0]}x{got[1]}; it was not decoded")
    _max_side(com, engines, *got)
    frames = com.query(decoder, IID_BITMAP_FRAME_WITH_SOFTWARE_BITMAP, "IBitmapFrameWithSoftwareBitmap")
    operation = com.out(frames, 7, "GetSoftwareBitmapConvertedAsync", BGRA8, ALPHA_PREMULTIPLIED,
                        argtypes=(c_int32, c_int32))
    return com.wait(operation, "GetSoftwareBitmapConvertedAsync", sleep, clock)


def reads(language=LANGUAGE):
    """Whether this PC has a Windows OCR recognizer for language (its OCR language pack): OcrEngine.IsLanguageSupported.
    Cheap: no engine and no image."""
    if sys.platform != "win32":
        raise KakaoError("ocr_unsupported", "Windows OCR runs on Windows only")
    com = _Com()
    try:
        com.start()
        engines = com.factory("Windows.Media.Ocr.OcrEngine", IID_OCR_ENGINE_STATICS)
        yes = ctypes.c_ubyte()
        check(com.call(engines, 8, c_int32, (_language(com, language), byref(yes)), (P, POINTER(ctypes.c_ubyte))),
              "IsLanguageSupported")
        return bool(yes.value)
    finally:
        com.close()


def recognize(path, size, language=LANGUAGE, sleep=time.sleep, clock=time.monotonic):
    """[(text, None, box)] for an image file: WinRT gives no confidence. A PNG read_png reads is copied in as is;
    anything else goes through BitmapDecoder, refused (image_unreadable) when its size is not the checked size.
    The box is the union of the line's word boxes, in pixels with the origin top left. A missing language pack is
    ocr_unavailable."""
    if sys.platform != "win32":
        raise KakaoError("ocr_unsupported", "Windows OCR runs on Windows only")
    with open(path, "rb") as f:
        data = f.read()
    com = _Com()
    try:
        com.start()
        engines = com.factory("Windows.Media.Ocr.OcrEngine", IID_OCR_ENGINE_STATICS)
        bitmap = None
        if data[:8] == PNG_SIGNATURE:
            try:
                bitmap = _png_bitmap(com, engines, data)
            except KakaoError as e:  # 16-bit, palette or interlaced: the decoder reads those
                if e.code != "ocr_failed":
                    raise
        del data
        bitmap = bitmap or _decoded_bitmap(com, engines, path, size, sleep, clock)
        engine = com.out(engines, 9, "TryCreateFromLanguage", _language(com, language), argtypes=(P,))
        if not engine:
            raise KakaoError("ocr_unavailable", f"no Windows OCR language pack for '{language}': Settings > Time & "
                             "language > Language > Korean > Optional features (or Add-WindowsCapability -Online "
                             "-Name Language.OCR~~~ko-KR~0.0.1.0)")
        result = com.wait(com.out(engine, 6, "RecognizeAsync", bitmap, argtypes=(P,)), "RecognizeAsync", sleep, clock)
        lines = com.out(result, 6, "OcrResult::Lines")
        found = []
        for i in range(com.count(lines, 7, "Lines.Size")):
            line = com.out(lines, 6, "Lines.GetAt", i, argtypes=(c_uint32,))
            words = com.out(line, 6, "OcrLine::Words")
            boxes = []
            for j in range(com.count(words, 7, "Words.Size")):
                word = com.out(words, 6, "Words.GetAt", j, argtypes=(c_uint32,))
                r = Rect()
                check(com.call(word, 6, c_int32, (byref(r),), (POINTER(Rect),)), "OcrWord::BoundingRect")
                boxes.append((r.x, r.y, r.x + r.width, r.y + r.height))
            text = P()
            check(com.call(line, 7, c_int32, (byref(text),), (POINTER(P),)), "OcrLine::Text")
            box = None
            if boxes:
                left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
                box = (left, top, max(b[2] for b in boxes) - left, max(b[3] for b in boxes) - top)
            found.append((com.text(text.value), None, box))
        return found
    finally:
        com.close()
