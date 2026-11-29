"""The one place the macOS backend posts a mouse click. Everything else drives KakaoTalk through AX actions; a few
controls (the "view all" strip of a long message) have no action and take only a real click. click_element() refuses,
clicking nothing, unless the app is in front, the target is on screen inside the focused window and a system-wide
hit-test at the click point lands on the target itself. It posts one left click, puts the pointer back and returns.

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
CLICK_STATE = 1  # CGEventTypes.h: "kCGMouseEventClickState = 1," ... "A click state of 1 represents a single click."
PARENT_DEPTH = 8  # how far up AXParent a hit element may sit below the target
NO_VALUE = ax.NO_VALUE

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
                # CGEvent.h: "CG_EXTERN CGEventRef __nullable CGEventCreateMouseEvent(CGEventSourceRef __nullable source,
                # CGEventType mouseType, CGPoint mouseCursorPosition, CGMouseButton mouseButton)"
                (CG, "CGEventCreateMouseEvent", P, [P, c_uint32, CGPoint, c_uint32]),
                # CGEvent.h: "CG_EXTERN void CGEventSetIntegerValueField(CGEventRef __nullable event, CGEventField field,
                # int64_t value)"; CGEventTypes.h: "typedef CF_ENUM(uint32_t, CGEventField) {"
                (CG, "CGEventSetIntegerValueField", None, [P, c_uint32, c_int64]),
                # CGEvent.h: "CG_EXTERN void CGEventPost(CGEventTapLocation tap, CGEventRef __nullable event)"
                (CG, "CGEventPost", None, [c_uint32, P]),
                # CGRemoteOperation.h: "CG_EXTERN CGError CGWarpMouseCursorPosition(CGPoint newCursorPosition)";
                # CGError.h: "typedef CF_ENUM (int32_t, CGError) {"
                (CG, "CGWarpMouseCursorPosition", c_int32, [CGPoint])):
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


def post_click(x, y):
    """One left button down and up at (x, y). Both events are made before either is posted, so a failure never leaves
    the button held; once the down is out, the up follows whatever happens."""
    L = _lib()
    at = CGPoint(float(x), float(y))
    down = L.CG.CGEventCreateMouseEvent(None, LEFT_DOWN, at, LEFT_BUTTON)
    up = L.CG.CGEventCreateMouseEvent(None, LEFT_UP, at, LEFT_BUTTON)
    try:
        if not down or not up:
            raise RuntimeError("CGEventCreateMouseEvent returned NULL; nothing was posted")
        for ev in (down, up):
            L.CG.CGEventSetIntegerValueField(ev, CLICK_STATE, 1)
        L.CG.CGEventPost(HID_TAP, down)
        try:
            pass
        finally:
            L.CG.CGEventPost(HID_TAP, up)
    finally:
        _release(down)
        _release(up)


def move_cursor(x, y):
    """Put the pointer at (x, y) without generating any event (CGWarpMouseCursorPosition)."""
    err = _lib().CG.CGWarpMouseCursorPosition(CGPoint(float(x), float(y)))
    if err:
        raise RuntimeError(f"CGWarpMouseCursorPosition failed ({err})")


def _rect(frame):
    """frame as four finite floats with a positive size, or None."""
    if not isinstance(frame, (tuple, list)) or len(frame) != 4:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in frame):
        return None
    x, y, w, h = (float(v) for v in frame)
    return (x, y, w, h) if w > 0 and h > 0 else None


def _verify(app, window, element, locked, hit):
    """The click point, after every check holds; raises KakaoError otherwise. Runs twice: once up front and again
    right before the click, so the two passes cannot drift apart."""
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
    x, y = ex + ew / 2, ey + eh / 2
    found = hit(x, y)
    if found is None:
        raise KakaoError("click_blocked", "nothing answers at the control's centre; no click was made")
    if found.pid != app.pid:
        raise KakaoError("click_blocked", "another app's window covers the control; no click was made")
    node = found
    for _ in range(PARENT_DEPTH + 1):
        if node == element:
            return x, y
        node = node.attr("AXParent")
        if node is None:
            break
    raise KakaoError("click_blocked", "something else is at the control's centre (a menu, another row); no click was made")


def click_element(app, window, element, *, locked, hit=element_at, post=post_click, cursor_now=cursor,
                  restore=move_cursor):
    """One left click at the centre of element, an ax.Element inside window of the app element app. The caller brings
    KakaoTalk to the front first; this never activates anything. Refuses with KakaoError before any input unless: the
    screen is unlocked (screen_locked); app is frontmost with window focused (focus_failed); element and window have
    finite non-empty frames and element lies inside window (control_not_found); and the system-wide hit-test at the
    centre returns element or a descendant of it in app's process (click_blocked). Every check runs again right before
    posting. After the post nothing raises: the pointer goes back where it was and the click point is returned.
    No retries, no second click. locked, hit, post, cursor_now and restore are the system effects, for tests."""
    try:
        _verify(app, window, element, locked, hit)
        try:
            before = cursor_now()
        except Exception as e:
            raise KakaoError("click_blocked", f"could not read the pointer position ({e}); no click was made") from None
        x, y = _verify(app, window, element, locked, hit)
    except ax.AXFailure as e:
        raise KakaoError("control_not_found", f"KakaoTalk did not answer ({e}); no click was made") from None
    try:
        post(x, y)
    except Exception:  # the click may or may not have happened; the caller verifies by what opened
        pass
    finally:
        try:
            restore(*before)
        except Exception:
            pass
    return (x, y)
