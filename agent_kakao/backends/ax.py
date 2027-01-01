"""macOS Accessibility, CoreFoundation and CoreGraphics through ctypes. Frameworks load on first use, so this module
imports anywhere. Every Copy/Create result is released exactly once; an Element owns exactly one retain."""
import ctypes
import re
import subprocess
import sys
import threading
from ctypes import POINTER, byref, c_char_p, c_double, c_float, c_int32, c_long, c_ubyte, c_uint32, c_ulong
from ctypes import c_void_p as P
from ..errors import KakaoError

TIMEOUT_S = 3.0  # per AX message; a hung app answers kAXErrorCannotComplete instead of blocking forever
UTF8 = 0x08000100
SINT64, FLOAT64 = 4, 6  # kCFNumberSInt64Type, kCFNumberFloat64Type
INT64_MIN, INT64_MAX = -2 ** 63, 2 ** 63 - 1
POINT, SIZE, RECT, RANGE, AXERR = 1, 2, 3, 4, 5  # kAXValueType*

ERRORS = {0: "Success", -25200: "Failure", -25201: "IllegalArgument", -25202: "InvalidUIElement",
          -25203: "InvalidUIElementObserver", -25204: "CannotComplete", -25205: "AttributeUnsupported",
          -25206: "ActionUnsupported", -25207: "NotificationUnsupported", -25208: "NotImplemented",
          -25209: "NotificationAlreadyRegistered", -25210: "NotificationNotRegistered", -25211: "APIDisabled",
          -25212: "NoValue", -25213: "ParameterizedAttributeUnsupported", -25214: "NotEnoughPrecision"}
FAILURE, INVALID, CANNOT_COMPLETE, UNSUPPORTED, API_DISABLED, NO_VALUE = -25200, -25202, -25204, -25205, -25211, -25212
NO_ACCESS = "grant Accessibility to the app running Python: System Settings > Privacy & Security > Accessibility"


class AXFailure(Exception):
    """An AX call failed for this element. code -25202 (InvalidUIElement) or -25204 (CannotComplete) usually means the
    element vanished or the app is busy: callers treat it as stale and look it up again."""

    def __init__(self, code, what=""):
        super().__init__(f"{what}: kAXError{ERRORS.get(code, code)} ({code})")
        self.code, self.what = code, what

    @property
    def stale(self):
        return self.code in (INVALID, CANNOT_COMPLETE)


class Opaque:
    """A CF value of a type this module does not convert (CFURL, CFAttributedString, ...). Only its type name is kept,
    never its contents."""

    def __init__(self, kind):
        self.kind = kind

    def __repr__(self):
        return f"<{self.kind}>"


class CFRange(ctypes.Structure):
    _fields_ = [("location", c_long), ("length", c_long)]


