"""Screen-level helpers for actions KakaoTalk only offers in its right-click menu (edit, delete).

The chat list is drawn by KakaoTalk itself, so bubbles and menu items are not in the accessibility tree.
These helpers read pixels and press the real mouse. ponytail: tuned for the default light theme at 100% scale.
"""
import ctypes
import struct
import time
from ctypes import wintypes as w



class Screen:
    def __init__(self):
        self.u = u = ctypes.WinDLL("user32", use_last_error=True)
        self.g = g = ctypes.WinDLL("gdi32", use_last_error=True)
        u.GetDC.restype = w.HDC
        u.GetDC.argtypes = [w.HWND]
        u.ReleaseDC.argtypes = [w.HWND, w.HDC]
        u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        u.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
        g.CreateCompatibleDC.restype = w.HDC
        g.CreateCompatibleDC.argtypes = [w.HDC]
        g.CreateCompatibleBitmap.restype = w.HBITMAP
        g.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
        g.SelectObject.restype = w.HGDIOBJ
        g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
        g.StretchBlt.argtypes = [w.HDC] + [ctypes.c_int] * 4 + [w.HDC] + [ctypes.c_int] * 4 + [w.DWORD]
        g.SetStretchBltMode.argtypes = [w.HDC, ctypes.c_int]
        g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
        g.DeleteObject.argtypes = [w.HGDIOBJ]
        g.DeleteDC.argtypes = [w.HDC]

    def grab(self, left, top, right, bottom, scale=1):
        """Return (width, height, BGRA bytes top-down) of a screen rectangle, optionally enlarged."""
        width, height = (right - left) * scale, (bottom - top) * scale
        screen = self.u.GetDC(None)
        mem = self.g.CreateCompatibleDC(screen)
        bmp = self.g.CreateCompatibleBitmap(screen, width, height)
        old = self.g.SelectObject(mem, bmp)
        try:
            self.g.SetStretchBltMode(mem, 3)  # COLORONCOLOR keeps glyph edges sharp
            self.g.StretchBlt(mem, 0, 0, width, height, screen, left, top, right - left, bottom - top, 0x00CC0020)
            header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            info = ctypes.create_string_buffer(header + b"\0" * 16)
            pixels = ctypes.create_string_buffer(width * height * 4)
            self.g.GetDIBits(mem, bmp, 0, height, pixels, info, 0)
            return width, height, pixels.raw
        finally:
            self.g.SelectObject(mem, old)
            self.g.DeleteObject(bmp)
            self.g.DeleteDC(mem)
            self.u.ReleaseDC(None, screen)

    def cursor(self):
        saved = w.POINT()
        self.u.GetCursorPos(ctypes.byref(saved))
        return saved.x, saved.y

    def move(self, x, y):
        self.u.SetCursorPos(x, y)

    def click(self, x, y, right=False):
        """Press the real mouse at a screen point. The cursor stays there: moving it away closes a submenu,
        so callers put it back once their whole action is done."""
        down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
        self.u.SetCursorPos(x, y)
        time.sleep(0.05)
        self.u.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.05)
        self.u.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.05)

    def press(self, key):
        self.u.keybd_event(key, 0, 0, 0)
        time.sleep(0.03)
        self.u.keybd_event(key, 0, 2, 0)


def is_own_bubble(b, g, r):
    """KakaoTalk's own-message yellow (254, 229, 0), or its darker tone while selected (172, 156, 4).
    ponytail: default theme only. Another theme fails as bubble_not_found; add its color here."""
    return r > 150 and g > 120 and b < 50 and r >= g


def last_own_bubble(width, height, bgra, min_x):
    """Find the lowest own-message bubble in a capture of the chat list.

    Returns (left, top, right, bottom) in capture pixels, or None. A bubble is a run of rows that hold a
    wide stretch of bubble color right of min_x; the lowest such run is the last message on screen.
    """
    def row_span(y):
        xs = [x for x in range(min_x, width) if is_own_bubble(*bgra[(y * width + x) * 4:(y * width + x) * 4 + 3])]
        return (xs[0], xs[-1]) if len(xs) >= 20 else None

    bottom = None
    for y in range(height - 1, -1, -1):
        span = row_span(y)
        if span and bottom is None:
            bottom, left, right = y, *span
        elif span:
            left, right = min(left, span[0]), max(right, span[1])
        elif bottom is not None:
            return left, y + 1, right, bottom
    return None


