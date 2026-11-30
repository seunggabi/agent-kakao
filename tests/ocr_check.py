"""Run: python tests/ocr_check.py. OCR without KakaoTalk: the shared result (untrusted, reading order, blank lines),
the PNG reader, the CLI and MCP surface, Bridge's path gate and --ocr on screenshot and photo with fake engines, then
the real engine of this OS (Vision on macOS, Windows.Media.Ocr on Windows) on tests/fixtures/ocr_ko.png."""
import faulthandler
import json
import pathlib
import struct
import subprocess
import sys
import tempfile
import zlib

faulthandler.enable()  # a wrong WinRT vtable slot crashes without a traceback
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_kakao import cli  # noqa: E402
from agent_kakao.backends import ocr  # noqa: E402
from agent_kakao.bridge import Bridge  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402
from agent_kakao.ui import png_bytes  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/ocr_ko.png"
EXPECTED = ["안녕하세요 반갑습니다", "오늘 회의는 3시입니다", "Hello OCR test 2026"]


def code(fn):
    try:
        fn()
    except KakaoError as e:
        return e.code
    raise AssertionError("expected a KakaoError")


# Importing the OCR modules loads no framework or DLL on any OS.
lazy = subprocess.run([sys.executable, "-c", (
    "import ctypes\n"
    "def boom(*a, **k): raise AssertionError('library loaded at import')\n"
    "ctypes.CDLL = ctypes.WinDLL = boom\n"
    "import agent_kakao.backends.ocr, agent_kakao.backends.vision, agent_kakao.backends.winocr\n")],
    cwd=ROOT, capture_output=True, text=True)
assert lazy.returncode == 0, lazy.stderr

# --- Vision's language check asks respondsToSelector first: an unknown selector would abort the process ---
from agent_kakao.backends import vision  # noqa: E402 - importing loads nothing


class FakeObjC:
    def __init__(self, responds, langs=("ko-KR", "en-US")):
        self.ok, self.langs, self.sent = responds, langs, []

    def responds(self, receiver, selector):
        return self.ok

    def send(self, receiver, selector, *args, **kw):
        self.sent.append(selector)
        return self.langs

    def items(self, value):
        return list(value)

    def text(self, value):
        return value


old_mac = FakeObjC(False)
assert code(lambda: vision.check_languages(old_mac, "req", vision.LANGUAGES)) == "ocr_unavailable"
assert old_mac.sent == [], "the missing selector was never sent"
assert vision.check_languages(FakeObjC(True), "req", vision.LANGUAGES) is None
assert code(lambda: vision.check_languages(FakeObjC(True, ("en-US",)), "req", vision.LANGUAGES)) == "ocr_unavailable"

# --- shared result ---
out = ocr.shape([("  둘째   줄 ", 0.5, (10, 40, 50, 10)), ("", 1.0, (0, 0, 5, 5)), ("first", 0.91234, (10, 10, 50, 10)),
                 ("오른쪽", None, (80, 42, 30, 10)), (None, None, None)], "fake")
assert out["untrusted"] is True and out["may_be_inaccurate"] is True and out["engine"] == "fake", out
assert [line["text"] for line in out["lines"]] == ["first", "둘째 줄", "오른쪽"], out["lines"]
assert out["text"] == "first\n둘째 줄\n오른쪽"
assert out["lines"][0] == {"text": "first", "confidence": 0.91, "box": [10.0, 10.0, 50.0, 10.0]}
assert "confidence" not in out["lines"][2], "WinRT gives no confidence: none is made up"
# Without boxes the engine's order stays.
assert ocr.shape([("b", None, None), ("a", None, None)], "x")["text"] == "b\na"
assert ocr.shape([], "x") == {"untrusted": True, "may_be_inaccurate": True, "engine": "x", "lines": [], "text": ""}

# --- PNG reader: what ui.png_bytes writes (RGB, filter 0) and filtered RGBA/grey rows ---
bgra = bytes([1, 2, 3, 255, 10, 20, 30, 255, 200, 100, 50, 255, 0, 0, 0, 255])
assert ocr.read_png(png_bytes(2, 2, bgra)) == (2, 2, bgra)