class CGPoint(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", c_double), ("height", c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


_L = None
_L_LOCK = threading.Lock()


class _Libs:
    def __init__(self):
        if sys.platform != "darwin":
            raise KakaoError("unsupported_platform", "the Accessibility API exists on macOS only")
        fw = "/System/Library/Frameworks/{0}.framework/{0}"
        self.AS = AS = ctypes.CDLL(fw.format("ApplicationServices"))
        self.CF = CF = ctypes.CDLL(fw.format("CoreFoundation"))
        self.CG = CG = ctypes.CDLL(fw.format("CoreGraphics"))
        for lib, name, res, args in (
                (CF, "CFRelease", None, [P]), (CF, "CFRetain", P, [P]), (CF, "CFGetRetainCount", c_long, [P]),
                (CF, "CFGetTypeID", c_ulong, [P]),
                (CF, "CFEqual", c_ubyte, [P, P]), (CF, "CFHash", c_ulong, [P]),
                (CF, "CFCopyTypeIDDescription", P, [c_ulong]),
                (CF, "CFDataCreate", P, [P, c_char_p, c_long]),
                (CF, "CFStringGetTypeID", c_ulong, []), (CF, "CFStringGetLength", c_long, [P]),
                (CF, "CFStringCreateWithBytes", P, [P, c_char_p, c_long, c_uint32, c_ubyte]),
                (CF, "CFStringGetCharacters", None, [P, CFRange, P]),
                (CF, "CFNumberGetTypeID", c_ulong, []), (CF, "CFNumberIsFloatType", c_ubyte, [P]),
                (CF, "CFNumberGetValue", c_ubyte, [P, c_long, P]), (CF, "CFNumberCreate", P, [P, c_long, P]),
                (CF, "CFBooleanGetTypeID", c_ulong, []), (CF, "CFBooleanGetValue", c_ubyte, [P]),
                (CF, "CFArrayGetTypeID", c_ulong, []), (CF, "CFArrayGetCount", c_long, [P]),
                (CF, "CFArrayGetValueAtIndex", P, [P, c_long]), (CF, "CFArrayCreate", P, [P, P, c_long, P]),
                (CF, "CFDictionaryGetTypeID", c_ulong, []), (CF, "CFDictionaryGetCount", c_long, [P]),
                (CF, "CFDictionaryGetKeysAndValues", None, [P, P, P]),
                (CF, "CFDictionaryCreate", P, [P, P, P, c_long, P, P]),
                (AS, "AXIsProcessTrusted", c_ubyte, []), (AS, "AXUIElementGetTypeID", c_ulong, []),
                (AS, "AXUIElementCreateApplication", P, [c_int32]), (AS, "AXUIElementCreateSystemWide", P, []),
                (AS, "AXUIElementSetMessagingTimeout", c_int32, [P, c_float]),
                (AS, "AXUIElementGetPid", c_int32, [P, POINTER(c_int32)]),
                (AS, "AXUIElementCopyAttributeValue", c_int32, [P, P, POINTER(P)]),
                (AS, "AXUIElementCopyMultipleAttributeValues", c_int32, [P, P, c_uint32, POINTER(P)]),
                (AS, "AXUIElementCopyAttributeNames", c_int32, [P, POINTER(P)]),
                (AS, "AXUIElementGetAttributeValueCount", c_int32, [P, P, POINTER(c_long)]),
                (AS, "AXUIElementIsAttributeSettable", c_int32, [P, P, POINTER(c_ubyte)]),
                (AS, "AXUIElementSetAttributeValue", c_int32, [P, P, P]),
                (AS, "AXUIElementCopyActionNames", c_int32, [P, POINTER(P)]),
                (AS, "AXUIElementPerformAction", c_int32, [P, P]),
                (AS, "AXValueGetTypeID", c_ulong, []), (AS, "AXValueGetType", c_uint32, [P]),
                (AS, "AXValueGetValue", c_ubyte, [P, c_uint32, P]), (AS, "AXValueCreate", P, [c_uint32, P]),
                (CG, "CGSessionCopyCurrentDictionary", P, []),
                (CG, "CGWindowListCopyWindowInfo", P, [c_uint32, c_uint32]),
                (CG, "CGPreflightScreenCaptureAccess", c_ubyte, [])):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
        self.true = P.in_dll(CF, "kCFBooleanTrue").value
        self.false = P.in_dll(CF, "kCFBooleanFalse").value
        self.array_cb = ctypes.addressof(ctypes.c_char.in_dll(CF, "kCFTypeArrayCallBacks"))
        self.key_cb = ctypes.addressof(ctypes.c_char.in_dll(CF, "kCFTypeDictionaryKeyCallBacks"))
        self.value_cb = ctypes.addressof(ctypes.c_char.in_dll(CF, "kCFTypeDictionaryValueCallBacks"))
        self.ids = {name: getattr(lib, f"{name}GetTypeID")() for lib, name in (
            (CF, "CFString"), (CF, "CFNumber"), (CF, "CFBoolean"), (CF, "CFArray"), (CF, "CFDictionary"),
            (AS, "AXUIElement"), (AS, "AXValue"))}
        # The system-wide element sets the process-wide default timeout; per-element timeouts override it (AXUIElement.h).
        wide = AS.AXUIElementCreateSystemWide()
        if wide:
            AS.AXUIElementSetMessagingTimeout(wide, TIMEOUT_S)
            CF.CFRelease(wide)


def _lib():
    global _L
    if _L is None:
        with _L_LOCK:  # two threads must not both load and configure the frameworks
            if _L is None:
                _L = _Libs()
    return _L


def _release(ref):
    if ref:
        _lib().CF.CFRelease(ref)


def _made(ref, what):
    """ref, or a clear error when a CF/AX Create function returned NULL (out of memory or a rejected argument)."""
    if not ref:
        raise RuntimeError(f"{what} returned NULL")
    return ref


def _cfstr(text):
    """A new CFString (caller releases). Bytes with a length, so NULs and emoji survive."""
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as e:  # a lone surrogate has no UTF-8 form
        raise ValueError(f"string has an unpaired surrogate at index {e.start}; it cannot become a CFString") from None
    ref = _lib().CF.CFStringCreateWithBytes(None, data, len(data), UTF8, 0)
    if not ref:
        raise ValueError("CFStringCreateWithBytes failed")
    return ref


def _cf(value):
    """A new CF object for a Python value (caller releases): str, bytes, bool, int, float, list/tuple, dict, Element (the
    same AXUIElement, retained once more, e.g. inside a list for AXSelectedChildren)."""
    L = _lib()
    if isinstance(value, Element):
        if not value._ref:
            raise ValueError("a closed Element has no AXUIElement")
        return L.CF.CFRetain(value._ref)
    if isinstance(value, bool):
        return L.CF.CFRetain(L.true if value else L.false)
    if isinstance(value, str):
        return _cfstr(value)
    if isinstance(value, bytes):
        return _made(L.CF.CFDataCreate(None, value, len(value)), "CFDataCreate")
    if isinstance(value, int):
        if not INT64_MIN <= value <= INT64_MAX:  # c_int64 would wrap silently
            raise OverflowError(f"{value} does not fit a 64-bit CFNumber")
        num = ctypes.c_int64(value)
        return _made(L.CF.CFNumberCreate(None, SINT64, byref(num)), "CFNumberCreate")
    if isinstance(value, float):
        num = c_double(value)
        return _made(L.CF.CFNumberCreate(None, FLOAT64, byref(num)), "CFNumberCreate")
    if isinstance(value, (list, tuple, dict)):
        pairs = list(value.items()) if isinstance(value, dict) else [(None, v) for v in value]
        keys = (P * max(len(pairs), 1))()
        vals = (P * max(len(pairs), 1))()
        try:
            for i, (k, v) in enumerate(pairs):
                vals[i] = _cf(v)
                if isinstance(value, dict):
                    keys[i] = _cf(k)
            if isinstance(value, dict):
                return _made(L.CF.CFDictionaryCreate(None, keys, vals, len(pairs), L.key_cb, L.value_cb),
                             "CFDictionaryCreate")
            return _made(L.CF.CFArrayCreate(None, vals, len(pairs), L.array_cb), "CFArrayCreate")
        finally:  # the container retained what it needs
            for ref in list(keys) + list(vals):
                _release(ref)
    raise TypeError(f"no CF type for {type(value).__name__}")


def _axvalue(kind, *nums):
    """A new AXValue (caller releases) for POINT (x, y), SIZE (w, h), RECT (x, y, w, h) or RANGE (loc, len)."""
    struct = {POINT: lambda: CGPoint(*nums), SIZE: lambda: CGSize(*nums), RANGE: lambda: CFRange(*nums),
              RECT: lambda: CGRect(CGPoint(*nums[:2]), CGSize(*nums[2:]))}[kind]()
    return _made(_lib().AS.AXValueCreate(kind, byref(struct)), "AXValueCreate")


def _py(ref, timeout=None):
    """The Python value of a borrowed CF ref; the ref is not consumed. AXUIElements come back retained in an Element;
    with timeout, each such Element gets that messaging timeout (a timeout is per element, never inherited)."""
    if not ref:
        return None
    L = _lib()
    CF, tid, ids = L.CF, L.CF.CFGetTypeID(ref), L.ids
    if tid == ids["CFString"]:
        n = CF.CFStringGetLength(ref)
        buf = ctypes.create_string_buffer(n * 2)
        CF.CFStringGetCharacters(ref, CFRange(0, n), buf)
        return buf.raw.decode("utf-16-le", "replace")
    if tid == ids["CFBoolean"]:
        return bool(CF.CFBooleanGetValue(ref))
    if tid == ids["CFNumber"]:
        real = c_double()
        CF.CFNumberGetValue(ref, FLOAT64, byref(real))
        if not CF.CFNumberIsFloatType(ref):
            out = ctypes.c_int64()
            # A false return means lossy. CF also stores integers wider than int64 and then can answer 0 with
            # success (2**64 on macOS 27), so the int is trusted only when it agrees with the Float64 reading.
            if CF.CFNumberGetValue(ref, SINT64, byref(out)) and float(out.value) == real.value:
                return out.value
        return real.value
    if tid == ids["CFArray"]:
        return [_py(CF.CFArrayGetValueAtIndex(ref, i), timeout) for i in range(CF.CFArrayGetCount(ref))]
    if tid == ids["CFDictionary"]:
        n = CF.CFDictionaryGetCount(ref)
        keys, vals = (P * max(n, 1))(), (P * max(n, 1))()
        CF.CFDictionaryGetKeysAndValues(ref, keys, vals)
        return {_py(keys[i]): _py(vals[i], timeout) for i in range(n)}
    if tid == ids["AXUIElement"]:
        el = Element(CF.CFRetain(ref))
        if timeout is not None:
            L.AS.AXUIElementSetMessagingTimeout(el._ref, timeout)
            el._timeout = timeout
        return el
    if tid == ids["AXValue"]:
        kind = L.AS.AXValueGetType(ref)
        struct = {POINT: CGPoint, SIZE: CGSize, RECT: CGRect, RANGE: CFRange, AXERR: c_int32}.get(kind)
        if struct is None:
            return Opaque("AXValue")
        out = struct()
        if not L.AS.AXValueGetValue(ref, kind, byref(out)):
            return Opaque("AXValue")
        if kind == POINT:
            return (out.x, out.y)
        if kind == SIZE:
            return (out.width, out.height)
        if kind == RECT:
            return (out.origin.x, out.origin.y, out.size.width, out.size.height)
        if kind == RANGE:
            return (out.location, out.length)
        return out.value
    name = CF.CFCopyTypeIDDescription(tid)  # the type's name, e.g. "CFURL"; never the value's description
    try:
        return Opaque(_py(name) if name else f"CFType{tid}")
    finally:
        _release(name)


def _check(err, what):
    if err == 0:
        return
    if err == API_DISABLED or (err == CANNOT_COMPLETE and not trusted()):
        raise KakaoError("no_accessibility", NO_ACCESS)
    raise AXFailure(err, what)


def trusted():
    """True when this process (the terminal or MCP client hosting Python) has the Accessibility grant."""
    return sys.platform == "darwin" and bool(_lib().AS.AXIsProcessTrusted())


def pid_of(bundle_id):
    """The pid of a running app, or None. Parses `lsappinfo list`: LaunchServices knows exactly the registered GUI
    apps by bundle id, where pgrep would need the executable name and could match helpers or other users' copies."""
    if not isinstance(bundle_id, str) or not re.fullmatch(r"[A-Za-z0-9.-]+", bundle_id):
        return None
    try:
        out = subprocess.run(["/usr/bin/lsappinfo", "list"], capture_output=True, timeout=5).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    for block in re.split(r"(?m)^\s*\d+\) ", out):
        if re.search(rf'(?m)^\s*bundleID="{re.escape(bundle_id)}"\s*$', block):
            pid = re.search(r"(?m)^\s*pid = (\d+)\b", block)
            if pid:
                return int(pid.group(1))
    return None


def front_pid(run=None):
    """The pid of the frontmost app, or None, from LaunchServices: `lsappinfo front` names its ASN and
    `lsappinfo info -only pid <ASN>` prints the pid. No Apple events, so no Automation permission is needed."""
    run = run or subprocess.run
    try:
        asn = run(["/usr/bin/lsappinfo", "front"], capture_output=True, timeout=5).stdout.decode("utf-8", "replace").strip()
        if not re.fullmatch(r"ASN:0x[0-9A-Fa-f]+-0x[0-9A-Fa-f]+:?", asn):
            return None
        out = run(["/usr/bin/lsappinfo", "info", "-only", "pid", asn], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    pid = re.search(r'\bpid"?\s*=\s*(\d+)', out.stdout.decode("utf-8", "replace"))
    return int(pid[1]) if pid and int(pid[1]) > 0 else None


def session_locked(info):
    """The decision behind screen_locked() over a CGSessionCopyCurrentDictionary result (None when there is none).
    Locked when: no dictionary; the screen lock flag is set; the session is not on the console (fast user switching
    put another user in front); or login has not finished. The key strings are the ones CGSession.h defines, checked
    on a live Mac; note the CGS/CG spelling differs between them. A missing console or login key counts as fine."""
    if not isinstance(info, dict):
        return True
    return (bool(info.get("CGSSessionScreenIsLocked", False)) or info.get("kCGSSessionOnConsoleKey", True) is False
            or info.get("kCGSessionLoginDoneKey", True) is False)


def screen_locked():
    """True while the screen is locked, the session is switched out or not logged in, or there is no GUI session."""
    L = _lib()
    ref = L.CG.CGSessionCopyCurrentDictionary()
    if not ref:
        return True
    try:
        info = _py(ref)
    finally:
        _release(ref)
    return session_locked(info)


def capture_allowed():
    """Whether this process holds the Screen Recording grant, without asking for it."""
    return bool(_lib().CG.CGPreflightScreenCaptureAccess())


def _ordinary_windows(pid, layers=(0,)):
    """This app's windows in these layers from every Space, including covered windows."""
    L = _lib()
    ref = L.CG.CGWindowListCopyWindowInfo(0, 0)  # kCGWindowListOptionAll, no relative window
    if not ref:
        return []
    try:
        info = _py(ref)
    finally:
        _release(ref)
    return [d for d in info if isinstance(d, dict) and d.get("kCGWindowOwnerPID") == pid
            and d.get("kCGWindowLayer") in layers] if isinstance(info, list) else []


def window_titles(pid):
    """(title, on screen) for each ordinary window. Only available with Screen Recording. No pixels are read."""
    return [(d.get("kCGWindowName"), bool(d.get("kCGWindowIsOnscreen"))) for d in _ordinary_windows(pid)]


def windows_of(pid):
    """[(window number, (x, y, width, height))] of an app's windows on every Space, from the window server, with a
    chat kept on top (항상 위: layer 3). window_titles leaves that one out: a visible one says nothing about the Space.
    Titles are not read: the window server gives them only with the Screen Recording grant."""
    out = []
    for d in _ordinary_windows(pid, (0, 3)):
        b, number = d.get("kCGWindowBounds"), d.get("kCGWindowNumber")
        if isinstance(b, dict) and isinstance(number, int) and all(isinstance(b.get(k), (int, float)) for k in ("X", "Y", "Width", "Height")):
            out.append((number, (b["X"], b["Y"], b["Width"], b["Height"])))
    return out


class Element:
    """One AXUIElementRef. The Element owns one retain, released by close(), the with-block or garbage collection."""
    __slots__ = ("_ref", "_hash", "_timeout")

    def __init__(self, ref):
        self._ref, self._timeout = ref, None
        self._hash = _lib().CF.CFHash(ref) if ref else 0  # cached: an equal pair keeps one hash after close()

    @classmethod
    def app(cls, pid, timeout=TIMEOUT_S):
        """The application element of pid. timeout (seconds) bounds each AX message, i.e. each attr(), children(),
        perform() call, not a whole walk; a hung app answers kAXErrorCannotComplete after it. AXUIElement.h: a
        timeout set on an element applies to that element only, and elements copied out of it would use the
        process-wide default (TIMEOUT_S, set on the system-wide element). So every Element read from this one, at any
        depth, is given the same timeout."""
        if sys.platform != "darwin":
            raise KakaoError("unsupported_platform", "the Accessibility API exists on macOS only")
        if not trusted():
            raise KakaoError("no_accessibility", NO_ACCESS)
        L = _lib()
        ref = L.AS.AXUIElementCreateApplication(pid)
        if not ref:
            raise AXFailure(FAILURE, "AXUIElementCreateApplication")
        el = cls(ref)
        L.AS.AXUIElementSetMessagingTimeout(ref, timeout)
        el._timeout = timeout
        return el

    def close(self):
        ref, self._ref = self._ref, None
        _release(ref)

    def __del__(self):
        try:
            self.close()
        except Exception:  # interpreter shutdown: module globals may be gone, and leaking then is harmless
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __eq__(self, other):
        return isinstance(other, Element) and bool(self._ref and other._ref and _lib().CF.CFEqual(self._ref, other._ref))

    def __hash__(self):
        return self._hash

    def __repr__(self):
        if not self._ref:
            return "<Element closed>"
        try:
            role = self.attr("AXRole", "?")
        except Exception:  # repr must never raise: a stale element, a busy app, no grant
            role = "?"
        return f"<Element {role if isinstance(role, str) else '?'}>"

    def _call(self, fn, name, *out):
        key = _cfstr(name)
        try:
            return fn(self._ref, key, *out)
        finally:
            _release(key)

    def attr(self, name, default=None, lenient=False):
        """The attribute as Python, or default when the element has no such attribute or value. lenient=True also
        returns default on kAXErrorFailure, which some apps answer for optional attributes (KakaoTalk text areas for
        AXDescription and AXIdentifier) every time, so retrying does not help."""
        out = P()
        err = self._call(_lib().AS.AXUIElementCopyAttributeValue, name, byref(out))
        if err in (NO_VALUE, UNSUPPORTED) or (lenient and err == FAILURE):
            return default
        _check(err, name)
        try:
            value = _py(out.value, self._timeout)
        finally:
            _release(out.value)
        return default if value is None else value

    def many(self, *names):
        """The attributes in the given order, read in one call to the app: each separate read costs milliseconds.
        None where the element has no such attribute or value, or answers kAXErrorFailure for it (see attr)."""
        L, out = _lib(), P()
        keys = _cf(names)
        try:
            err = L.AS.AXUIElementCopyMultipleAttributeValues(self._ref, keys, 0, byref(out))
        finally:
            _release(keys)
        _check(err, "attributes")
        try:
            if L.CF.CFArrayGetCount(out.value) != len(names):
                raise AXFailure(FAILURE, "attributes")
            values = []
            for i, name in enumerate(names):
                ref = L.CF.CFArrayGetValueAtIndex(out.value, i)
                value = _py(ref, self._timeout)
                if L.CF.CFGetTypeID(ref) == L.ids["AXValue"] and L.AS.AXValueGetType(ref) == AXERR:
                    if value not in (NO_VALUE, UNSUPPORTED, FAILURE):
                        _check(value, name)
                    value = None
                elif isinstance(value, Opaque) and value.kind == "CFNull":
                    value = None
                values.append(value)
            return values
        finally:
            _release(out.value)

    def _names(self, fn, what):
        out = P()
        err = fn(self._ref, byref(out))
        if err in (NO_VALUE, UNSUPPORTED):
            return []
        _check(err, what)
        try:
            return _py(out.value) or []
        finally:
            _release(out.value)

    def attrs(self):
        return self._names(_lib().AS.AXUIElementCopyAttributeNames, "attribute names")

    def actions(self):
        return self._names(_lib().AS.AXUIElementCopyActionNames, "action names")

    def count(self, name="AXChildren"):
        """How many values an array attribute holds, without copying them."""
        out = c_long()
        err = self._call(_lib().AS.AXUIElementGetAttributeValueCount, name, byref(out))
        if err in (NO_VALUE, UNSUPPORTED):
            return 0
        _check(err, name)
        return out.value

    def settable(self, name):
        out = c_ubyte()
        err = self._call(_lib().AS.AXUIElementIsAttributeSettable, name, byref(out))
        if err in (NO_VALUE, UNSUPPORTED):
            return False
        _check(err, name)
        return bool(out.value)

    def perform(self, action):
        _check(self._call(_lib().AS.AXUIElementPerformAction, action), action)

    def set(self, name, value):
        if not isinstance(value, (str, bool, int, float, list)):
            raise TypeError(f"cannot set {name} to {type(value).__name__}")
        ref = _cf(value)
        try:
            _check(self._call(_lib().AS.AXUIElementSetAttributeValue, name, ref), name)
        finally:
            _release(ref)

    @property
    def pid(self):
        out = c_int32()
        _check(_lib().AS.AXUIElementGetPid(self._ref, byref(out)), "pid")
        return out.value

    def children(self):
        kids = self.attr("AXChildren", [])
        return [c for c in kids if isinstance(c, Element)] if isinstance(kids, list) else []

    role = property(lambda self: self.attr("AXRole"))
    subrole = property(lambda self: self.attr("AXSubrole"))
    title = property(lambda self: self.attr("AXTitle"))
    value = property(lambda self: self.attr("AXValue"))
    identifier = property(lambda self: self.attr("AXIdentifier"))

    @property
    def frame(self):
        """(x, y, width, height) in screen points, or None."""
        pos, size = self.attr("AXPosition"), self.attr("AXSize")
        return (*pos, *size) if isinstance(pos, tuple) and isinstance(size, tuple) else None

    def walk(self, max_depth=12):
        """(depth, element) pairs, depth first, this element at depth 0. A child that vanishes mid-walk is skipped;
        kAXErrorCannotComplete propagates, since a hung app would otherwise cost one timeout per remaining node."""
        stack = [(0, self)]
        while stack:
            depth, el = stack.pop()
            yield depth, el
            if depth < max_depth:
                try:
                    kids = el.children()
                except AXFailure as e:
                    if e.code == CANNOT_COMPLETE:
                        raise
                    continue
                stack.extend((depth + 1, k) for k in reversed(kids))

    def find(self, predicate, max_depth=12):
        """The first element in walk order for which predicate(element) is true, or None. An AXFailure in predicate
        skips that element, except kAXErrorCannotComplete, which propagates as in walk()."""
        for _, el in self.walk(max_depth):
            try:
                if predicate(el):
                    return el
            except AXFailure as e:
                if e.code == CANNOT_COMPLETE:
                    raise
                continue
        return None