def nothing_below(width, height, bgra, bottom, background):
    """True when every row under a bubble is plain background, so the bubble is the last thing in the chat.
    A scrolled-up chat has more bubbles below. The rightmost 16 columns hold the scrollbar and are skipped."""
    selected = (152, 141, 127)  # BGR of the gray band a read's select-all leaves around messages

    def near(px):
        return any(all(abs(a - b) <= 12 for a, b in zip(px, ref)) for ref in (background, selected))
    return all(near(pixel(bgra, width, x, y)) for y in range(bottom + 3, height - 2) for x in range(0, width - 16, 2))


def button_box(width, height, bgra, left, top, right, bottom):
    """The bounding box of own-yellow pixels in a region, or None when they do not form one button-sized block."""
    points = [(x, y) for y in range(top, bottom) for x in range(left, right) if is_own_bubble(*pixel(bgra, width, x, y))]
    if not points:
        return None
    xs, ys = [x for x, _ in points], [y for _, y in points]
    box = (min(xs), min(ys), max(xs) + 1, max(ys) + 1)
    w_, h_ = box[2] - box[0], box[3] - box[1]
    # A button is 40-120 px wide, 20-50 px tall and nearly solid; scattered yellow is not a button.
    if not (40 <= w_ <= 120 and 20 <= h_ <= 50 and len(points) >= 0.6 * w_ * h_):
        return None
    return box


def last_bubble(width, height, bgra):
    """The lowest message bubble of anyone: own yellow on the right, or white on the left."""
    def kind(px):
        if is_own_bubble(*px):
            return "own"
        if min(px) >= 250:
            return "other"
        return None

    def row_span(y):
        found = {}
        for x in range(0, width - 16):
            k = kind(pixel(bgra, width, x, y))
            if k:
                found.setdefault(k, []).append(x)
        # A bubble is narrower than the list; a light theme would make whole rows "white".
        spans = {k: (xs[0], xs[-1]) for k, xs in found.items() if len(xs) >= 20 and xs[-1] - xs[0] < 0.8 * width}
        return next(iter(spans.items()), None)

    bottom = None
    for y in range(height - 1, -1, -1):
        span = row_span(y)
        if span and bottom is None:
            bottom, which, (left, right) = y, span[0], span[1]
        elif span and span[0] == which:
            left, right = min(left, span[1][0]), max(right, span[1][1])
        elif bottom is not None:
            return left, y + 1, right, bottom
    return None


def menu_groups(rows, gap=30):
    """Split menu rows into the groups separators make: the step between items is ~24px, across a separator ~35px."""
    groups = []
    for row in rows:
        if groups and row[0] - groups[-1][-1][0] <= gap:
            groups[-1].append(row)
        else:
            groups.append([row])
    return groups


# Chat-list right-click menus by group sizes. Positions are (group, item).
LIST_MENUS = {
    (1, 2, 3, 2): {"kind": "chat", "rename": (1, 0), "pin": (1, 1), "mute": (2, 0), "read": (2, 1), "hide": (3, 1)},
    (1, 1, 3, 2): {"kind": "channel", "pin": (1, 0), "mute": (2, 0), "read": (2, 1), "leave": (3, 1)},
    (1, 3, 3, 1): {"kind": "chat", "rename": (1, 0), "pin": (1, 1), "mute": (2, 0), "read": (2, 1), "leave": (3, 0)},  # open chat
    "channel_favourite": {"kind": "channel", "pin": (1, 0), "mute": (2, 0), "read": (2, 1), "leave": (3, 1)},
}


