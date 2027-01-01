"""Run: python tests/stream_check.py. The watch feed (NDJSON, webhook, cursor) with a fake window and a local receiver,
so KakaoTalk is never touched."""
import contextlib
import errno
import hashlib
import hmac
import http.server
import io
import json
import os
import pathlib
import socket
import socketserver
import sys
import tempfile
import threading
import time

from agent_kakao import cli, stream
from agent_kakao.core import Bridge, KakaoError


def code(fn):
    try:
        fn()
    except KakaoError as e:
        return e.code
    raise AssertionError("expected KakaoError")


# URLs: https anywhere, plain http only to this machine.
for ok in ("https://hooks.example.com/x", "http://localhost:8080/h", "http://127.0.0.1/h", "http://[::1]:9/h",
           "http://LOCALHOST/h", "http://127.0.0.2/h"):
    stream.check_url(ok)
for bad in ("http://example.com/h", "http://localhost@evil.com/h", "http://10.0.0.1/h", "ftp://localhost/h",
            "file:///etc/passwd", "", "https://", "localhost:8080"):
    assert code(lambda: stream.check_url(bad)) == "webhook_refused", bad

# The flat event is one line, carries untrusted and links, and keeps Korean as is.
line = stream.event_json({"room": "a", "keywords": ["회의"], "untrusted": True,
                          "message": {"date": "2026년 11월 30일", "time": "오후 2:01", "sender": "갑",
                                      "text": "회의\nhttps://a.b/c 참고"}})
assert "\n" not in line and "회의" in line
assert json.loads(line) == {"type": "message", "room": "a", "date": "2026년 11월 30일", "time": "오후 2:01", "sender": "갑",
                            "text": "회의\nhttps://a.b/c 참고", "links": ["https://a.b/c"], "keywords": ["회의"],
                            "untrusted": True}
assert json.loads(stream.event_json({"room": "a", "gap": True}))["type"] == "gap"
print("agent-kakao stream event check ok")


# A local receiver: answers with the scripted statuses in order, then 200.
class Receiver(http.server.BaseHTTPRequestHandler):
    script, got = [], []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Receiver.got.append((dict(self.headers), body))
        status = Receiver.script.pop(0) if Receiver.script else 200
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):  # skip the reverse DNS lookup HTTPServer does, which can take half a minute
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


server = Server(("127.0.0.1", 0), Receiver)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_address[1]}/hook"
naps = []

# 500 then 200: retried once, signed over "<timestamp>.<body>".
Receiver.script, Receiver.got = [500], []
hook = stream.Webhook(URL, secret="s3cret", sleep=naps.append)
hook.send(line)
summary = hook.close()
assert summary == {"delivered": 1, "failed": 0, "dropped": 0, "pending": 0}, summary
assert len(Receiver.got) == 2 and naps == [0.5], (len(Receiver.got), naps)
headers, body = Receiver.got[-1]
assert json.loads(body) == json.loads(line) and headers["Content-Type"].startswith("application/json")
assert Receiver.got[0][0]["X-Agent-Kakao-Delivery"] == headers["X-Agent-Kakao-Delivery"], "a retry keeps its delivery id"
expected = hmac.new(b"s3cret", headers["X-Agent-Kakao-Timestamp"].encode() + b"." + body, hashlib.sha256).hexdigest()
assert hmac.compare_digest(headers["X-Agent-Kakao-Signature"], "sha256=" + expected)

# A 4xx answer is final; without a secret there is no signature.
Receiver.script, Receiver.got, naps[:] = [400], [], []
logged = []
hook = stream.Webhook(URL, sleep=naps.append, log=logged.append)
hook.send(line)
assert hook.close()["failed"] == 1 and len(Receiver.got) == 1 and not naps
assert "X-Agent-Kakao-Signature" not in Receiver.got[0][0] and logged[0]["type"] == "webhook_error"

# Retries are bounded and back off: 503 every time gives 1 + retries tries.
Receiver.script, Receiver.got, naps[:] = [503] * 10, [], []
hook = stream.Webhook(URL, retries=2, sleep=naps.append, log=logged.append)
hook.send(line)
assert hook.close()["failed"] == 1 and len(Receiver.got) == 3 and naps == [0.5, 1.0]

