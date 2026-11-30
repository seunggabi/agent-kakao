"""Text recognition (OCR) for an image agent-kakao saved, on every OS: the engine per platform and the shared result.
macOS reads with Apple's Vision (backends/vision.py), Windows with Windows.Media.Ocr (backends/winocr.py); both are
reached through ctypes only and loaded on the first call. Recognized text comes from other people's photos and chats:
the result is always marked untrusted, and it may be inaccurate, so it never confirms a title or a sent message."""
import pathlib
import struct
import sys
import zlib

from ..errors import KakaoError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_BYTES = 64 * 1024 * 1024  # a file larger than this is refused before it is read
MAX_SIDE = 16384  # pixels per side
MAX_PIXELS = 40_000_000  # width * height, checked before anything is decompressed or allocated
ROW_TOLERANCE = 0.5  # lines whose tops differ by less than half a line height count as one row (left to right)


def available():
    """Raise ocr_unsupported where this OS has no engine. Checked before a capture, so nothing is clicked for it."""
    if sys.platform not in ("darwin", "win32"):
        raise KakaoError("ocr_unsupported", "text recognition works on macOS and Windows only")


def engine_for(platform=None):
    """(name, engine) for this OS. engine(path, size) returns [(text, confidence or None, (x, y, w, h) or None)]
    with the box in image pixels, origin top left."""
    platform = platform or sys.platform
    if platform == "darwin":
        from .vision import recognize as vision
        return "vision", vision
    if platform == "win32":
        from .winocr import recognize as winrt
        return "windows_ocr", winrt
    raise KakaoError("ocr_unsupported", "text recognition works on macOS and Windows only")


def korean(platform=None):
    """(ok, detail) for doctor: whether this OS's engine reads Korean, ok None when that could not be told, or None
    where there is no engine. Never raises."""
    platform = platform or sys.platform
    try:
        if platform == "darwin":
            from .vision import reads
            return (True, "Vision reads ko-KR") if reads("ko-KR") else (False, "Vision on this Mac cannot read ko-KR; "
                                                                         "Korean needs macOS 13 or later")
        if platform == "win32":
            from .winocr import reads
            return (True, "the Korean OCR language pack is installed") if reads("ko") else (
                False, "no Korean OCR language pack: Settings > Time & language > Language > Korean > Optional "
                "features (or Add-WindowsCapability -Online -Name Language.OCR~~~ko-KR~0.0.1.0)")
    except Exception as e:  # doctor reports, it never fails on a probe
        return None, f"unknown ({type(e).__name__}: {e})"
    return None


def size_probe(platform=None):
    """A platform reader of (width, height) for formats image_size does not parse (HEIC, WebP, TIFF ...), or None.
    macOS asks ImageIO for the header properties without decoding the pixels."""
    if (platform or sys.platform) == "darwin":
        from .vision import pixel_size
        return pixel_size
    return None


