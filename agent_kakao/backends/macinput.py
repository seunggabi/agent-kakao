"""The one place the macOS backend posts a mouse click. Everything else drives KakaoTalk through AX actions; a few
controls have no action and take only a real click: the "view all" strip of a long message (a click) and a photo
(a double click opens the viewer). click_element() refuses, clicking nothing, unless the app is in front, the target
is on screen inside the focused window and a system-wide hit-test at the click point lands on the target itself. It
posts one left click or one double click, puts the pointer back and returns.

Frameworks load on first use, so this module imports anywhere. Signatures are from the macOS SDK headers
(CoreGraphics CGEvent.h, CGEventTypes.h, CGRemoteOperation.h; HIServices AXUIElement.h), quoted next to each one.

Coordinates: one space for AX and for events, so an AX frame centre is the point to post at.
- AXAttributeConstants.h, kAXPositionAttribute: "0,0 is the top-left corner of the screen that displays the menu
  bar. The value of the horizontal axis increases to the right. The value of the vertical axis increases downward.
  Units are points."
- AXUIElement.h, AXUIElementCopyElementAtPosition: "Returns the accessibility object at the specified position in
  top-left relative screen coordinates."
- CGEvent.h: CGEventCreateMouseEvent takes "the position of the mouse cursor in global coordinates"; CGEventGetLocation
  returns "the location of an event in global display coordinates", while CGEventGetUnflippedLocation is the one
  "relative to the lower-left corner of the main display", so the global space is top-left based on the main display.
- CGRemoteOperation.h, CGWarpMouseCursorPosition: "Move the mouse cursor to the desired position in global display
  coordinates without generating events."
The main display is the one with the menu bar, so all four name the same top-left-origin global space in points."""
import ctypes
import math
import sys
import threading
import time
from ctypes import POINTER, byref, c_float, c_int32, c_int64, c_uint32
from ctypes import c_void_p as P
from . import ax
from .ax import CGPoint
from ..errors import KakaoError

# CGEventTypes.h: "typedef CF_ENUM(uint32_t, CGEventType)" with "kCGEventLeftMouseDown = NX_LMOUSEDOWN,",
# "kCGEventLeftMouseUp = NX_LMOUSEUP,"; IOLLEvent.h: "#define NX_LMOUSEDOWN 1", "#define NX_LMOUSEUP 2".
LEFT_DOWN, LEFT_UP = 1, 2
LEFT_BUTTON = 0  # CGEventTypes.h: "typedef CF_ENUM(uint32_t, CGMouseButton) {" "kCGMouseButtonLeft = 0,"
HID_TAP = 0  # CGEventTypes.h: "typedef CF_ENUM(uint32_t, CGEventTapLocation) {" "kCGHIDEventTap = 0,"
# CGEventTypes.h, in "typedef CF_ENUM(uint32_t, CGEventField) {": "kCGMouseEventClickState = 1," under "Key to access an
# integer field that contains the mouse button click state. A click state of 1 represents a single click. A click
# state of 2 represents a double-click."
CLICK_STATE = 1
PARENT_DEPTH = 3  # how far up AXParent a hit element may sit below the target
EDGE = 2.0  # a click point stays at least this many points inside the element's edges
MAX_POINTS = 5  # candidate click points per call
CENTRE = (0.5, 0.5)
# Posted events are delivered after CGEventPost returns, so a warp right away runs first and the click then leaves the
# pointer on the control. Hovering a chat row swaps its time label for quick-action buttons, so a pointer left on the
# newest photo hid its time from every later read (#53). The restore waits up to this long for the pointer to arrive.
SETTLE_S = 0.5
STAY_S = 0.08  # the pointer must still be at the click point this much later

_I = None
_I_LOCK = threading.Lock()


