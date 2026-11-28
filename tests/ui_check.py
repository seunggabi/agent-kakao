"""Run: python tests/ui_check.py. Pixel helpers on synthetic captures; no screen, no KakaoTalk."""
from agent_kakao import ui

W, H = 200, 160
BG, YELLOW, WHITE, INK = (224, 206, 186), (0, 229, 254), (255, 255, 255), (40, 40, 40)  # BGR


def canvas(fill):
    return [[fill] * W for _ in range(H)]


def paint(img, left, top, right, bottom, color):
    for y in range(top, bottom):
        for x in range(left, right):
            img[y][x] = color


def raw(img):
    return b"".join(bytes(p) + b"\xff" for row in img for p in row)


chat = canvas(BG)
paint(chat, 120, 20, 190, 40, YELLOW)    # older own bubble
paint(chat, 10, 60, 80, 80, WHITE)       # someone else's bubble, left side
paint(chat, 100, 110, 190, 140, YELLOW)  # last own bubble
assert ui.last_own_bubble(W, H, raw(chat), W // 3) == (100, 110, 189, 139)
assert ui.last_own_bubble(W, H, raw(canvas(BG)), W // 3) is None

menu = canvas(BG)
paint(menu, 20, 10, 130, 150, WHITE)
for i, top in enumerate((20, 44, 68, 92)):
    paint(menu, 32, top, 32 + (18 if i != 2 else 60), top + 10, INK)  # item text
paint(menu, 118, 70, 122, 76, INK)       # chevron on the third item
rows = ui.menu_rows(W, H, raw(menu), 20, 130, 10, 150)
assert [r[2] for r in rows] == [False, False, True, False], rows
assert ui.menu_box(W, H, raw(menu), 24) == (10, 150)
assert ui.bright_run(W, raw(menu), 12, 24) == (20, 129)
px = raw(chat)
assert ui.nothing_below(W, H, px, 139, BG), "the last bubble has only background below"
assert not ui.nothing_below(W, H, px, 40, BG), "a bubble higher up has more below"

bar = canvas(WHITE)
paint(bar, 120, 10, 180, 38, YELLOW)
assert ui.button_box(W, H, raw(bar), 100, 0, W, 50) == (120, 10, 180, 38)
assert ui.button_box(W, H, raw(chat), 100, 0, W, H) is None, "two bubbles are not one button"
print("agent-kakao ui check ok")

import struct  # noqa: E402
import zlib  # noqa: E402

png = ui.png_bytes(2, 1, bytes((0, 0, 255, 255, 255, 0, 0, 255)))  # red, blue
assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (2, 1)
idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
assert zlib.decompress(idat) == bytes((0, 255, 0, 0, 0, 0, 255)), "BGRA becomes RGB rows"
print("agent-kakao png check ok")

rows = [(t, t) for t in (412, 447, 471, 506, 530, 554, 589, 613)]
groups = ui.menu_groups(rows)
assert [len(g) for g in groups] == [1, 2, 3, 2] and ui.LIST_MENUS[(1, 2, 3, 2)]["read"] == (2, 1)
channel = [(t, t) for t in (412, 447, 482, 506, 530, 565, 589)]
assert tuple(len(g) for g in ui.menu_groups(channel)) == (1, 1, 3, 2) and "leave" in ui.LIST_MENUS[(1, 1, 3, 2)]
print("agent-kakao list menu check ok")