def image_size(path):
    """(width, height) from a PNG, JPEG or GIF header without decoding, or None for another or a damaged format."""
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
    if head[:8] == PNG_SIGNATURE:
        return struct.unpack(">II", head[16:24]) if head[12:16] == b"IHDR" and len(head) >= 24 else None
    if head[:6] in (b"GIF87a", b"GIF89a") and len(head) >= 10:
        return struct.unpack("<HH", head[6:10])
    if head[:2] == b"\xff\xd8":
        pos = 2
        while pos + 9 <= len(head):  # markers up to the first frame header (SOF0..SOF15 but DHT, JPG and DAC)
            if head[pos] != 0xFF:
                return None
            marker = head[pos + 1]
            if marker == 0xFF:
                pos += 1
                continue
            length = struct.unpack(">H", head[pos + 2:pos + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", head[pos + 5:pos + 9])
                return width, height
            if marker == 0xDA or length < 2:  # image data before any frame header
                return None
            pos += 2 + length
    return None


def check_size(width, height):
    if not width or not height:
        raise KakaoError("ocr_failed", "the image has no pixels")
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise KakaoError("image_too_large", f"{width}x{height} is over {MAX_SIDE} px a side or {MAX_PIXELS} pixels")


def read_png(data):
    """(width, height, top-down BGRA bytes) of an 8-bit, non-interlaced PNG: what agent-kakao and macOS
    screencapture write. Anything else is ocr_failed rather than a guess."""
    if data[:8] != PNG_SIGNATURE:
        raise KakaoError("ocr_failed", "the image is not a PNG")
    pos, idat, header = 8, [], None
    while pos + 8 <= len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            if len(body) != 13:
                raise KakaoError("ocr_failed", "the PNG header is damaged")
            header = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat.append(body)
        elif tag == b"IEND":
            break
        pos += 12 + length
    if not header:
        raise KakaoError("ocr_failed", "the PNG has no header")
    width, height, depth, color, _, _, interlace = header
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
    if depth != 8 or channels is None or interlace:
        raise KakaoError("ocr_failed", "only 8-bit, non-interlaced grey, RGB or RGBA PNGs can be read")
    check_size(width, height)
    stride = width * channels
    expected = (stride + 1) * height
    inflater = zlib.decompressobj()
    try:  # never inflate more than the header allows: a small file can expand to gigabytes
        raw = inflater.decompress(b"".join(idat), expected + 1)
    except zlib.error as e:
        raise KakaoError("ocr_failed", "the PNG data is damaged") from e
    if len(raw) > expected or inflater.unconsumed_tail:
        raise KakaoError("image_too_large", "the PNG data inflates beyond its declared size")
    if len(raw) < expected:
        raise KakaoError("ocr_failed", "the PNG data is short")
    pixels, prev = bytearray(), bytearray(stride)
    for y in range(height):
        kind = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride if kind else 0):  # filter 0 (what agent-kakao writes) needs no pass
            left = line[i - channels] if i >= channels else 0
            up = prev[i]
            if kind == 1:
                line[i] = (line[i] + left) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + up) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + ((left + up) >> 1)) & 0xFF
            elif kind == 4:
                corner = prev[i - channels] if i >= channels else 0
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 0xFF
            elif kind:
                raise KakaoError("ocr_failed", f"unknown PNG filter {kind}")
        pixels += line
        prev = line
    out = bytearray(width * height * 4)
    grey = channels <= 2
    out[0::4] = pixels[0 if grey else 2::channels]  # B
    out[1::4] = pixels[0 if grey else 1::channels]  # G
    out[2::4] = pixels[0::channels]  # R
    out[3::4] = pixels[channels - 1::channels] if channels in (2, 4) else b"\xff" * (width * height)
    return width, height, bytes(out)


def shape(found, engine):
    """The shared result from an engine's [(text, confidence or None, box or None)]: blank lines dropped, lines in
    reading order (rows top to bottom, left to right within a row) when every line has a box."""
    rows = []
    for text, confidence, box in found:
        text = " ".join(str(text or "").split())
        if text:
            rows.append((text, confidence, tuple(round(float(v), 1) for v in box) if box else None))
    if rows and all(box for _, _, box in rows):
        height = sorted(box[3] for _, _, box in rows)[len(rows) // 2] or 1
        rows.sort(key=lambda r: (r[2][1], r[2][0]))
        ordered, group = [], []
        for row in rows:
            if group and row[2][1] - group[0][2][1] > height * ROW_TOLERANCE:
                ordered += sorted(group, key=lambda r: r[2][0])
                group = []
            group.append(row)
        rows = ordered + sorted(group, key=lambda r: r[2][0])
    lines = [{"text": text, **({"confidence": round(float(c), 2)} if c is not None else {}),
              **({"box": list(box)} if box else {})} for text, c, box in rows]
    return {"untrusted": True, "may_be_inaccurate": True, "engine": engine, "lines": lines,
            "text": "\n".join(line["text"] for line in lines)}


def recognize(path, engine=None, probe=None):
    """Recognized text of an image file as the shared result. engine=(name, fn) replaces the platform engine and
    probe the platform size reader. Fails closed: an image whose size cannot be read is image_unreadable, and the
    size is checked before any engine decodes it. Where a probe exists (macOS ImageIO) its size is the one the
    decoder will use, so it is authoritative, and a header that disagrees with it is refused. Without one (Windows)
    the engine gets the header's size: read_png reads its own header, and BitmapDecoder's size is compared with it
    before any pixel is decoded."""
    path = pathlib.Path(path).expanduser().resolve()
    if not path.is_file():
        raise KakaoError("file_not_found", str(path))
    if path.stat().st_size > MAX_BYTES:
        raise KakaoError("image_too_large", f"the file is over {MAX_BYTES // (1024 * 1024)} MB")
    header = image_size(path)
    probe = probe or (None if engine else size_probe())
    size = probe(path) if probe else header
    if probe and header and size and tuple(header) != tuple(size):
        raise KakaoError("image_unreadable", f"the header says {header[0]}x{header[1]} but the decoder sees "
                         f"{size[0]}x{size[1]}; it was not decoded")
    if size is None:
        raise KakaoError("image_unreadable", "the image's size could not be read, so it was not decoded")
    check_size(*size)
    name, fn = engine or engine_for()
    return shape(fn(path, size), name)