class _Input:
    def __init__(self):
        if sys.platform != "darwin":
            raise KakaoError("unsupported_platform", "mouse input through CoreGraphics exists on macOS only")
        fw = "/System/Library/Frameworks/{0}.framework/{0}"
        self.AS = AS = ctypes.CDLL(fw.format("ApplicationServices"))
        self.CG = CG = ctypes.CDLL(fw.format("CoreGraphics"))
        for lib, name, res, args in (
                # AXUIElement.h: "extern AXError AXUIElementCopyElementAtPosition (AXUIElementRef application, float x,
                # float y, AXUIElementRef __nullable * __nonnull CF_RETURNS_RETAINED element);"
                (AS, "AXUIElementCopyElementAtPosition", c_int32, [P, c_float, c_float, POINTER(P)]),
                # AXUIElement.h: "extern AXUIElementRef AXUIElementCreateSystemWide (void);"
                (AS, "AXUIElementCreateSystemWide", P, []),
                # CGEvent.h: "CG_EXTERN CGEventRef __nullable CGEventCreate(CGEventSourceRef __nullable source)"
                (CG, "CGEventCreate", P, [P]),
                # CGEvent.h: "CG_EXTERN CGPoint CGEventGetLocation(CGEventRef __nullable event)"
                (CG, "CGEventGetLocation", CGPoint, [P]),
                # CGEvent.h: "CG_EXTERN CGEventRef __nullable CGEventCreateMouseEvent(
                # CGEventSourceRef __nullable source, CGEventType mouseType, CGPoint mouseCursorPosition,
                # CGMouseButton mouseButton)"
                (CG, "CGEventCreateMouseEvent", P, [P, c_uint32, CGPoint, c_uint32]),
                # CGEvent.h: "CG_EXTERN void CGEventSetIntegerValueField(CGEventRef __nullable event,
                # CGEventField field, int64_t value)"; CGEventTypes.h: "typedef CF_ENUM(uint32_t, CGEventField) {"
                (CG, "CGEventSetIntegerValueField", None, [P, c_uint32, c_int64]),
                # CGEvent.h: "CG_EXTERN void CGEventPost(CGEventTapLocation tap, CGEventRef __nullable event)"
                (CG, "CGEventPost", None, [c_uint32, P]),
                # CGRemoteOperation.h: "CG_EXTERN CGError CGWarpMouseCursorPosition(CGPoint newCursorPosition)";
                # CGError.h: "typedef CF_ENUM (int32_t, CGError) {"
                (CG, "CGWarpMouseCursorPosition", c_int32, [CGPoint]),
                # CGDirectDisplay.h: "CG_EXTERN CGError CGGetDisplaysWithPoint(CGPoint point, uint32_t maxDisplays,
                # CGDirectDisplayID * __nullable displays, uint32_t * __nullable matchingDisplayCount)"
                (CG, "CGGetDisplaysWithPoint", c_int32, [CGPoint, c_uint32, P, POINTER(c_uint32)])):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args


def _lib():
    global _I
    if _I is None:
        with _I_LOCK:
            if _I is None:
                _I = _Input()
    return _I


def _release(ref):
    if ref:
        ax._lib().CF.CFRelease(ref)


def cursor():
    """(x, y) of the pointer in global display coordinates, the space AX frames use. Creating an event without posting
    it is how CoreGraphics reports the current location; the event is released, never posted."""
    L = _lib()
    ev = L.CG.CGEventCreate(None)
    if not ev:  # CGEventGetLocation(NULL) would answer (0, 0), and a restore would then send the pointer to a corner
        raise RuntimeError("CGEventCreate returned NULL")
    try:
        p = L.CG.CGEventGetLocation(ev)
        return (p.x, p.y)
    finally:
        _release(ev)


def element_at(x, y):
    """The ax.Element under (x, y) in the topmost window of any app, owning one retain, or None when there is none or
    the hit-test fails for any reason (no Accessibility grant included): callers then refuse to click."""
    L = _lib()
    wide = L.AS.AXUIElementCreateSystemWide()
    if not wide:
        return None
    try:
        out = P()
        err = L.AS.AXUIElementCopyElementAtPosition(wide, float(x), float(y), byref(out))
        if err != 0 or not out.value:
            _release(out.value)
            return None
        return ax.Element(out.value)  # CF_RETURNS_RETAINED: the Element takes over that retain, no second one
    finally:
        _release(wide)


def _count(count):
    if type(count) is not int or count not in (1, 2):  # bool is excluded on purpose: True is not a click count
        raise ValueError(f"count must be 1 or 2, not {count!r}")
    return count


