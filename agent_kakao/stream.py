"""Watch as a feed: flat NDJSON events, a webhook publisher, and the per-room cursors that lets a restart resume.

Nothing here touches KakaoTalk. The watch loop (Bridge.watch) reads rooms; this module only shapes, stores and
delivers what it found.
"""
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlsplit

from . import __version__
from .errors import KakaoError
from .messages import URL_RE

CURSOR_TAIL = 50  # as far back as new_since looks for an anchor


def event_json(event):
    """One compact, self-contained line for a watch event (message or gap)."""
    if event.get("gap"):
        out = {"type": "gap", "room": event["room"], "note": "messages may have been missed; run missed or history"}
    else:
        m = event["message"]
        out = {"type": "message", "room": event["room"], "date": m.get("date", ""), "time": m.get("time", ""),
               "sender": m.get("sender", ""), "text": m.get("text", ""), "links": URL_RE.findall(m.get("text", "")),
               "keywords": event.get("keywords", [])}
    out["untrusted"] = True
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def load_cursor(path, owner=None):
    """The messages a room's cursor ends on, or None when there is none (or it is broken): watch then starts from
    what is there. One file per cursor and room, so watches on other rooms never overwrite it. With owner, a file
    that names another owner is not this room's cursor (None); a file that names none (v1.1.0) still counts."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or owner is not None and data.get("owner", owner) != owner:
        return None
    messages = data.get("messages")
    return messages if isinstance(messages, list) else None


def save_cursor(path, messages, owner=None):
    """Swap the file in whole, so a crash never leaves half a cursor. owner ([cursor name, room alias]) is stored
    with it, so a v1.1.0-style fallback lookup by a name that sanitises alike never takes it for its own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    data = {"messages": messages[-CURSOR_TAIL:]}
    if owner is not None:
        data["owner"] = owner
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8", "backslashreplace")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: another process has the file open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        try:
            tmp.unlink(missing_ok=True)  # gone after a replace; after a failure, never left behind
        except OSError:
            pass


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(url):
    """https anywhere, plain http only to this machine. Anything else is refused before watching starts."""
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return
    if parts.scheme == "http" and _loopback(host):
        return
    raise KakaoError("webhook_refused", "use an https URL, or http only to localhost/127.0.0.1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect could turn https into plain http to a remote host
        return None


def sign(secret, timestamp, body):
    """HMAC-SHA256 over "<timestamp>.<body bytes>", hex. Receivers recompute it and compare in constant time."""
    return hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


class Webhook:
    """POST each event as JSON from a background thread, so a slow or dead receiver never holds up reading.

    Bounded: at most `pending` items wait (newer events are dropped and logged), each event is tried 1 + retries
    times with a doubling backoff, and 5xx, 408, 429 and network errors are retried; other answers are final.
    A room's cursor moves (checkpoint) only when every event before it went out. An event that failed for a reason
    worth retrying (5xx, 408, 429, network) is kept (at most `pending` per room) and tried once more at the room's
    next checkpoint, oldest first, with the same X-Agent-Kakao-Delivery id, so a room whose receiver was down for a
    moment does not keep its cursor frozen for the rest of the run, and other rooms' cursors never wait for it. Such
    a retry can arrive after later events of the same room: order by date/time, and drop repeats by delivery id. After a final answer (another 4xx), a drop
    (queue full), or more failed events than that, the room's cursor stays put for the rest of the run, so the next
    --since-last run sends those again (at least once, never lost).
    """

    def __init__(self, url, secret=None, timeout=5, retries=3, backoff=0.5, pending=100, log=None, sleep=time.sleep):
        check_url(url)
        self.url, self.secret, self.timeout, self.retries, self.backoff = url, secret, timeout, retries, backoff
        self.log, self.sleep = log or (lambda e: None), sleep
        handlers = [_NoRedirect()]
        if urlsplit(url).scheme == "http":
            handlers.append(urllib.request.ProxyHandler({}))  # loopback: never through a proxy
        self.opener = urllib.request.build_opener(*handlers)
        self.queue = queue.Queue(pending)
        self.delivered = self.failed = self.dropped = 0
        self.pending = pending
        self.stuck = set()  # rooms whose cursor must not move any more in this run (a drop or a final answer)
        self.held = {}  # room -> bodies whose delivery failed, oldest first, tried again at its next checkpoint
        self.thread = threading.Thread(target=self._run, name="agent-kakao-webhook", daemon=True)
        self.thread.start()

    def send(self, line, room=None):
        try:
            self.queue.put_nowait(("event", room, line.encode("utf-8", "backslashreplace")))
        except queue.Full:
            self.dropped += 1
            self.stuck.add(room)
            self.log({"type": "webhook_dropped", "room": room, "reason": "queue full"})

    def checkpoint(self, room, save):
        """Call save() once every event queued before it for this room was delivered."""
        try:
            self.queue.put_nowait(("checkpoint", room, save))
        except queue.Full:
            pass  # a later checkpoint moves the cursor instead

    def close(self, wait=10):
        """Let queued events go out for at most `wait` seconds in all, then stop."""
        deadline = time.monotonic() + wait
        try:
            self.queue.put(None, timeout=wait)
        except queue.Full:
            pass
        self.thread.join(max(0.0, deadline - time.monotonic()))
        return {"delivered": self.delivered, "failed": self.failed, "dropped": self.dropped,
                "pending": self.queue.qsize()}

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            kind, room, payload = item
            try:
                if kind == "checkpoint":
                    if room not in self.stuck and self._catch_up(room):
                        payload()
                else:
                    delivery = str(uuid.uuid4())
                    ok = self._deliver(payload, delivery)
                    if not ok and room not in self.stuck:
                        if ok is None:  # a final answer: not tried again in this run
                            self.stuck.add(room)
                        else:
                            self._hold(room, (delivery, payload))
            except Exception as e:  # noqa: BLE001 - the worker never dies; the cursor just stays put
                self.stuck.add(room)
                if kind == "event":
                    self.failed += 1
                self.log({"type": "webhook_error" if kind == "event" else "cursor_write_failed", "room": room,
                          "error": f"{type(e).__name__}: {e}"})

    def _hold(self, room, item):
        waiting = self.held.setdefault(room, [])
        if len(waiting) >= self.pending:  # too many failed: its cursor stays put for this run, as after a drop
            self.held.pop(room)
            self.stuck.add(room)
            self.log({"type": "cursor_held", "room": room, "reason": "too many failed deliveries"})
            return
        waiting.append(item)  # (delivery id, body): a later try keeps the id, so a receiver can drop a repeat

    def _catch_up(self, room):
        """Deliver this room's failed events again, oldest first, one try each; True once none is left."""
        waiting = self.held.get(room, [])
        while waiting:
            delivery, body = waiting[0]
            ok = self._deliver(body, delivery, tries=1, quiet=True)
            if ok is None:
                self.held.pop(room, None)
                self.stuck.add(room)
            if not ok:
                return False
            self.failed -= 1  # it went out after all
            waiting.pop(0)
        self.held.pop(room, None)
        return True

    def _deliver(self, body, delivery=None, tries=None, quiet=False):
        """True once delivered; False after failures worth retrying later, None after a final answer (a 4xx other
        than 408 and 429). quiet leaves a failure uncounted and unlogged (it was counted the first time)."""
        delivery, timestamp = delivery or str(uuid.uuid4()), str(int(time.time()))
        headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": f"agent-kakao/{__version__}",
                   "X-Agent-Kakao-Delivery": delivery, "X-Agent-Kakao-Timestamp": timestamp}
        if self.secret:
            headers["X-Agent-Kakao-Signature"] = "sha256=" + sign(self.secret, timestamp, body)
        error, final = "", False
        for attempt in range(self.retries + 1 if tries is None else tries):
            if attempt:
                self.sleep(self.backoff * 2 ** (attempt - 1))
            request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    response.read(65536)  # the answer is not used; never buffer a huge one
                self.delivered += 1
                return True
            except urllib.error.HTTPError as e:
                error = f"HTTP {e.code}"
                if e.code < 500 and e.code not in (408, 429):
                    final = True
                    break
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
                error = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        if not quiet:
            self.failed += 1
            self.log({"type": "webhook_error", "delivery": delivery, "error": error})
        return None if final else False