def png(width, height, color, rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (ocr.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


# RGBA, rows with filters 1 (sub) and 2 (up): pixels (10,20,30,40) (11,22,33,44) / (12,24,36,48) (13,26,39,52)
rgba = png(2, 2, 6, [bytes([1, 10, 20, 30, 40, 1, 2, 3, 4]), bytes([2, 2, 4, 6, 8, 2, 4, 6, 8])])
assert ocr.read_png(rgba) == (2, 2, bytes([30, 20, 10, 40, 33, 22, 11, 44, 36, 24, 12, 48, 39, 26, 13, 52]))
# Grey with filter 4 (Paeth) and 3 (average).
grey = png(2, 2, 0, [bytes([4, 100, 5]), bytes([3, 10, 10])])
w, h, px = ocr.read_png(grey)
assert px[0:4] == bytes([100, 100, 100, 255]) and px[4:8] == bytes([105, 105, 105, 255]), px
assert px[8:12] == bytes([60, 60, 60, 255]) and px[12:16] == bytes([92, 92, 92, 255]), px
assert ocr.read_png(FIXTURE.read_bytes())[:2] == (900, 300)
# Size limits come before any allocation: an oversized header, and a zlib bomb whose header looks small.
assert code(lambda: ocr.read_png(png(100000, 1, 2, []))) == "image_too_large"
assert code(lambda: ocr.read_png(png(7000, 7000, 2, []))) == "image_too_large", "over the pixel budget"
bomb = png(2, 2, 0, [b"\x00" * 50_000_000])  # 50 MB of zeros compresses to about 50 KB
assert len(bomb) < 100_000 and code(lambda: ocr.read_png(bomb)) == "image_too_large"
assert code(lambda: ocr.read_png(png(2, 2, 0, [b"\x00" * 7]))) == "image_too_large", "one byte too many"
with tempfile.TemporaryDirectory() as tmp:
    big = pathlib.Path(tmp) / "big.png"
    big.write_bytes(png(20000, 10, 2, []))
    assert code(lambda: ocr.recognize(big, engine=("x", lambda p, s: []))) == "image_too_large", "checked before the engine"
    huge = pathlib.Path(tmp) / "huge.jpg"
    with open(huge, "wb") as f:
        f.truncate(ocr.MAX_BYTES + 1)
    assert code(lambda: ocr.recognize(huge, engine=("x", lambda p, s: []))) == "image_too_large"
# Other formats: the size comes from the header (JPEG frame header, GIF screen) or the platform probe, else refused.
def jpeg(width, height, app=b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"):
    return b"\xff\xd8" + app + b"\xff\xc2" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00\xff\xd9"


with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    cases = {"a.jpg": (jpeg(640, 480), (640, 480)), "b.jpg": (jpeg(3, 2, app=b""), (3, 2)),
             "c.gif": (b"GIF89a" + struct.pack("<HH", 300, 200) + b"\x00" * 8, (300, 200)),
             "d.heic": (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40, None), "e.jpg": (b"\xff\xd8\xff\xda\x00\x02", None)}
    for name, (data, size) in cases.items():
        (tmp / name).write_bytes(data)
        assert ocr.image_size(tmp / name) == size, (name, ocr.image_size(tmp / name))
    fake = ("x", lambda p, s: [("t", None, None)])
    assert ocr.recognize(tmp / "a.jpg", engine=fake)["text"] == "t"
    for name in ("d.heic", "e.jpg"):  # unknown size: fail closed, the engine never sees it
        assert code(lambda: ocr.recognize(tmp / name, engine=fake)) == "image_unreadable", name
        assert code(lambda: ocr.recognize(tmp / name, engine=fake, probe=lambda p: None)) == "image_unreadable"
    assert ocr.recognize(tmp / "d.heic", engine=fake, probe=lambda p: (100, 100))["text"] == "t", "the probe answers"
    # A header that lies: the decoder's size is the one checked, and a disagreement is refused before any decode.
    sizes = []
    spy = ("x", lambda p, s: sizes.append(s) or [])
    assert ocr.recognize(tmp / "a.jpg", engine=spy, probe=lambda p: (640, 480))["lines"] == [] and sizes == [(640, 480)]
    for name, real in (("a.jpg", (9000, 9000)), ("c.gif", (20000, 10)), ("c.gif", (301, 200))):
        assert code(lambda: ocr.recognize(tmp / name, engine=spy, probe=lambda p: real)) == "image_unreadable", (name, real)
    assert sizes == [(640, 480)], "the engine never ran on a lying header"
    assert code(lambda: ocr.recognize(tmp / "d.heic", engine=fake, probe=lambda p: (20000, 10))) == "image_too_large"
    (tmp / "big.jpg").write_bytes(jpeg(20000, 300))
    assert code(lambda: ocr.recognize(tmp / "big.jpg", engine=fake)) == "image_too_large"
    (tmp / "wide.gif").write_bytes(b"GIF89a" + struct.pack("<HH", 9000, 9000) + b"\x00" * 8)
    assert code(lambda: ocr.recognize(tmp / "wide.gif", engine=fake)) == "image_too_large", "over the pixel budget"
    if sys.platform == "darwin":  # ImageIO reads the size of formats the header parser does not know
        from agent_kakao.backends import vision
        assert vision.pixel_size(FIXTURE) == (900, 300) and vision.pixel_size(tmp / "d.heic") is None
        subprocess.run(["sips", "-s", "format", "heic", str(FIXTURE), "--out", str(tmp / "f.heic")], capture_output=True)
        subprocess.run(["sips", "-s", "format", "jpeg", str(FIXTURE), "--out", str(tmp / "f.jpg")], capture_output=True)
        heic = (tmp / "f.heic").is_file()  # a runner without an HEVC encoder writes no HEIC
        assert ocr.image_size(tmp / "f.jpg") == (900, 300) and (not heic or vision.pixel_size(tmp / "f.heic") == (900, 300))
        for name in ("f.jpg", "f.heic") if heic else ("f.jpg",):
            assert ocr.recognize(tmp / name)["text"].splitlines() == EXPECTED, name
        # The decode is checked against the size that was checked: a wrong one is refused, not read.
        assert code(lambda: vision.recognize(FIXTURE, (800, 300))) == "image_unreadable"
        assert code(lambda: vision.recognize(FIXTURE, None)) == "image_unreadable"
        # A JPEG whose frame header was edited to claim another size: ImageIO and the header must agree.
        lie = bytearray((tmp / "f.jpg").read_bytes())
        at = next(i for i in range(2, len(lie) - 9) if lie[i] == 0xFF and lie[i + 1] in (0xC0, 0xC2))
        lie[at + 5:at + 9] = struct.pack(">HH", 300, 20000)
        (tmp / "lie.jpg").write_bytes(bytes(lie))
        assert code(lambda: ocr.recognize(tmp / "lie.jpg")) in ("image_too_large", "image_unreadable")

for bad in (b"GIF89a", png(1, 1, 3, [b"\x00\x00"]), ocr.PNG_SIGNATURE + b"\x00" * 30):
    assert code(lambda: ocr.read_png(bad)) == "ocr_failed"

# --- engine choice and refusals ---
assert code(lambda: ocr.engine_for("linux")) == "ocr_unsupported"
assert code(lambda: ocr.recognize(ROOT / "nope.png", engine=("x", None))) == "file_not_found"
seen = []
res = ocr.recognize(FIXTURE, engine=("fake", lambda p, size: seen.append((p, size)) or [("가나", 0.8, None)]))
assert seen == [(FIXTURE.resolve(), (900, 300))] and res["text"] == "가나" and res["untrusted"] is True, (seen, res)
if sys.platform not in ("darwin", "win32"):
    assert code(ocr.available) == "ocr_unsupported"

# The Windows engine refuses to run elsewhere instead of loading a DLL.
if sys.platform != "win32":
    from agent_kakao.backends import winocr
    assert code(lambda: winocr.recognize(FIXTURE, (900, 300))) == "ocr_unsupported"
    assert code(lambda: winocr.reads("ko")) == "ocr_unsupported"

# doctor's Korean OCR probe: nothing where there is no engine, and a probe that fails is unknown, never raised.
assert ocr.korean("linux") is None
if sys.platform != "win32":
    ok, detail = ocr.korean("win32")
    assert ok is None and detail.startswith("unknown") and "ocr_unsupported" in detail, detail
from agent_kakao.backends import vision  # noqa: E402
real_reads = vision.reads
try:
    vision.reads = lambda language: (_ for _ in ()).throw(OSError("no Vision"))
    assert ocr.korean("darwin") == (None, "unknown (OSError: no Vision)")
    vision.reads = lambda language: language == "ko-KR"
    assert ocr.korean("darwin")[0] is True
    vision.reads = lambda language: False
    ok, detail = ocr.korean("darwin")
    assert ok is False and "ko-KR" in detail, detail
finally:
    vision.reads = real_reads

# --- CLI and MCP surface ---
assert "ocr" in cli.NO_LOCK, "ocr never touches KakaoTalk"
for name in ("screenshot", "photo"):
    assert any(a[0] == "--ocr" and a[1]["type"] == "boolean" for a in cli.COMMANDS[name][2]), name
    assert cli.checked(cli.COMMANDS[name][2], {"alias": "a", "ocr": True}) == {"alias": "a", "ocr": True}
    assert code(lambda: cli.checked(cli.COMMANDS[name][2], {"alias": "a", "ocr": "yes"})) == "invalid_args"
assert cli.COMMANDS["ocr"][1] and "untrusted" in cli.COMMANDS["ocr"][1]
ns = cli.parser().parse_args(["screenshot", "me", "--ocr"])
assert ns.ocr is True and cli.parser().parse_args(["photo", "me"]).ocr is False
assert cli.envelope("ocr", lambda: (_ for _ in ()).throw(KakaoError("ocr_unsupported", "x")))["error"]["retry"] == "no"


# --- Bridge: --ocr on screenshot and photo, the path gate of ocr ---
class Win:
    def chat_windows(self):
        return {"나": 1}

    def window_capture(self, hwnd):
        return 2, 2, png_bytes(2, 2, bgra)

    def newest_photo(self, hwnd):
        return 2, 2, png_bytes(2, 2, bgra)

    def read_chat(self, hwnd):
        return "[나] [오후 1:00] 사진\n"


engine_calls = []
real_engine_for = ocr.engine_for
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    cfg = tmp / "config.json"
    cfg.write_text(json.dumps({"rooms": {"me": {"title": "나"}}}), "utf-8")
    b = Bridge(win=Win(), approve=lambda t, x: True, data=tmp / "d", config=cfg, sleep=lambda s: None)
    b.sync = lambda alias: setattr(b, "current", [{"sender": "나", "time": "오후 1:00", "text": "사진"}])
    b.hwnd = lambda room: 1
    ocr.engine_for = lambda platform=None: ("fake", lambda p, size: engine_calls.append(p) or [("사진 속 글자", 0.9, None)])
    ocr.available = lambda: None
    ocr.size_probe = lambda platform=None: None  # the fake images carry their size in the header only
    try:
        plain = b.screenshot("me")
        assert "ocr" not in plain and engine_calls == [], "no OCR unless asked"
        shot = b.screenshot("me", ocr=True)
        assert shot["ocr"]["text"] == "사진 속 글자" and shot["ocr"]["untrusted"] and shot["untrusted"], shot
        assert engine_calls == [pathlib.Path(shot["path"]).resolve()]
        photo = b.photo("me", ocr=True)
        assert photo["ocr"]["lines"] == [{"text": "사진 속 글자", "confidence": 0.9}] and photo["path"].endswith(".png")
        # A failed recognition keeps the PNG and says why.
        ocr.engine_for = lambda platform=None: ("fake", lambda p, s: (_ for _ in ()).throw(KakaoError("ocr_unavailable", "no pack")))
        kept = b.screenshot("me", ocr=True)
        assert pathlib.Path(kept["path"]).is_file() and kept["ocr_error"] == {"code": "ocr_unavailable", "message": "no pack", "retry": "no"}
        assert "ocr" not in kept
        # ocr <path>: agent-kakao's own images, and the download folder unless files is false.
        ocr.engine_for = lambda platform=None: ("fake", lambda p, size: [("ok", None, None)])
        assert b.ocr(shot["path"])["text"] == "ok"
        outside = tmp / "elsewhere.png"
        outside.write_bytes(png_bytes(2, 2, bgra))
        assert code(lambda: b.ocr(outside)) == "path_not_allowed"
        assert code(lambda: b.ocr(tmp / "d" / ".." / "elsewhere.png")) == "path_not_allowed", "no escape through .."
        downloads = tmp / "dl"
        downloads.mkdir()
        (downloads / "a.jpg").write_bytes(jpeg(640, 480))
        (downloads / "notes.txt").write_text("x")
        assert code(lambda: b.ocr(downloads / "a.jpg")) == "path_not_allowed"
        cfg.write_text(json.dumps({"rooms": {"me": {"title": "나"}}, "files": True, "download_dir": str(downloads)}), "utf-8")
        assert b.ocr(downloads / "a.jpg")["untrusted"] is True
        assert code(lambda: b.ocr(downloads / "notes.txt")) == "not_an_image"
        # A folder set in download_dir keeps its subfolders; the macOS default (all of ~/Downloads) its top level only.
        (downloads / "sub").mkdir()
        (downloads / "sub" / "b.jpg").write_bytes(jpeg(64, 48))
        assert b.ocr(downloads / "sub" / "b.jpg")["untrusted"] is True
        import agent_kakao.bridge as bridge_mod
        real_folder = bridge_mod.download_folder
        bridge_mod.download_folder = lambda cfg, platform=None: (downloads, True)
        try:
            assert code(lambda: b.ocr(downloads / "sub" / "b.jpg")) == "path_not_allowed"
            assert b.ocr(downloads / "a.jpg")["untrusted"] is True
        finally:
            bridge_mod.download_folder = real_folder
        # A broad download_dir (home, Downloads, Documents or above) keeps its subfolders by default; with the opt-in
        # download_top_only it counts its top level only (#34).
        real_broad = bridge_mod.broad_folder
        bridge_mod.broad_folder = lambda folder: True
        try:
            assert b.ocr(downloads / "sub" / "b.jpg")["untrusted"] is True, "subfolders by default, as before"
            cfg.write_text(json.dumps({"rooms": {"me": {"title": "나"}}, "files": True, "download_dir": str(downloads),
                                       "download_top_only": True}), "utf-8")
            assert code(lambda: b.ocr(downloads / "sub" / "b.jpg")) == "path_not_allowed"
            assert b.ocr(downloads / "a.jpg")["untrusted"] is True
        finally:
            bridge_mod.broad_folder = real_broad
        # A file swapped while it is read is refused.
        swap = downloads / "swap.jpg"
        swap.write_bytes(jpeg(64, 48))

        def swapping(p, size):
            swap.unlink()
            swap.write_bytes(jpeg(64, 48))
            return [("ok", None, None)]
        ocr.engine_for = lambda platform=None: ("fake", swapping)
        assert code(lambda: b.ocr(swap)) == "path_not_allowed"
        ocr.engine_for = lambda platform=None: ("fake", lambda p, size: [("ok", None, None)])
        try:
            (downloads / "link.png").symlink_to(outside)
        except (OSError, NotImplementedError):
            pass  # Windows without the symlink privilege
        else:
            assert code(lambda: b.ocr(downloads / "link.png")) == "path_not_allowed", "no escape through a symlink"
        # Where there is no engine, --ocr refuses before anything is captured.
        ocr.available = lambda: (_ for _ in ()).throw(KakaoError("ocr_unsupported", "no"))
        before = sorted((tmp / "d" / "screens").iterdir())
        assert code(lambda: b.screenshot("me", ocr=True)) == "ocr_unsupported"
        assert sorted((tmp / "d" / "screens").iterdir()) == before, "nothing was captured"
        # Through the CLI the capture runs under the UI lock and recognition after it is released.
        ocr.available = lambda: None
        held, during = [], []

        class Lock:
            def __enter__(self):
                held.append(True)

            def __exit__(self, *exc):
                held.pop()
        b.lock = Lock
        ocr.engine_for = lambda platform=None: ("fake", lambda p, s: during.append(bool(held)) or [("글", None, None)])
        for name in ("screenshot", "photo"):
            out = cli.locked(b, name, lambda: cli.COMMANDS[name][3](b, {"alias": "me", "ocr": True}))()
            assert out["ocr"]["text"] == "글" and during[-1] is False, (name, during)
        assert b.deferred_ocr is None, "the queue is gone after the command"
        assert len(during) == 2 and b.screenshot("me", ocr=True)["ocr"]["text"] == "글", "a direct call recognizes inline"
    finally:
        ocr.engine_for = real_engine_for
        import importlib
        importlib.reload(ocr)

# --- the real engine of this OS on the fixture: a rendered Korean and English text, no chat content ---
if sys.platform in ("darwin", "win32"):
    from agent_kakao.backends import ocr  # noqa: E402,F811 - the reloaded module
    try:
        real = ocr.recognize(FIXTURE)
    except KakaoError as e:
        if e.code != "ocr_unavailable":
            raise
        # A runner without the Korean language pack (Windows Server images) still proved the engine loads and
        # answers with the documented code.
        print(f"agent-kakao ocr check: real engine unavailable here ({e})")
        if sys.platform == "darwin":
            raise
        # Still drive the whole WinRT path (bitmap, async result, lines, words) with the English engine if present.
        from agent_kakao.backends import winocr
        try:
            english = ocr.shape(winocr.recognize(FIXTURE, (900, 300), language="en-US"), "windows_ocr")
        except KakaoError as e2:
            assert e2.code == "ocr_unavailable", e2
            print("agent-kakao ocr check: no en-US OCR either")
        else:
            print(f"agent-kakao ocr check: windows_ocr en-US read {english['text']!r}")
            assert "Hello OCR test 2026" in english["text"], english
            # Wider than the engine's MaxImageDimension (well under 16000): refused before the bitmap is made.
            with tempfile.TemporaryDirectory() as tmp:
                wide = pathlib.Path(tmp) / "wide.png"
                wide.write_bytes(png_bytes(16000, 1, b"\xff" * 64000))
                assert code(lambda: winocr.recognize(wide, (16000, 1), language="en-US")) == "image_too_large"
    else:
        got = [line["text"] for line in real["lines"]]
        print(f"agent-kakao ocr check: {real['engine']} read {got}")
        assert real["untrusted"] is True and all(line.get("box") for line in real["lines"]), real
        if sys.platform == "darwin":
            assert got == EXPECTED, got
        else:  # Windows may space Hangul differently; the words must be there
            flat = real["text"].replace(" ", "")
            assert all(e.replace(" ", "") in flat for e in EXPECTED), got
    korean = ocr.korean()
    print(f"agent-kakao ocr check: korean probe {korean}")
    assert korean and korean[0] in (True, False), korean
    if sys.platform == "darwin":
        assert korean[0] is True, "the fixture was read in Korean above"

# --- Windows: JPEG (or anything not a PNG read_png reads) through BitmapDecoder, sizes checked before decoding ---
if sys.platform == "win32":
    from agent_kakao.backends import winocr  # noqa: F811
    lang = "ko" if winocr.reads("ko") else "en-US" if winocr.reads("en-US") else None
    # IsLanguageSupported (doctor) agrees with TryCreateFromLanguage (recognize).
    try:  # a PC with the Korean pack reads the fixture; one without it says ocr_unavailable
        winocr.recognize(FIXTURE, (900, 300))
        got = None
    except KakaoError as e:
        got = e.code
    assert (lang == "ko") == (got != "ocr_unavailable"), (lang, got)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        jpg = tmp / "f.jpg"

        def quote(p):
            return "'" + str(p).replace("'", "''") + "'"
        script = (f"Add-Type -AssemblyName System.Drawing; $i = [System.Drawing.Image]::FromFile({quote(FIXTURE)}); "
                  f"$i.Save({quote(jpg)}, [System.Drawing.Imaging.ImageFormat]::Jpeg); $i.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True,
                       capture_output=True, timeout=120)
        assert ocr.image_size(jpg) == (900, 300)
        # The decoder's size is compared with the checked one, and limits come before any pixel is decoded; neither
        # needs a language pack, as the engine is created after the bitmap.
        assert code(lambda: winocr.recognize(jpg, (800, 300))) == "image_unreadable"
        lie = bytearray(jpg.read_bytes())
        at = next(i for i in range(2, len(lie) - 9) if lie[i] == 0xFF and 0xC0 <= lie[i + 1] <= 0xC2)
        lie[at + 5:at + 9] = struct.pack(">HH", 300, 16000)  # within MAX_SIDE, over MaxImageDimension
        (tmp / "lie.jpg").write_bytes(bytes(lie))
        assert ocr.image_size(tmp / "lie.jpg") == (16000, 300)
        assert code(lambda: ocr.recognize(tmp / "lie.jpg")) == "image_too_large"
        lie[at + 5:at + 9] = struct.pack(">HH", 300, 20000)  # over MAX_SIDE: refused from the header alone
        (tmp / "huge.jpg").write_bytes(bytes(lie))
        assert code(lambda: ocr.recognize(tmp / "huge.jpg", engine=("x", None))) == "image_too_large"
        if lang:
            text = ocr.shape(winocr.recognize(jpg, (900, 300), language=lang), "windows_ocr")["text"]
            print(f"agent-kakao ocr check: windows_ocr {lang} read the JPEG as {text!r}")
            if lang == "ko":
                assert all(e.replace(" ", "") in text.replace(" ", "") for e in EXPECTED), text
            else:
                assert "Hello OCR test 2026" in text, text
        else:
            assert code(lambda: winocr.recognize(jpg, (900, 300))) == "ocr_unavailable"
            print("agent-kakao ocr check: no OCR language here; the JPEG decoded but was not read")
print("agent-kakao ocr check ok")