# A dead receiver never holds up the caller, and a full queue drops (and says so) instead of blocking.
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    dead = f"http://127.0.0.1:{s.getsockname()[1]}/hook"
gate, logged[:] = threading.Event(), []
hook = stream.Webhook(dead, timeout=1, retries=1, pending=1, sleep=lambda s: gate.wait(), log=logged.append)
started = time.monotonic()
for _ in range(5):
    hook.send(line)
assert time.monotonic() - started < 0.5, "send never waits for the network"
gate.set()
summary = hook.close(wait=10)
assert summary["dropped"] >= 1 and summary["failed"] >= 1 and summary["delivered"] == 0, summary
assert any(e["type"] == "webhook_dropped" for e in logged)
assert code(lambda: stream.Webhook("http://example.com/h")) == "webhook_refused"

# A receiver that answers garbage (not HTTP) is retried like a network error, and the worker survives it.
garbage = socket.socket()
garbage.bind(("127.0.0.1", 0))
garbage.listen(8)


def answer_garbage():
    while True:
        try:
            conn, _ = garbage.accept()
        except OSError:
            return
        with conn:
            conn.recv(65536)
            conn.sendall(b"GARBAGE\r\n\r\n")


threading.Thread(target=answer_garbage, daemon=True).start()
logged[:], naps[:] = [], []
hook = stream.Webhook(f"http://127.0.0.1:{garbage.getsockname()[1]}/h", retries=1, sleep=naps.append, log=logged.append)
hook.send(line, "a")
hook.send(line, "a")
summary = hook.close()
assert summary["failed"] == 2 and naps == [0.5, 0.5], (summary, naps)
assert [e["type"] for e in logged] == ["webhook_error"] * 2, logged
garbage.close()

# The worker never dies: an error in a checkpoint is logged, and later events still go out.
Receiver.script, Receiver.got, logged[:] = [], [], []
hook = stream.Webhook(URL, log=logged.append)
hook.checkpoint("a", lambda: 1 / 0)
hook.send(line, "b")
assert hook.close()["delivered"] == 1 and logged[0]["type"] == "cursor_write_failed"

# A room whose delivery failed is not frozen for the run (#34): its next checkpoint tries the failed events again
# (oldest first, one try each) and moves its cursor once they went out; other rooms' cursors never wait for it.
def flat(room, text):
    return stream.event_json({"room": room, "message": {"sender": "갑", "text": text}})


Receiver.script, Receiver.got, naps[:], logged[:] = [500], [], [], []
saved = []
hook = stream.Webhook(URL, retries=0, sleep=naps.append, log=logged.append)
hook.send(flat("a", "a1"), "a")  # 500: fails, waits
hook.send(flat("a", "a2"), "a")
hook.send(flat("b", "b1"), "b")
hook.checkpoint("b", lambda: saved.append("b"))
hook.checkpoint("a", lambda: saved.append("a"))
summary = hook.close()
assert [json.loads(body)["text"] for _, body in Receiver.got] == ["a1", "a2", "b1", "a1"], Receiver.got
ids = [headers["X-Agent-Kakao-Delivery"] for headers, _ in Receiver.got]
assert ids[3] == ids[0] and len(set(ids)) == 3, "the retry of a1 keeps a1's delivery id"
assert saved == ["b", "a"] and summary == {"delivered": 3, "failed": 0, "dropped": 0, "pending": 0}, (saved, summary)
# A lone surrogate has no UTF-8 form: it goes out as its JSON escape.
Receiver.script, Receiver.got = [], []
hook = stream.Webhook(URL, retries=0, sleep=naps.append, log=logged.append)
hook.send(flat("a", "깨진 \ud83d 글자"), "a")
assert hook.close()["delivered"] == 1 and json.loads(Receiver.got[0][1])["text"] == "깨진 \ud83d 글자", Receiver.got
# Still failing at the checkpoint: that room's cursor stays, the other room's moves; a later checkpoint catches up.
Receiver.script, Receiver.got, saved[:] = [500, 500], [], []
hook = stream.Webhook(URL, retries=0, sleep=naps.append, log=logged.append)
hook.send(flat("a", "a1"), "a")
hook.checkpoint("a", lambda: saved.append("a"))
hook.send(flat("b", "b1"), "b")
hook.checkpoint("b", lambda: saved.append("b"))
hook.checkpoint("a", lambda: saved.append("a again"))
assert hook.close()["failed"] == 0 and saved == ["b", "a again"], saved
# More failed events than pending: that room's cursor stays put for this run, as after a drop; the others move.
Receiver.script, Receiver.got, saved[:], logged[:] = [500] * 3, [], [], []
hook = stream.Webhook(URL, retries=0, sleep=naps.append, log=logged.append)
hook.pending = 2  # how many failed events a room keeps (the same bound as the queue, which stays roomy here)
for text in ("a1", "a2", "a3"):
    hook.send(flat("a", text), "a")
