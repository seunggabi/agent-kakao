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


def load_cursor(path):
    """The messages a room's cursor ends on, or None when there is none (or it is broken): watch then starts from
    what is there. One file per cursor and room, so watches on other rooms never overwrite it."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    messages = data.get("messages") if isinstance(data, dict) else None
    return messages if isinstance(messages, list) else None


def save_cursor(path, messages):
    """Swap the file in whole, so a crash never leaves half a cursor."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps({"messages": messages[-CURSOR_TAIL:]}, ensure_ascii=False), "utf-8")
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
    A room's cursor moves (checkpoint) only when every event before it went out; after a drop or a failure it stays
    put for the rest of the run, so the next --since-last run sends those again (at least once, never lost).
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
        self.stuck = set()  # rooms whose cursor must not move any more in this run
        self.thread = threading.Thread(target=self._run, name="agent-kakao-webhook", daemon=True)
        self.thread.start()

    def send(self, line, room=None):
        try:
            self.queue.put_nowait(("event", room, line.encode("utf-8")))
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
                    if room not in self.stuck:
                        payload()
                elif not self._deliver(payload):
                    self.stuck.add(room)
            except Exception as e:  # noqa: BLE001 - the worker never dies; the cursor just stays put
                self.stuck.add(room)
                if kind == "event":
                    self.failed += 1
                self.log({"type": "webhook_error" if kind == "event" else "cursor_write_failed", "room": room,
                          "error": f"{type(e).__name__}: {e}"})

    def _deliver(self, body):
        delivery, timestamp = str(uuid.uuid4()), str(int(time.time()))
        headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": f"agent-kakao/{__version__}",
                   "X-Agent-Kakao-Delivery": delivery, "X-Agent-Kakao-Timestamp": timestamp}
        if self.secret:
            headers["X-Agent-Kakao-Signature"] = "sha256=" + sign(self.secret, timestamp, body)
        error = ""
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(self.backoff * 2 ** (attempt - 1))
            request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    response.read()
                self.delivered += 1
                return True
            except urllib.error.HTTPError as e:
                error = f"HTTP {e.code}"
                if e.code < 500 and e.code not in (408, 429):
                    break
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
                error = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        self.failed += 1
        self.log({"type": "webhook_error", "delivery": delivery, "error": error})
        return False