def post_click(x, y, count=1):
    """count (1 or 2) left button down/up pairs at (x, y), pair n carrying click state n, back to back with no pause:
    count=2 is a double click. Every event is made before any is posted, so a failure there posts nothing; once a
    down is out, its up follows whatever happens, so the button is never left held."""
    count = _count(count)
    L = _lib()
    at = CGPoint(float(x), float(y))
    pairs = [(L.CG.CGEventCreateMouseEvent(None, LEFT_DOWN, at, LEFT_BUTTON),
              L.CG.CGEventCreateMouseEvent(None, LEFT_UP, at, LEFT_BUTTON)) for _ in range(count)]
    try:
        if not all(down and up for down, up in pairs):
            raise RuntimeError("CGEventCreateMouseEvent returned NULL; nothing was posted")
        for state, pair in enumerate(pairs, 1):
            for ev in pair:
                L.CG.CGEventSetIntegerValueField(ev, CLICK_STATE, state)
        for down, up in pairs:
            try:
                L.CG.CGEventPost(HID_TAP, down)
            finally:
                L.CG.CGEventPost(HID_TAP, up)
    finally:
        for pair in pairs:
            for ev in pair:
                _release(ev)


def move_cursor(x, y):
    """Put the pointer at (x, y) without generating any event (CGWarpMouseCursorPosition)."""
    err = _lib().CG.CGWarpMouseCursorPosition(CGPoint(float(x), float(y)))
    if err:
        raise RuntimeError(f"CGWarpMouseCursorPosition failed ({err})")


def on_display(x, y):
    """Whether (x, y) lies on an attached display. CGDirectDisplay.h: "If the `displays' array is NULL, only the number
    of displays meeting the specified criteria is returned in `matchingDisplayCount'." """
    n = c_uint32(0)
    err = _lib().CG.CGGetDisplaysWithPoint(CGPoint(float(x), float(y)), 0, None, byref(n))
    return err == 0 and n.value > 0


def _rect(frame):
    """frame as four finite floats with a positive size, or None."""
    if not isinstance(frame, (tuple, list)) or len(frame) != 4:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in frame):
        return None
    x, y, w, h = (float(v) for v in frame)
    return (x, y, w, h) if w > 0 and h > 0 else None


def _where(where):
    """where as a list of (fx, fy) fractions of the element's frame, each in [0, 1]: one pair, or a short list or
    tuple of candidate pairs tried in order. Anything else is a programming error."""
    def pair(p):
        return (isinstance(p, (tuple, list)) and len(p) == 2
                and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in p))
    if pair(where):
        return [(float(where[0]), float(where[1]))]
    if isinstance(where, (tuple, list)) and 1 <= len(where) <= MAX_POINTS and all(pair(p) for p in where):
        return [(float(fx), float(fy)) for fx, fy in where]
    raise ValueError(f"where must be (fx, fy) with each in [0, 1], or up to {MAX_POINTS} such pairs, not {where!r}")


def _inside(origin, size, fraction):
    """origin + fraction * size, kept EDGE points inside each edge (the middle when the size is smaller)."""
    margin = min(EDGE, size / 2)
    return min(max(origin + fraction * size, origin + margin), origin + size - margin)


def _hits(app_pid, element, found):
    """None when found (a hit-test result) is element or a descendant of it in app_pid's process, else why not."""
    if found is None:
        return "nothing answers at the click point"
    try:
        if found.pid != app_pid:
            return "another app's window covers the control"
        node = found
        for _ in range(PARENT_DEPTH + 1):  # the hit element itself, then up to PARENT_DEPTH ancestors
            if node == element:
                return None
            node = node.attr("AXParent")
            if node is None:
                break
    except ax.AXFailure as e:  # the element under the point vanished or its app is busy
        return f"the element at the click point did not answer ({e})"
    return "something else is at the click point (a menu, another row)"