hook.checkpoint("a", lambda: saved.append("a"))
hook.send(flat("b", "b1"), "b")
hook.checkpoint("b", lambda: saved.append("b"))
summary = hook.close()
assert saved == ["b"] and summary["failed"] == 3 and summary["dropped"] == 0, (saved, summary)
assert any(e["type"] == "cursor_held" and e["room"] == "a" for e in logged), logged

# close(wait) is bounded in all, even when the worker is stuck.
gate = threading.Event()
hook = stream.Webhook(dead, pending=1, sleep=lambda s: gate.wait())
hook.send(line)
hook.send(line)
started = time.monotonic()
hook.close(wait=1)
assert time.monotonic() - started < 1.5, "close waits at most wait seconds"
gate.set()
print("agent-kakao webhook check ok")


class FakeWin:
    def __init__(self):
        self.lines = []

    def chat_windows(self):
        return {"방": [1]}

    def read_raw(self, hwnd):
        return "\n".join(self.lines)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def bridge(tmp):
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"send_enabled": False, "rooms": {"a": {"title": "방"}}}), "utf-8")
    clock, win = Clock(), FakeWin()
    return Bridge(win=win, data=pathlib.Path(tmp) / "d", config=cfg, now=clock, sleep=clock.sleep), win


def texts(result):
    return [e["message"]["text"] for e in result["events"] if not e.get("gap")]


with tempfile.TemporaryDirectory() as tmp:
    b, win = bridge(tmp)
    win.lines = ["[갑] [09:00] 하나", "[갑] [09:01] 둘"]
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == [], "the first look is the baseline"
    win.lines += ["[갑] [09:02] 셋", "[을] [09:03] 넷"]  # arrive while the feed is down
    assert texts(b.watch(["a"], (), duration=6)) == [], "without --since-last a watch starts from now"
    win.lines += ["[갑] [09:04] 다섯"]
    r = b.watch(["a"], (), duration=6, since_last=True)
    assert texts(r) == ["셋", "넷", "다섯"] and all(e["untrusted"] for e in r["events"]), \
        "a plain watch in between does not move the feed's cursor"
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == [], "a restart never replays"
    win.lines += ["[갑] [09:05] 여섯 회의", "[갑] [09:06] 일곱"]
    r = b.watch(["a"], ["회의"], duration=6, since_last=True)
    assert texts(r) == ["여섯 회의"] and r["events"][0]["keywords"] == ["회의"]
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == [], "non-matching messages still move the cursor"
    assert not list((pathlib.Path(tmp) / "d").glob("watch_cursor*.jsonl")), "the cursor is not taken for a room log"

    # More came in than the window holds: a gap, then what is there, once.
    win.lines = [f"[병] [10:{i:02d}] 새 {i}" for i in range(3)]
    r = b.watch(["a"], (), duration=6, since_last=True)
    assert r["events"][0] == {"room": "a", "gap": True, "untrusted": True} and texts(r) == ["새 0", "새 1", "새 2"]

    # A broken cursor file means "start from now", not a crash.
    (pathlib.Path(tmp) / "d" / "watch_cursor" / "default" / "a.json").write_text("{not json", "utf-8")
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == []

    # Named cursors: two feeds on one room (other keywords) never skip each other's messages.
    assert texts(b.watch(["a"], (), duration=6, cursor="urgent")) == [], "a new cursor starts from now"
    win.lines += ["[병] [10:05] 급함", "[병] [10:06] 그냥"]
    assert texts(b.watch(["a"], ["급함"], duration=6, cursor="urgent")) == ["급함"]
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == ["급함", "그냥"], "the default cursor did not move"

    # With a checkpoint (the webhook), the cursor moves only when it says so.
    held = []
    win.lines += ["[병] [10:07] 보류"]
    r = b.watch(["a"], (), duration=6, since_last=True, checkpoint=lambda alias, save: held.append(save))
    assert texts(r) == ["보류"] and held
    assert texts(b.watch(["a"], (), duration=6, since_last=True, checkpoint=lambda alias, save: None)) == ["보류"], \
        "not delivered, so sent again"
    held[-1]()
    assert texts(b.watch(["a"], (), duration=6, since_last=True)) == []

    # Only allowlisted rooms: another room is an error, never an event.
    errors = []
    r = b.watch(["nope"], (), duration=6, since_last=True, on_error=errors.append)
    assert r["events"] == [] and r["errors"] == {"nope": "room_not_allowed"}
    assert errors == [{"type": "error", "room": "nope", "code": "room_not_allowed"}]
    cold = Bridge(data=b.data, config=b.config_path, now=b.now, sleep=b.sleep)
    assert cold.watch(["nope"], (), duration=6)["errors"] == {"nope": "room_not_allowed"}
    assert cold._win is None, "a room off the allowlist never starts the KakaoTalk backend"