def chips(width, bgra, y, start=60):
    """Filter chips on one pixel row: (left, right, selected). Chips are light-grey pills on white; the selected one
    is near-black. Small ones (the add-folder button) are left out."""
    found, left = [], None
    for x in range(start, width):
        px = pixel(bgra, width, x, y)
        on = min(px) < 250
        if on and left is None:
            left, dark = x, 0
        if on:
            dark += max(px) < 60
        if not on and left is not None:
            if x - left >= 40:
                found.append((left, x, dark > (x - left) // 3))
            left = None
    return found


def confirm_box(width, height, bgra):
    """KakaoTalk's in-window confirmation: a light box over a dimmed window, with two buttons along its bottom
    separated by a thin vertical line. Returns (left, top, right, bottom, button_y) in capture pixels, or None."""
    def light(px):
        return min(px) >= 220  # the box and its faint separator lines; the dimmed window is darker

    mid = width // 2
    for x in (mid - 110, mid - 100, mid - 90):
        best, start = None, None
        for y in range(height + 1):
            on = y < height and light(pixel(bgra, width, x, y))
            if on and start is None:
                start = y
            elif not on and start is not None:
                if best is None or y - start > best[1] - best[0]:
                    best = (start, y)
                start = None
        if not best or not 120 <= best[1] - best[0] <= 300:
            continue
        top, bottom = best[0], best[1] - 1
        left = right = x
        while left > 0 and light(pixel(bgra, width, left - 1, top + 8)):
            left -= 1
        while right < width - 1 and light(pixel(bgra, width, right + 1, top + 8)):
            right += 1
        if not 200 <= right - left <= 340 or left < 3 or right > width - 4:
            continue
        if min(pixel(bgra, width, left - 3, (top + bottom) // 2)) >= 200:
            continue  # not dimmed around it: not a modal box
        centre = (left + right) // 2
        split = any(max(pixel(bgra, width, cx, y)) < 240 for y in range(bottom - 35, bottom - 8)
                    for cx in range(centre - 3, centre + 4))
        if split:
            return left, top, right, bottom, bottom - 20
    return None


def pick_menu(width, height, bgra, at, probes=range(10, 20)):
    """The context menu in a capture whose click point is (10, at): the bright box that starts at the click, measured
    from just below the click (a menu that opens down) or just above it (one that opens up), with its left edge just
    right of the click. Measuring from the click keeps long white areas elsewhere (empty list space) out.
    Returns ((top, bottom), probe, left, right) or None."""
    for opens_down in (True, False):
        start = at + 4 if opens_down else at - 4
        if not 0 <= start < height:
            continue
        for c in probes:
            if not bright(pixel(bgra, width, c, start)):
                continue
            top, bottom = bright_column(height, width, bgra, c, start)
            edge = top if opens_down else bottom
            if abs(edge - at) > 10 or not 40 <= bottom - top <= 500:
                continue
            left, right = bright_run(width, bgra, top + 3, c)
            if 3 <= left <= 16 and 60 <= right - left < 250:
                return (top, bottom), c, left, right
    return None

def bright(px):
    return min(px) >= 215


def dark(px):
    return max(px) < 150


def pixel(bgra, width, x, y):
    i = (y * width + x) * 4
    return bgra[i:i + 3]


def menu_box(width, height, bgra, x):
    """The popup menu's top and bottom in a capture: the bright vertical run through column x that is tallest."""
    best, start = None, None
    for y in range(height + 1):
        on = y < height and bright(pixel(bgra, width, x, y))
        if on and start is None:
            start = y
        elif not on and start is not None:
            if best is None or y - start > best[1] - best[0]:
                best = (start, y)
            start = None
    return best


def menu_rows(width, height, bgra, left, right, top, bottom):
    """Item bands inside a menu: runs of rows holding dark text pixels. Each band is (top, bottom, has_arrow),
    where has_arrow marks the submenu chevron at the right edge."""
    lines = [y for y in range(top, bottom) if any(dark(pixel(bgra, width, x, y)) for x in range(left + 4, right - 4))]
    bands = []
    for y in lines:
        if bands and y - bands[-1][1] <= 4:  # Korean glyphs have blank rows inside; keep one band per item
            bands[-1][1] = y + 1
        else:
            bands.append([y, y + 1])
    rows = []
    for start, end in bands:
        columns = sorted({x for x in range(left + 4, right - 4) for y in range(start, end) if dark(pixel(bgra, width, x, y))})
        clusters = [[columns[0], columns[0]]]
        for x in columns[1:]:
            if x - clusters[-1][1] > 6:
                clusters.append([x, x])
            else:
                clusters[-1][1] = x
        last = clusters[-1]
        # The chevron is a narrow mark set apart near the right edge; a glyph is wider.
        arrow = len(clusters) > 1 and last[1] - last[0] <= 6 and last[0] > right - 30
        rows.append((start, end, arrow))
    return rows


def text_width(width, bgra, left, right, top, bottom):
    xs = [x for x in range(left, right) for y in range(top, bottom) if dark(pixel(bgra, width, x, y))]
    return (max(xs) - min(xs)) if xs else 0


def bright_run(width, bgra, y, x):
    """Left and right ends of the bright horizontal run through (x, y)."""
    left = right = x
    while left > 0 and bright(pixel(bgra, width, left - 1, y)):
        left -= 1
    while right < width - 1 and bright(pixel(bgra, width, right + 1, y)):
        right += 1
    return left, right


def bright_column(height, width, bgra, x, y):
    """Top and bottom ends of the bright vertical run through (x, y)."""
    top = bottom = y
    while top > 0 and bright(pixel(bgra, width, x, top - 1)):
        top -= 1
    while bottom < height - 1 and bright(pixel(bgra, width, x, bottom + 1)):
        bottom += 1
    return top, bottom + 1


def window_capture(hwnd):
    """(width, height, BGRA) of a window via PrintWindow, which also works when other windows cover it."""
    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    u.GetDC.restype = w.HDC
    u.GetDC.argtypes = [w.HWND]
    u.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
    g.CreateCompatibleDC.restype = w.HDC
    g.CreateCompatibleBitmap.restype = w.HBITMAP
    g.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype = w.HGDIOBJ
    g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
    g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
    g.CreateCompatibleDC.argtypes = [w.HDC]
    g.DeleteObject.argtypes = [w.HGDIOBJ]
    g.DeleteDC.argtypes = [w.HDC]
    u.ReleaseDC.argtypes = [w.HWND, w.HDC]
    rect = w.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    screen = u.GetDC(None)
    mem = g.CreateCompatibleDC(screen)
    bmp = g.CreateCompatibleBitmap(screen, width, height)
    old = g.SelectObject(mem, bmp)
    try:
        u.PrintWindow(hwnd, mem, 2)  # PW_RENDERFULLCONTENT
        info = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0) + b"\0" * 16)
        pixels = ctypes.create_string_buffer(width * height * 4)
        g.GetDIBits(mem, bmp, 0, height, pixels, info, 0)
        return width, height, pixels.raw
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(None, screen)


def png_bytes(width, height, bgra):
    """Encode BGRA pixels as an RGB PNG with the standard library."""
    import zlib

    rows = bytearray()
    for y in range(height):
        rows.append(0)
        line = bgra[y * width * 4:(y + 1) * width * 4]
        for x in range(0, len(line), 4):
            rows += bytes((line[x + 2], line[x + 1], line[x]))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b"")


def last_block(width, height, bgra, background, min_w=60, min_h=40):
    """The lowest block of content (a photo, a bubble) in a chat-list capture: rows with a wide run of pixels that
    differ from the background. Returns (left, top, right, bottom) or None."""
    def differs(px):
        return any(abs(a - b) > 24 for a, b in zip(px, background))

    def span(y):
        xs = [x for x in range(0, width - 16, 2) if differs(pixel(bgra, width, x, y))]
        return (xs[0], xs[-1]) if len(xs) * 2 >= min_w else None

    bottom = None
    for y in range(height - 1, -1, -1):
        s = span(y)
        if s and bottom is None:
            bottom, left, right = y, s[0], s[1]
        elif s:
            left, right = min(left, s[0]), max(right, s[1])
        elif bottom is not None:
            if bottom - y >= min_h:
                return left, y + 1, right + 2, bottom + 1
            bottom = None
    return None