def _verify(app, window, element, locked, hit, shown, points):
    """(fraction, x, y) of the first of points (fractions of the element's frame) where every check holds; raises
    KakaoError otherwise. Runs twice: once over all candidates up front, then again right before the click over the
    one chosen, so the two passes cannot drift apart and the second never falls back to another point."""
    if locked():
        raise KakaoError("screen_locked", "the screen is locked; no click was made")
    if app.attr("AXFrontmost") is not True:
        raise KakaoError("focus_failed", "KakaoTalk is not the frontmost app; no click was made")
    focused = app.attr("AXFocusedWindow")
    if focused is None or not focused == window:
        raise KakaoError("focus_failed", "the chat window is not KakaoTalk's focused window; no click was made")
    win = _rect(window.frame)
    if win is None:
        raise KakaoError("control_not_found", "the chat window has no usable frame; no click was made")
    box = _rect(element.frame)
    if box is None:
        raise KakaoError("control_not_found", "the control has no usable frame; no click was made")
    wx, wy, ww, wh = win
    ex, ey, ew, eh = box
    if ex < wx or ey < wy or ex + ew > wx + ww or ey + eh > wy + wh:
        raise KakaoError("control_not_found", "the control is not inside the chat window; scroll it into view")
    pid = app.pid
    why = []
    for fx, fy in points:
        x, y = _inside(ex, ew, fx), _inside(ey, eh, fy)
        if not shown(x, y):  # the point is inside the window, so this also puts the window on a display
            why.append(("control_not_found", f"({fx}, {fy}) is not on any display"))
            continue
        reason = _hits(pid, element, hit(x, y))
        if reason is None:
            return (fx, fy), x, y
        why.append(("click_blocked", f"({fx}, {fy}): {reason}"))
    code = "click_blocked" if any(c == "click_blocked" for c, _ in why) else "control_not_found"
    raise KakaoError(code, "; ".join(d for _, d in why) + "; no click was made")


def _settle(x, y, cursor_now, sleep=time.sleep, clock=time.monotonic, limit=SETTLE_S):
    """Wait until the posted click has moved the pointer to (x, y) and it stays there across two polls STAY_S apart
    (the mouse-up after the down must have landed too), or limit seconds pass, or the pointer cannot be read. Never
    raises."""
    deadline, there = clock() + limit, False
    while True:
        try:
            px, py = cursor_now()
        except Exception:
            return
        if abs(px - x) <= 1 and abs(py - y) <= 1:
            if there:
                return
            there = True
            sleep(STAY_S)
            continue
        there = False
        if clock() >= deadline:
            return
        sleep(0.01)


def click_element(app, window, element, *, count=1, where=CENTRE, locked, hit=element_at, post=post_click,
                  cursor_now=cursor, restore=move_cursor, shown=on_display, settle=_settle):
    """One left click (count=1) or double click (count=2) on element, an ax.Element inside window of the app element
    app. The caller brings KakaoTalk to the front first; this never activates anything. Refuses with KakaoError before
    any input unless: the screen is unlocked (screen_locked); app is frontmost with window focused (focus_failed);
    element and window have finite non-empty frames and element lies inside window (control_not_found); the click
    point is on a display (control_not_found) and the system-wide hit-test there returns element or a descendant of it
    in app's process (click_blocked).
    The click point: where is (fx, fy), fractions of element's frame (default the centre), kept at least EDGE points
    inside its edges; or up to MAX_POINTS such pairs, of which the first that passes the checks is used. That choice is
    made in the first pass; the second pass checks the chosen point only and never falls back to another candidate.
    Every check runs again right before posting. The gap between that last check and the post is microseconds but
    not closed: an overlay appearing in that instant would get the click. A double click is one guarded target, with
    no hit-test between its two clicks (the first may change what is under the pointer). After the post nothing
    raises: once the click has landed (settle) the pointer goes back where it was and the click point is returned.
    No retries, nothing beyond count clicks. A count other than 1 or 2, or a bad where, raises ValueError before
    anything. locked, hit, post, cursor_now, restore, shown and settle are the system effects, for tests."""
    count, points = _count(count), _where(where)
    try:
        chosen, _, _ = _verify(app, window, element, locked, hit, shown, points)
        try:
            before = cursor_now()
        except Exception as e:
            raise KakaoError("click_blocked", f"could not read the pointer position ({e}); no click was made") from None
        _, x, y = _verify(app, window, element, locked, hit, shown, [chosen])
    except ax.AXFailure as e:
        raise KakaoError("control_not_found", f"KakaoTalk did not answer ({e}); no click was made") from None
    try:
        post(x, y, count)
    except Exception:  # the click may or may not have happened; the caller verifies by what opened
        pass
    finally:
        try:
            settle(x, y, cursor_now)
            restore(*before)
        except Exception:
            pass
    return (x, y)