print("agent-kakao watch cursor check ok")


@contextlib.contextmanager
def captured():
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    try:
        yield out, err
    finally:
        sys.stdout, sys.stderr = old


# The CLI: --ndjson keeps stdout to events only; the webhook gets the same events.
with tempfile.TemporaryDirectory() as tmp:
    b, win = bridge(tmp)
    win.lines = ["[갑] [09:00] 예전"]

    def arrive(s):
        b.now.t += s
        if len(win.lines) == 1:
            win.lines += ["[갑] [09:01] 새 소식 https://x.y/z", "[을] [09:02] 또"]
    b.sleep = arrive
    Receiver.script, Receiver.got = [], []
    a = {"rooms": "a,nope", "interval": 5, "duration": 6, "ndjson": True, "webhook": URL, "webhook_secret": "k"}
    with captured() as (out, err):
        result = cli.run_watch(b, a)
    lines = out.getvalue().splitlines()
    events = [json.loads(x) for x in lines]
    assert [e["text"] for e in events] == ["새 소식 https://x.y/z", "또"], lines
    assert all(e["type"] == "message" and e["untrusted"] is True and e["room"] == "a" for e in events)
    assert events[0]["links"] == ["https://x.y/z"]
    assert [json.loads(body) for _, body in Receiver.got] == events, "the webhook gets the same events"
    assert result["webhook"]["delivered"] == 2
    assert json.loads(err.getvalue().splitlines()[0]) == {"type": "error", "room": "nope", "code": "room_not_allowed"}

    # Ctrl+C or SIGTERM: a clean result, not a traceback.
    def interrupt(s):
        raise KeyboardInterrupt
    b.sleep = interrupt
    with captured():
        assert cli.run_watch(b, {"rooms": "a", "ndjson": True})["stopped"] == "signal"

    # --webhook with --since-last: an event that never got through is sent again by the next run, never lost.
    win.lines += ["[갑] [09:03] 놓치면 안 됨"]
    b.sleep = b.now.sleep
    with captured():
        cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True, "webhook": URL})  # baseline
    win.lines += ["[갑] [09:04] 배달 실패"]
    Receiver.script, Receiver.got = [400], []
    with captured():
        r = cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True, "webhook": URL})
    assert r["webhook"]["failed"] == 1 and len(Receiver.got) == 1
    Receiver.script, Receiver.got = [], []
    with captured():
        r = cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True, "webhook": URL})
    assert [json.loads(body)["text"] for _, body in Receiver.got] == ["배달 실패"] and r["webhook"]["delivered"] == 1
    Receiver.got = []
    with captured():
        cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True, "webhook": URL})
    assert Receiver.got == [], "delivered, so the cursor moved"

    # The reader went away (watch --ndjson | head -1): a clean stop, stdout pointed at devnull.
    class Gone(io.StringIO):
        def __init__(self, fd):
            super().__init__()
            self.fd = fd

        def write(self, text):
            raise BrokenPipeError(32, "Broken pipe")

        def fileno(self):
            return self.fd
    read_end, write_end = os.pipe()
    win.lines += ["[갑] [09:05] 하나 더"]
    with captured():
        sys.stdout = Gone(write_end)
        r = cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True})
    os.close(read_end)
    os.close(write_end)
    assert r["stopped"] == "stdout_closed", r

    # Windows reports a closed pipe as EINVAL: a stop only when a second flush fails too. Any other OSError is real.
    class Invalid(Gone):
        flushes = 0

        def write(self, text):
            raise OSError(errno.EINVAL, "Invalid argument")

        def flush(self):
            Invalid.flushes += 1
            raise OSError(errno.EINVAL, "Invalid argument")

    class Once(Gone):
        def write(self, text):
            Once.write = io.StringIO.write
            raise OSError(errno.EINVAL, "Invalid argument")

    class Full(Gone):
        def write(self, text):
            raise OSError(errno.ENOSPC, "No space left on device")
    for kind, expect in ((Invalid, "stdout_closed"), (Once, errno.EINVAL), (Full, errno.ENOSPC)):
        read_end, write_end = os.pipe()
        win.lines += [f"[갑] [09:06] {kind.__name__}"]
        try:
            with captured():
                sys.stdout = kind(write_end)
                r = cli.run_watch(b, {"rooms": "a", "duration": 6, "ndjson": True, "since_last": True})
        except OSError as e:
            r = e.errno
        finally:
            os.close(read_end)
            os.close(write_end)
        assert (r["stopped"] if isinstance(r, dict) else r) == expect, (kind, r)
    assert Invalid.flushes >= 1, "EINVAL was confirmed by a second flush"
    # With real buffering a small failed line stays in the buffer, so the second flush retries it (also with
    # write_through, as under python -u); once the pipe works again, an EINVAL from elsewhere is not a closed stdout.
    # A line larger than the buffer is dropped when it fails; the real pipe below covers that.
    class Pipe(io.RawIOBase):
        closed_pipe = True

        def writable(self):
            return True

        def write(self, data):
            if Pipe.closed_pipe:
                raise OSError(errno.EINVAL, "Invalid argument")
            return len(data)
    for size, through in ((10, False), (10, True)):
        Pipe.closed_pipe = True
        with captured():
            sys.stdout = real = io.TextIOWrapper(io.BufferedWriter(Pipe()), write_through=through)
            try:
                print("x" * size, flush=True)
            except OSError as e:
                assert cli.stdout_closed(e), (size, through)
            else:
                raise AssertionError("the write should have failed")
            Pipe.closed_pipe = False
            assert not cli.stdout_closed(OSError(errno.EINVAL, "elsewhere"))
            real.close()
    # A real pipe whose reader went away (`watch --ndjson | head -1`): Windows reports EINVAL, POSIX a broken pipe.
    # The line is larger than the buffer, so nothing is left in it for a second flush to retry.
    for size in (10, 20000):
        read_end, write_end = os.pipe()
        os.close(read_end)
        with captured():
            sys.stdout = real = io.TextIOWrapper(open(write_end, "wb", closefd=True), encoding="utf-8")
            try:
                print("x" * size, flush=True)
            except OSError as e:
                assert cli.stdout_closed(e), (size, e)
            else:
                raise AssertionError("a write to a pipe with no reader should fail")
            try:
                real.close()
            except OSError:
                pass  # the close flushes what is left into the same closed pipe
    read_end, write_end = os.pipe()  # a live pipe: an EINVAL from elsewhere is not a closed stdout
    with captured():
        sys.stdout = real = io.TextIOWrapper(open(write_end, "wb", closefd=True), encoding="utf-8")
        assert not cli.stdout_closed(OSError(errno.EINVAL, "elsewhere"))
        real.close()
    os.close(read_end)
    assert cli.stdout_closed(BrokenPipeError()) and cli.stdout_closed(OSError(errno.EPIPE, "x"))
    assert not cli.stdout_closed(OSError(errno.EACCES, "x")) and not cli.stdout_closed(OSError("no errno"))

    # Refused before anything is read.
    out = cli.envelope("watch", lambda: cli.run_watch(b, {"rooms": "a", "webhook": "http://example.com/h"}))
    assert out["ok"] is False and out["error"]["code"] == "webhook_refused"
    assert cli.envelope("watch", lambda: cli.run_watch(b, {"webhook_secret": "x"}))["error"]["code"] == "invalid_args"
    assert cli.envelope("watch", lambda: cli.run_watch(b, {"webhook": URL, "webhook_secret": " "}))["error"]["code"] \
        == "invalid_args", "an empty secret is refused, not silently unsigned"

# Two processes on different rooms keep both cursors.
with tempfile.TemporaryDirectory() as tmp:
    import subprocess
    script = pathlib.Path(tmp) / "feed.py"
    script.write_text(f"""
import json, pathlib, sys
sys.path.insert(0, {str(pathlib.Path(__file__).resolve().parents[1])!r})
from agent_kakao.core import Bridge
room, n = sys.argv[1], 0
class Win:
    def chat_windows(self):
        return {{room: [1]}}
    def read_raw(self, hwnd):
        return "\\n".join(f"[갑] [09:00] {{room}} {{i}}" for i in range(n))
def sleep(s):
    global n
    n += 1
b = Bridge(win=Win(), data=pathlib.Path(sys.argv[2]), config=pathlib.Path(sys.argv[3]), now=lambda: n, sleep=sleep)
print(len(b.watch([room], (), duration=40, since_last=True)["events"]))
""", "utf-8")
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"rooms": {"x": {"title": "x"}, "y": {"title": "y"}}}), "utf-8")
    procs = [subprocess.Popen([sys.executable, str(script), room, str(pathlib.Path(tmp) / "d"), str(cfg)],
                              stdout=subprocess.PIPE) for room in ("x", "y")]
    outs = [p.communicate(timeout=60) for p in procs]
    assert all(p.returncode == 0 and o[0].strip() == b"40" for p, o in zip(procs, outs)), outs
    for room in ("x", "y"):
        saved = json.loads((pathlib.Path(tmp) / "d" / "watch_cursor" / "default" / f"{room}.json").read_text("utf-8"))
        assert saved["messages"][-1]["text"] == f"{room} 39", (room, saved["messages"][-1])

# A real process: SIGTERM (Ctrl+Break on Windows) ends it cleanly, with nothing but events on stdout.
with tempfile.TemporaryDirectory() as tmp:
    import signal
    import subprocess
    (pathlib.Path(tmp) / "config.json").write_text(json.dumps({"send_enabled": False, "rooms": {}}), "utf-8")
    windows = sys.platform == "win32"
    proc = subprocess.Popen([sys.executable, "-m", "agent_kakao.cli", "watch", "--rooms", "nope", "--ndjson"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "AGENT_KAKAO_HOME": tmp, "PYTHONUTF8": "1"},
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0)
    first = json.loads(proc.stderr.readline())  # the room error: the loop is running
    assert first == {"type": "error", "room": "nope", "code": "room_not_allowed"}, first
    proc.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0 and out == b"", (proc.returncode, out, err)
    end = json.loads(err.decode("utf-8").strip().splitlines()[-1])
    assert end["ok"] is True and end["data"]["stopped"] == "signal", end

# MCP: since_last is a kakao_watch argument; the webhook, ndjson and hook stay CLI only.
flags = {f for f, _, _ in cli.COMMANDS["watch"][2]}
assert {"--since-last", "--cursor"} <= flags and not flags & {"--webhook", "--webhook-secret", "--ndjson", "--hook"}
watch = cli.parser()._subparsers._group_actions[0].choices["watch"]
assert {"--webhook", "--webhook-secret", "--ndjson", "--since-last"} <= set(watch._option_string_actions)
server.shutdown()
print("agent-kakao watch stream cli check ok")
