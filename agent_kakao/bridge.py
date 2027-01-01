"""The policy layer agents call: allowlist, send limits, approvals, logs and state, on top of a platform backend."""
import hashlib
import json
import math
import os
import pathlib
import re
import stat
import sys
import tempfile
import time
import unicodedata
from .errors import KakaoError
from .messages import (URL_RE, as_logged, clock_fits, export_tail, export_title, find_messages, minutes_apart,
                       new_since, new_since_at, overview, parse, same_message, same_text, search_messages, truncated,
                       when)
from . import backends
from .backends import approve_dialog
from .backends import ocr as ocr_mod


HOME = pathlib.Path(os.environ.get("AGENT_KAKAO_HOME") or pathlib.Path.home() / ".agent-kakao")
CONFIG = HOME / "config.json"
DATA = HOME / "data"

# history with "history_export": these failures of KakaoTalk's own save fall back to scrolling. control_not_found is
# a chat window without a visible input box (a room you cannot write in), which scrolling reads fine. Anything else
# (KakaoTalk not running, the clipboard holding a file) would stop the scroll too, so it is raised as it is.
EXPORT_FALLBACK = frozenset({"control_not_found", "focus_failed", "input_not_empty", "screen_locked", "save_dialog_not_found",
                             "save_dialog_unexpected", "export_timeout", "export_unreadable", "export_room_mismatch",
                             "export_incomplete"})
# The names the backend's export_all gives its files. Only these are ever swept from saved-chats.
EXPORT_FILES = "agent-kakao-export-" + "[0-9a-f]" * 32 + ".txt"


# Risk variables. Each can be set in a room, then in config "defaults", then here.
DEFAULTS = {
    "send": True,
    "approve": False,
    "max_per_minute": 10,
    "min_interval_s": 3,
    "max_sends": None,
    "max_chars": 1000,
    "reply_wait_s": None,
    "keep_messages": None,
    "poll_s": 2,
    "auto_open": True,
    "duplicate_window_s": 60,
    "signature": None,
    "queue_when_locked": True,
    "max_unconfirmed": 2,
    "autoreply_max_per_hour": None,  # opt-in cap: autoreply sends at most this many replies per room per hour
    "lock_wait_s": 60,  # how long a command waits in line for KakaoTalk before it gives up with busy
}
TESTED_KAKAO = ("26.10.0",)  # KakaoTalk versions this release was tried against

# Refused while the config's "safe_mode" is on: they change or remove what is already in a chat, leave rooms,
# send files, or send later without anyone watching. selftest edits and unsends its own message.
SAFE_MODE_BLOCKS = ("edit", "unsend", "send-file", "schedule", "autoreply", "leave", "leave-channels", "selftest")
# Refused as well under "safe_mode": "strict": every message going out, including queued ones and a hook's send.
# `send --dry-run` sends nothing and stays allowed.
STRICT_BLOCKS = ("send", "ask", "flush", "run", "reply", "react")
SAFE_LEVELS = ("off", "on", "strict")
# Reaction kinds `react --type` takes: KakaoTalk's first six (사랑, 엄지척, 체크, 웃음, 놀라움, 슬픔), in its order.
REACTIONS = ("heart", "like", "check", "smile", "wow", "sad")


def safe_level(cfg):
    """0 off, 1 on (any other truthy value, as before), 2 strict. Older versions read "strict" as plain on."""
    value = cfg.get("safe_mode")
    return 2 if value == "strict" else int(bool(value))


TICKET_GRACE_S, TICKET_STALE_S = 2.0, 5.0  # the UI lock's line: a new ticket is kept, an untouched one passed over
CLOCKS_TAIL = 50  # newest log lines whose time source is kept beside the log (#53)
LOOSE_LAST_MIN = 2  # edit/unsend: how far a hovered row's inherited time may be from the sent message's (#53)
UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
REPLY_TO = re.compile(r"(.+?)\s*에게\s*답장")  # a reply's drawn header line: who the quoted message was from


def _stamp(message):
    """Where a message sits in time, as the copy gave it: date (None when the copy had no date line) and time."""
    return {"date": message.get("date") or None, "time": message.get("time") or None} if message else None


def coverage(messages, dropped_before=False, complete=False, stop_reason="unknown", **extra):
    """How much a read covers. rows: messages returned; oldest/newest: the first and last of them; truncated_before:
    the oldest returned message when older ones were dropped by a limit (None otherwise); complete: true only when
    the reply provably holds the whole history it describes; stop_reason: why reading stopped."""
    return {"rows": len(messages), "oldest": _stamp(messages[0] if messages else None),
            "newest": _stamp(messages[-1] if messages else None),
            "truncated_before": _stamp(messages[0]) if dropped_before and messages else None,
            "complete": bool(complete), "stop_reason": stop_reason, **extra}


def snapshot_id(messages):
    """A short id for a loaded transcript; any change to it (a new, edited or deleted message) changes the id."""
    key = json.dumps([[m.get("date"), m.get("time"), m.get("sender"), m.get("text")] for m in messages], ensure_ascii=False)
    return hashlib.sha1(key.encode("utf-8", "backslashreplace")).hexdigest()[:16]


KINDS = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp"},
    "audio": {".m4a", ".mp3", ".aac", ".wav", ".ogg", ".amr"},
    "video": {".mp4", ".mov", ".avi", ".mkv", ".webm"},
    "document": {".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".zip"},
}


def documents_dir():
    """The Documents folder, following a OneDrive redirect."""
    if sys.platform == "win32":
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
            return pathlib.Path(buf.value)
    return pathlib.Path.home() / "Documents"


def default_download_dir(platform=None):
    """Where KakaoTalk saves received files unless download_dir says otherwise. Windows: Documents\\카카오톡 받은 파일.
    macOS: the Downloads folder (the sandboxed app's own Downloads links there; live, 26.10.0), which also holds what
    other apps downloaded."""
    if (platform or sys.platform) == "darwin":
        return pathlib.Path.home() / "Downloads"
    return documents_dir() / "카카오톡 받은 파일"


def broad_folder(folder):
    """Whether folder is one that holds far more than KakaoTalk's files: the home folder or any folder above it (a
    drive or filesystem root, /Users), or Downloads or Documents themselves. A folder inside them is not broad."""
    def key(p):
        try:
            p = p.expanduser().resolve()
        except (OSError, RuntimeError):
            p = p.expanduser().absolute()
        return os.path.normcase(str(p))
    def same(a, b):  # also on a case-insensitive disk, where ~/downloads is ~/Downloads
        if key(a) == key(b):
            return True
        try:
            return os.path.samefile(a.expanduser(), b)
        except (OSError, ValueError):
            return False
    home = pathlib.Path.home()
    here = pathlib.Path(key(folder))
    return here == here.parent or any(same(folder, p) for p in (
        home / "Downloads", home / "Documents", documents_dir(), home, *home.parents))


def download_folder(cfg, platform=None):
    """(folder, top_only): the download folder, and whether only its top level counts. The macOS default is top level
    only, since it is all of ~/Downloads. Windows' 카카오톡 받은 파일 and a folder set in download_dir keep their
    subfolders, unless download_top_only is true (opt-in) and download_dir is a broad folder (home, Downloads,
    Documents or a folder above home): that one is then read at its top level only."""
    if cfg.get("download_dir"):
        folder = pathlib.Path(cfg["download_dir"])
        return folder, cfg.get("download_top_only") is True and broad_folder(folder)
    return default_download_dir(platform), (platform or sys.platform) == "darwin"


def kind_of(path):
    ext = path.suffix.lower()
    return next((k for k, exts in KINDS.items() if ext in exts), "other")


RETRY_SKIP_MAX = 7  # watch: a room that keeps failing is tried at least every 8th poll
# watch --on-signal, in seconds. A room is read SIGNAL_SETTLE after its window starts to flash (measured: a copy 1.5 to
# 2.2 s after the first flash had the new message) and, while the flashing goes on, once more SIGNAL_REPEAT after that
# read (the polling watch's default interval). A flash within SIGNAL_BURST of the last one belongs to the same burst
# (measured: 1.06 s apart). Never two reads of a room closer than SIGNAL_GAP, which is also how often the window of
# a closed room is looked for.
SIGNAL_SETTLE, SIGNAL_REPEAT, SIGNAL_BURST, SIGNAL_GAP = 1.5, 15, 3, 5
# unread and rooms --folder, by whether the backend can tell channel rooms apart (channelsDetected).
CHANNELS_NOTE = {True: "channel rooms are counted, not named",
                 False: "channel rooms cannot be told apart here yet and are listed like any room"}


class Bridge:
    deferred_ocr = None  # a list while the CLI holds the UI lock: OCR of captures then runs after it is released
    def __init__(self, win=None, approve=approve_dialog, data=DATA, config=CONFIG, now=time.time, sleep=time.sleep):
        self._win, self.approve, self.data, self.config_path = win, approve, pathlib.Path(data), pathlib.Path(config)
        self.now, self.sleep = now, sleep
        self._background = None
        self._never_open = False

    def lock(self):
        """One KakaoTalk action at a time across CLI and MCP processes: they share the clipboard, focus and mouse.
        First come, first served: each waiter takes a numbered ticket in ui.queue, and only the oldest live ticket may
        take ui.lock, so a watch that locks again for its next room waits behind a send that came earlier.
        A waiter keeps its ticket file locked, so the ticket of a process that died is found and removed."""
        import contextlib
        if sys.platform == "win32":
            import msvcrt

            def try_lock(f):
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock(f):
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def try_lock(f):
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def unlock(f):
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

        def age(path):
            """Seconds since the ticket was taken, from its name (time.time_ns() first)."""
            try:
                return time.time() - int(path.name.split("-", 1)[0]) / 1e9
            except ValueError:
                return TICKET_GRACE_S + 1

        def live(path):
            """Whether a ticket's owner is still waiting. A live owner holds the ticket's lock and touches it every
            look; a ticket nobody locks is a dead owner's and is removed, unless it is so new that its owner may not
            have locked it yet. A locked ticket not touched for TICKET_STALE_S (its owner stopped: Ctrl-Z, a
            debugger) is passed over but kept, so a stopped waiter never holds up everyone behind it."""
            try:
                with open(path, "r+b") as other:  # never create: a ticket gone meanwhile is simply not live
                    try:
                        try_lock(other)
                    except OSError:
                        try:
                            return time.time() - path.stat().st_mtime < TICKET_STALE_S
                        except OSError:
                            return False
                    unlock(other)
            except OSError:  # gone, or (Windows) being removed by its owner
                return False
            if age(path) < TICKET_GRACE_S:
                return True
            try:
                path.unlink()
            except OSError:
                pass
            return False

        def holder():
            try:
                return json.loads((self.data / "ui.owner").read_text("utf-8"))
            except (OSError, ValueError):
                return {}

        def busy(waited):
            who = holder()
            detail = f"another agent-kakao command is using KakaoTalk; waited {waited:.0f} s"
            if isinstance(who, dict) and who.get("command"):
                detail += f" behind {who['command']} (pid {who.get('pid')}, " \
                          f"{max(0, time.time() - who.get('since', time.time())):.0f} s)"
            else:
                detail += " in line behind another waiting command"
            return KakaoError("busy", detail)

        def wait_limit():
            try:
                value = self.var({}, "lock_wait_s")
                value = float(DEFAULTS["lock_wait_s"] if value is None else value)
            except (OSError, ValueError, TypeError, AttributeError):
                return DEFAULTS["lock_wait_s"]
            return min(max(value, 0), 3600) if math.isfinite(value) else DEFAULTS["lock_wait_s"]

        def leave(mine, ticket):
            try:
                unlock(mine)
            except OSError:
                pass
            mine.close()
            try:
                ticket.unlink()
            except OSError:
                pass

        @contextlib.contextmanager
        def held():
            if getattr(self, "_lock_depth", 0):  # already held by this process: nest without locking again
                self._lock_depth += 1
                try:
                    yield
                finally:
                    self._lock_depth -= 1
                return
            queue = self.data / "ui.queue"
            queue.mkdir(parents=True, exist_ok=True)
            wait_s = wait_limit()
            ticket = queue / f"{time.time_ns():020d}-{os.getpid():08d}-{os.urandom(3).hex()}"
            mine = open(ticket, "a+b")
            try:
                for _ in range(40):  # another waiter may be probing it this instant (it keeps new tickets)
                    try:
                        try_lock(mine)  # held while waiting: tells others this ticket is alive
                        break
                    except OSError:
                        time.sleep(0.005)
                else:
                    raise KakaoError("busy", "could not join the line for KakaoTalk; try again")
                with open(self.data / "ui.lock", "a+b") as f:
                    start = self.now()
                    while True:
                        try:
                            os.utime(ticket)  # still waiting: see live()
                        except OSError:
                            pass
                        first = all(not live(t) for t in sorted(queue.iterdir()) if t.name < ticket.name)
                        if first:
                            try:
                                try_lock(f)
                                break
                            except OSError:
                                pass
                        if self.now() - start > wait_s:
                            raise busy(self.now() - start)
                        time.sleep(0.05)
                    try:
                        try:
                            (self.data / "ui.owner").write_text(json.dumps(
                                {"pid": os.getpid(), "command": getattr(self, "lock_label", None) or "agent-kakao",
                                 "since": time.time()}), "utf-8")
                        except OSError:
                            pass
                        leave(mine, ticket)  # out of the line before the work, so a newer waiter becomes first
                        self._lock_depth = 1
                        yield
                    finally:
                        self._lock_depth = 0
                        try:
                            (self.data / "ui.owner").unlink()
                        except OSError:
                            pass
                        unlock(f)
            finally:
                if not mine.closed:
                    leave(mine, ticket)
        return held()

    @property
    def win(self):
        """Created on first use, so config and skills commands run on any OS."""
        if self._win is None:
            self._win = backends.pick()
        return self._win

    def config(self):
        try:
            cfg = json.loads(self.config_path.read_text("utf-8")) if self.config_path.exists() else {"rooms": {}}
        except (ValueError, OSError) as exc:
            if self._background is None:
                raise
            raise KakaoError("background_unavailable", "could not recheck the configuration") from exc
        if self._background is not None and cfg != self._background[0]:
            raise KakaoError("background_unavailable", "the configuration changed during the action")
        return cfg

    def _safe(self, action):
        """Refuse a higher-risk action while safe mode is on (or, for sends, strict). Only a person at a terminal
        lowers it."""
        level = safe_level(self.config())
        if (level >= 1 and action in SAFE_MODE_BLOCKS) or (level >= 2 and action in STRICT_BLOCKS):
            raise KakaoError("safe_mode", f"{action} is refused in safe mode{' (strict)' if level >= 2 else ''}. A "
                             "person can turn it off in a terminal with `agent-kakao safe-mode off`")

    def var(self, room, key):
        for source in (room, self.config().get("defaults", {}), DEFAULTS):
            if key in source:
                return source[key]

    def room(self, alias):
        """An allowlisted alias, or, with read_any/send_any on, any exact chat title."""
        cfg = self.config()
        room = cfg.get("rooms", {}).get(alias)
        if room:
            return room
        if cfg.get("read_any") or cfg.get("send_any"):
            return {"title": alias, "send": bool(cfg.get("send_any"))}
        raise KakaoError("room_not_allowed", f"{alias}; add it, or turn on read_any")

    def hwnd(self, room):
        found = self.win.chat_windows().get(room["title"], [])
        if self._background is not None:
            self.config()  # recheck the allowlist and switches before using the pinned window
            if found != [self._background[1]]:
                raise KakaoError("background_unavailable", "the background chat changed")
            return found[0]
        if not found and not self._never_open and self.var(room, "auto_open"):
            if hasattr(self.win, "room_search"):
                self.win.room_search = bool(self.config().get("room_search"))
            found = [self.win.open_room(room["title"])]
        if not found:
            raise KakaoError("room_not_open", "open this room in its own KakaoTalk window, or turn on auto_open")
        if len(found) > 1:
            raise KakaoError("room_ambiguous", "several windows have this title")
        return found[0]

    def _background_action(self, alias, action, run, dry_run=False):
        """Under the usual UI lock, bind one action (including its read-back) to one existing window."""
        cfg = self.config()
        room = cfg.get("rooms", {}).get(alias)
        if not room:
            raise KakaoError("room_not_allowed", "background mode requires an allowlisted alias")
        self._background = cfg, None
        pinned = False
        try:
            if not dry_run:
                self._safe(action)
            if not cfg.get("send_enabled", True) or not self.var(room, "send"):
                raise KakaoError("send_disabled", "sending must be enabled for this room")
            if self.var(room, "approve"):
                raise KakaoError("background_unavailable", "this room requires an approval dialog")
            if not hasattr(self.win, "background_chat"):
                raise KakaoError("background_unsupported", "this platform has no background mode")
            pinned = True
            with self.win.background_chat(room["title"], guard=self.config) as hwnd:
                self._background = cfg, hwnd
                result = run()
        except Exception as e:
            if pinned and self.win.background_restore_failed:  # the failure must not hide the unrestored window
                e.background_restore_failed = True
            raise
        finally:
            self._background = None
        if self.win.background_restore_failed:
            result["background_restore_failed"] = True
        return result

    def rooms(self, offline=False):
        open_titles = None if offline else set(self.win.chat_windows())
        cfg = self.config()
        default_send = cfg.get("defaults", {}).get("send", DEFAULTS["send"])
        return [{"alias": alias, "title": room["title"],
                 "open": None if offline else room["title"] in open_titles,
                 "send": bool(room.get("send", default_send))}
                for alias, room in cfg.get("rooms", {}).items()]

    def _me(self, alias, state=None):
        """Our sender name in this room. A backend that names our own messages with a fixed token (own_sender, read
        from its class so a stand-in is never asked) gives it; otherwise it is what the first verified send taught."""
        if self._win is not None:
            own = getattr(type(self._win), "own_sender", None)
        else:
            own = backends.own_sender()  # no backend yet (a fresh process running wait or missed): ask the platform
        return own or (state or self.state())["rooms"].get(alias, {}).get("me")

    def _log(self, alias):
        return self.data / (UNSAFE_NAME.sub("_", alias).strip(" .") + ".jsonl")

    def _state_path(self):
        return self.data / "state.json"

    def state(self):
        path = self._state_path()
        return json.loads(path.read_text("utf-8")) if path.exists() else {"sends": [], "rooms": {}}

    def _save_state(self, state):
        self._write_json(self._state_path(), state)

    def mark_state(self, key):
        """Set a true flag in state.json (read, change, write)."""
        state = self.state()
        state[key] = True
        self._save_state(state)

    def saved(self, alias):
        path = self._log(alias)
        return self._read_log(path) if path.exists() else []

    @staticmethod
    def _read_log(path):
        """The messages of a log. Split on newlines only: a text may hold U+2028, U+2029 or U+0085, which json writes as
        they are and splitlines() breaks at."""
        return [json.loads(x) for x in path.read_text("utf-8").split("\n") if x]

    def _clocks_path(self, alias):
        log = self._log(alias)
        return log.with_name(log.stem + ".time_from.json")

    def _saved_from(self, alias, saved):
        """Where each logged message's time came from (own, next, previous; None when not known), lined up with
        saved, or None. Kept beside the log for its newest CLOCKS_TAIL lines, so the log holds only messages; a log
        whose length or tail no longer matches (rewritten by history or an older version, edited by hand) has none."""
        try:
            got = json.loads(self._clocks_path(alias).read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if (not isinstance(got, dict) or got.get("count") != len(saved)
                or got.get("tail_hash") != self._tail_hash(saved)):
            return None
        tail = got.get("tail")
        if not isinstance(tail, list) or len(tail) > len(saved):
            return None
        return [None] * (len(saved) - len(tail)) + [t if t in ("own", "next", "previous") else None for t in tail]

    @staticmethod
    def _tail_hash(lines):
        """A hash of the log's newest CLOCKS_TAIL lines, so a sidecar is used only with the log it was written for."""
        tail = "".join(json.dumps(m, ensure_ascii=False, sort_keys=True) + "\n" for m in lines[-CLOCKS_TAIL:])
        return hashlib.sha256(tail.encode("utf-8", "backslashreplace")).hexdigest()

    def _write_log(self, alias, lines, froms, keep):
        stored, froms = (lines[-keep:], froms[-keep:]) if keep else (lines, froms)
        self.data.mkdir(parents=True, exist_ok=True)
        # backslashreplace: a lone surrogate has no UTF-8 form, and \udXXX is its JSON escape, so it reads back the same.
        self._log(alias).write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in stored), "utf-8", "backslashreplace")
        self._clocks_path(alias).write_text(json.dumps({"count": len(stored), "tail_hash": self._tail_hash(stored),
                                                        "tail": froms[-CLOCKS_TAIL:]}), "utf-8")
        return stored

    def sync(self, alias):
        """Read the room and append unseen messages to its log. Return only the unseen ones.
        A macOS row's time can be read wrong: a hovered row hides its time label and takes an earlier one (#53). So a
        message matches its logged copy when only an inexact time differs, and an exact reading fixes the other one:
        the log is corrected, or this read takes the logged time."""
        room = self.room(alias)  # the allowlist first, before the backend even starts
        current = parse(self.win.read_raw(self.hwnd(room)))
        self.current = current
        self.current_meta = self._meta(len(current))
        clocks = self.current_meta["clocks"]
        saved = self.saved(alias)
        saved_from = self._saved_from(alias, saved)
        if clocks is None and saved_from is None:
            fresh, changed = new_since(saved, current), False
        else:
            saved_from = saved_from or [None] * len(saved)
            fresh, aligned = new_since_at(saved, current, saved_from, clocks)
            # Only when the read ends with the log's tail do the two line up; after an edited tail they may not.
            changed = aligned and self._settle_times(saved, saved_from, current, clocks, len(current) - len(fresh))
        if fresh or changed:
            new_from = clocks[len(current) - len(fresh):] if clocks is not None else [None] * len(fresh)
            self._write_log(alias, saved + fresh, (saved_from or [None] * len(saved)) + new_from,
                            self.var(self.room(alias), "keep_messages"))
        return fresh

    @staticmethod
    def _settle_times(saved, saved_from, current, clocks, end):
        """Walk back over the messages this read shares with the log (current[:end] ends with the log's tail). Where
        one reading of a time is exact (own) and the other was not, the exact one wins in both. True when the log
        changed."""
        changed, i, j = False, len(saved) - 1, end - 1
        cf = clocks or [None] * len(current)
        for _ in range(CLOCKS_TAIL):
            if i < 0 or j < 0 or not same_message(saved[i], saved_from[i], current[j], cf[j]):
                break
            if saved[i] != current[j]:
                if cf[j] == "own" and saved_from[i] in ("next", "previous"):
                    saved[i] = {**saved[i], "time": current[j]["time"]}
                    saved_from[i], changed = "own", True
                elif saved_from[i] == "own" and cf[j] in ("next", "previous") and clocks is not None:
                    current[j]["time"], clocks[j] = saved[i]["time"], "own"
            i, j = i - 1, j - 1
        return changed

    def _meta(self, count):
        """What the backend reported about the read it just made: each message's sender_source (Windows names every
        sender in its copy: explicit; a macOS list that does not line up with the parsed messages is not used), the
        rows it skipped, whether older history shows as not loaded (None when the backend cannot tell), which
        messages are replies (macOS only), and the window and message-list frames their quote boxes are measured in."""
        meta = getattr(self.win, "last_meta", None) if self._win is not None else None
        if not isinstance(meta, dict):
            return {"sources": ["explicit"] * count, "skipped": 0, "older_hidden": None, "split": False,
                    "time_from": None, "clocks": None, "replies": None, "window": None, "view": None}
        sources = meta.get("sender_source")
        clocks = meta.get("time_from")
        replies = meta.get("reply")
        # Rows between messages that could not be read are messages missing from the transcript: count them as
        # skipped, so nothing that depends on an unbroken window claims to be complete.
        return {"sources": sources if isinstance(sources, list) and len(sources) == count else [None] * count,
                "skipped": meta.get("skipped", 0) + meta.get("unreadable", 0), "older_hidden": meta.get("older_hidden"),
                "split": meta.get("split") is not False,
                # unknown (not lined up) means any time may have come from an earlier message
                "time_from": clocks if isinstance(clocks, list) and len(clocks) == count else ["previous"] * count,
                # Only a list that lines up says which times are exact; sync matches loosely only then. A list
                # that does not line up (a row parse() reads differently from the backend) is not trusted at all:
                # clocks is None and sync compares exactly, as before #53.
                "clocks": clocks if isinstance(clocks, list) and len(clocks) == count else None,
                # Which messages are replies, and where each one's quote is drawn: only a list that lines up.
                "replies": replies if isinstance(replies, list) and len(replies) == count else None,
                "window": meta.get("window"), "view": meta.get("view")}

    def _annotated_at(self, indexes):
        """Copies of the messages of self.current at these indexes, with sender_source and text_exact (copied text,
        not recognized), and on a reply is_reply and, when the quote is a text the backend could read, quote (exact).
        Copies, so nothing stored or compared (logs, cursors, fingerprints) ever holds these keys."""
        sources = self.current_meta["sources"]
        replies = self.current_meta.get("replies") or [None] * len(self.current)
        out = []
        for i in indexes:
            m = {**self.current[i], "sender_source": sources[i], "text_exact": True}
            if replies[i]:
                m["is_reply"] = True
                if replies[i].get("quote") is not None:
                    m["quote"], m["quote_exact"] = replies[i]["quote"], True
            out.append(m)
        return out

    def read(self, alias, limit=30, offset=0, snapshot=None, with_quotes=False):
        """The newest limit loaded messages. offset skips that many of the newest, for paging older over the same
        snapshot; a snapshot that no longer matches the room is snapshot_changed (start again from offset 0).
        with_quotes recognizes the quotes of returned replies the backend could not read as text (see _quotes)."""
        offset = offset or 0
        if offset < 0:
            raise KakaoError("invalid_args", "offset is 0 or more")
        if (offset or snapshot) and limit < 1:
            raise KakaoError("invalid_args", "paging needs -n of 1 or more")
        if offset and not snapshot:
            raise KakaoError("invalid_args", "an offset needs the snapshot the first page returned")
        fresh = self.sync(alias)
        current = self.current
        snap = snapshot_id(current)
        if snapshot and snapshot != snap:
            raise KakaoError("snapshot_changed", "the room changed since that page; read again from the first page")
        if offset:
            end = max(0, len(current) - offset)
            tail = current[max(0, end - limit):end] if limit > 0 else []
        else:
            end = len(current)
            tail = current[-limit:]
        for m in tail:
            m["links"] = URL_RE.findall(m["text"])
        start = end - len(tail)
        meta = self.current_meta
        # No 지난 대화 보기 row is the only end signal, and it is not proven to mean the start of the room (kept
        # unchecked in docs/MACOS_NOTES.md), so a read never claims the whole history.
        ended = start == 0 and not offset and meta["older_hidden"] is False and not meta["skipped"]
        reason = "limit" if start > 0 else "end_of_list" if ended else "loaded_window"
        messages = self._annotated_at(range(start, start + len(tail)))
        if with_quotes:
            self._quotes(alias, messages, start)
        return {"untrusted": True, "new_count": len(fresh), "messages": messages,
                "coverage": coverage(tail, start > 0, False, reason, loaded=len(current), skipped=meta["skipped"],
                                     older_hidden=meta["older_hidden"]),
                "snapshot": snap, "offset": offset, "has_more": start > 0,
                "next_offset": offset + len(tail) if start > 0 else None}

    def _quotes(self, alias, messages, start):
        """Recognize the drawn quote of each reply among messages (self.current from start on) that has none: one
        capture of the chat window, taken now while the read's frames still hold, then OCR, which runs after the UI
        lock is released when the CLI holds it (deferred_ocr) and inline otherwise. A line belongs to the reply whose
        quote_box holds its centre; a leading `<name>에게 답장` line goes to reply_to, the rest to quote (recognized,
        so quote_exact false). Nothing here fails the read: a reply it cannot do gets quote_error instead
        (no_region, not_visible: scrolled out of the window, not_recognized, or the capture's or OCR's error code).
        The capture is a temporary PNG in the data folder, deleted once recognized."""
        replies = self.current_meta.get("replies") or [None] * len(self.current)
        wanted = [(m, (replies[start + k] or {}).get("quote_box")) for k, m in enumerate(messages)
                  if m.get("is_reply") and "quote" not in m]
        window = self.current_meta.get("window")
        # Visible means inside the message list's viewport (else the window), top to bottom only: a row never
        # scrolls sideways, and a box clipped by the header or the input box would read their text as the quote.
        view = self.current_meta.get("view") or window
        todo = []
        for m, box in wanted:
            if not box or not window:
                m["quote_error"] = "no_region"
            elif not (view[1] <= box[1] and box[1] + box[3] <= view[1] + view[3]):
                m["quote_error"] = "not_visible"
            else:
                todo.append((m, box))
        if not todo:
            return
        from . import ui
        path = None
        try:
            ocr_mod.available()
            capture = getattr(self.win, "window_capture", None)
            if capture is None:
                raise KakaoError("capture_unsupported", "this backend cannot capture a chat window")
            width, height, px = capture(self.hwnd(self.room(alias)))
            self.data.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix="quote-", suffix=".png", dir=self.data)
            path = pathlib.Path(name)
            with os.fdopen(fd, "wb") as f:
                f.write(px if bytes(px[:8]) == b"\x89PNG\r\n\x1a\n" else ui.png_bytes(width, height, px))
        except (KakaoError, OSError) as e:
            if path is not None:
                path.unlink(missing_ok=True)
            for m, _ in todo:
                m["quote_error"] = e.code if isinstance(e, KakaoError) else "capture_failed"
            return

        def recognize():
            try:
                lines = ocr_mod.recognize(path)["lines"]
            except (KakaoError, OSError) as e:
                for m, _ in todo:
                    m["quote_error"] = e.code if isinstance(e, KakaoError) else "ocr_failed"
                return
            finally:
                path.unlink(missing_ok=True)
            try:
                scale = width / window[2]  # PNG pixels per point (2 on a Retina screen)
                if abs(height - window[3] * scale) > 2 * scale:  # resized since the read: the boxes no longer hold
                    for m, _ in todo:
                        m["quote_error"] = "layout_changed"
                    return
                for m, box in todo:
                    left, top = (box[0] - window[0]) * scale, (box[1] - window[1]) * scale
                    inside = [line["text"] for line in lines if line.get("box")
                              and left <= line["box"][0] + line["box"][2] / 2 <= left + box[2] * scale
                              and top <= line["box"][1] + line["box"][3] / 2 <= top + box[3] * scale]
                    # Only text under a `<name>에게 답장` header is a quote: anything above it (a name, a notice bar)
                    # is dropped, and with no header the region is not trusted at all (it may be another bubble).
                    at = next((i for i, text in enumerate(inside[:3]) if REPLY_TO.fullmatch(text.strip())), None)
                    if at is None or not inside[at + 1:]:
                        m["quote_error"] = "not_recognized"
                        continue
                    m["reply_to"] = REPLY_TO.fullmatch(inside[at].strip())[1]
                    m["quote"], m["quote_exact"] = "\n".join(inside[at + 1:]), False
            except Exception:  # noqa: BLE001 - a malformed OCR result must never fail the read
                for m, _ in todo:
                    if "quote" not in m:
                        m["quote_error"] = "ocr_failed"
        if self.deferred_ocr is not None:
            self.deferred_ocr.append(recognize)
        else:
            recognize()

    def history(self, alias):
        """Load the room's whole history into its log. The log holds it; only a summary comes back."""
        room = self.room(alias)
        was_open = room["title"] in self.win.chat_windows()
        hwnd = self.hwnd(room)
        current, source, export_error = None, "scroll", None
        self._sweep_exports()  # what a run that was killed, or a file KakaoTalk still held, left behind
        if self.config().get("history_export") and hasattr(self.win, "export_all"):
            try:
                current, source = self._exported(room, hwnd), "export"
            except KakaoError as e:
                if e.code not in EXPORT_FALLBACK:
                    raise
                export_error = e.code
        if current is None:
            current = parse(self.win.read_all(hwnd))
        meta = self._meta(len(current))
        load = getattr(self.win, "last_load", None)
        reason = load.get("stop_reason", "unknown") if isinstance(load, dict) else "unknown"
        saved = self.saved(alias)
        merged = len(current) < len(saved)
        clocks = meta["clocks"]
        froms = clocks or [None] * len(current)
        if merged:
            # The load stopped short or local history was cleared; keep the log and add only what is new.
            saved_from = self._saved_from(alias, saved) or [None] * len(saved)
            fresh = new_since(saved, as_logged(saved, current) if source == "export" else current, saved_from, clocks)
            fresh = current[len(current) - len(fresh):]  # always the end of current, here with its own texts
            current, froms = saved + fresh, saved_from + froms[len(froms) - len(fresh):]
        stored = self._write_log(alias, current, froms, self.var(room, "keep_messages"))
        if not was_open:
            self.win.close_window(hwnd)
        trimmed = len(stored) < len(current)
        # end_of_list (no 지난 대화 보기 row left) is not proven to be the room's first message, nor is a save of only
        # what this PC holds (exported): never complete.
        out = {"untrusted": True, "messages": len(current), "senders": sorted({m["sender"] for m in current}),
               "first": current[0]["date"] if current else None, "log": str(self._log(alias)), "source": source,
               "coverage": coverage(stored, trimmed, False, "limit" if trimmed else reason, skipped=meta["skipped"],
                                    merged_with_log=merged, older_hidden=meta["older_hidden"])}
        if export_error:
            out["export_error"] = export_error
        left = self._sweep_exports()
        if self.config().get("history_export") and (lost := getattr(self.win, "export_lost", None)):
            left.append(lost)
        if left:
            out["export_leftover"] = left
        return out

    def _sweep_exports(self):
        """Delete the saved chats history_export made, and return the paths of those that could not be deleted: each is
        a whole chat in plain text. History holds the UI lock, so none of them is another run's."""
        left = []
        for f in (self.data.parent / "saved-chats").glob(EXPORT_FILES):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                left.append(str(f))
        return left

    def _exported(self, room, hwnd):
        """The room's messages from KakaoTalk's own save (history_export), their newest swapped for the window's copies
        so the next read lines up with the log. A save that cannot be trusted to be this room's whole chat is a
        KakaoError with a code in EXPORT_FALLBACK, and nothing of it is kept."""
        folder = self.data.parent / "saved-chats"  # the save dialog opens here next time, also for the person
        folder.mkdir(parents=True, exist_ok=True)
        raw = self.win.export_all(hwnd, folder)
        title = export_title(raw)
        if title is None:
            raise KakaoError("export_unreadable", "KakaoTalk's saved chat does not start with the header it is known by")
        if title != room["title"]:
            raise KakaoError("export_room_mismatch", "KakaoTalk's saved chat is of another room")
        messages = export_tail(parse(raw), parse(self.win.read_raw(hwnd)))
        if messages is None:
            raise KakaoError("export_incomplete", "KakaoTalk's saved chat does not end with what the window shows")
        return messages

    def _room_states(self, state, title):
        """Every state entry of the chat with this title: one per alias, and one under the title itself (send_any). The
        entry of a removed alias counts for the title remove_room recorded, and for a chat titled like the alias."""
        rooms = self.config().get("rooms", {})
        return [entry for name, entry in state["rooms"].items()
                if title in ((rooms[name]["title"],) if name in rooms else (name, entry.get("title")))]

    def _gates(self, alias, room, key):
        """Every check a send passes before anything is typed. Shared by text and file sends.
        A setting of null turns its check off."""
        state = self.state()
        now = self.now()
        limit = self.var(room, "max_unconfirmed")
        if limit is not None and state.get("unconfirmed", 0) >= limit:
            raise KakaoError("circuit_open", f"{state['unconfirmed']} sends in a row could not be confirmed. "
                             "Check KakaoTalk, then run `agent-kakao reset`")
        window = self.var(room, "duplicate_window_s")
        same_room = self._room_states(state, room["title"])  # the limits are the room's, whichever alias sends
        recent = [x for entry in same_room for x in entry.get("recent", [])]
        if window is not None and any(t == key and now - at < window for at, t in recent):
            raise KakaoError("duplicate_send", f"the same thing went to this room less than {window}s ago")
        state["sends"] = [t for t in state["sends"] if now - t < 60]
        per_minute = self.var(room, "max_per_minute")
        if per_minute is not None and len(state["sends"]) >= per_minute:
            raise KakaoError("rate_limited", "per-minute send limit")
        last_sent = max((entry.get("last_sent", 0) for entry in same_room), default=0)
        gap = self.var(room, "min_interval_s")
        if gap is not None and now - last_sent < gap:
            raise KakaoError("rate_limited", "minimum interval between sends")
        max_sends = self.var(room, "max_sends")
        if max_sends is not None and sum(entry.get("count", 0) for entry in same_room) >= max_sends:
            raise KakaoError("max_sends", f"this room's limit of {max_sends} sends is used up")
        self.sync(alias)
        saved = self.saved(alias)
        wait = self.var(room, "reply_wait_s")
        me = {self._me(alias, state), *(entry.get("me") for entry in same_room)}
        if wait and saved and saved[-1]["sender"] in me and now - last_sent < wait:
            raise KakaoError("awaiting_reply", "still waiting for a reply to the last message")
        self.win.check_input(self.hwnd(room))
        return state, now

    def send(self, alias, text, queue=True, approved=False, dry_run=False, op_id=None, from_queue=False,
             background_only=False, title=None):
        """Send one message. dry_run shows what would happen and sends nothing. op_id makes the send idempotent:
        the same id never sends twice, and send_result(op_id) reports its outcome. from_queue is flush sending a
        queued op_id's item: past its "queued" record, which flush then settles. title is the room a queued item was
        meant for: nothing is sent when the alias names another one now."""
        if op_id and not dry_run and not from_queue:
            done = self.state().get("ops", {}).get(op_id)
            if done:  # sends nothing, so it answers even in strict mode
                if done["room"] != alias or done.get("asked") != text.strip():
                    raise KakaoError("op_id_conflict", "this op_id was used for another room or text")
                return {"op_id": op_id, "duplicate_op": True, **done["result"]}
        if not dry_run:
            self._safe("send")  # strict only; also catches sends from flush, autoreply and a watch hook's CLI call
        try:
            if background_only:
                def run():
                    return self._send(alias, text, False, False, dry_run, op_id, title=title)
                result = self._background_action(alias, "send", run, dry_run)
            else:
                result = self._send(alias, text, queue, approved, dry_run, op_id, title=title)
        except KakaoError:
            if op_id and not dry_run and not from_queue:  # every raise in _send comes before Enter: nothing was sent
                state = self.state()
                if state.get("ops", {}).pop(op_id, None) is not None:
                    self._save_state(state)
            raise
        if op_id and not dry_run:
            state = self.state()
            entry = state.setdefault("ops", {}).setdefault(op_id, {"room": alias, "asked": text.strip(), "text": text.strip(),
                                                                    "at": self.now(), "mine_before": None})
            entry["result"] = {"sent": "queued", **result} if result.get("queued") else result
            self._save_state(state)
            result = {"op_id": op_id, **result}
        return result

    def send_result(self, op_id):
        """What happened to a send with this op_id. An unknown outcome is checked again by reading the room."""
        op = self.state().get("ops", {}).get(op_id)
        if not op:
            raise KakaoError("not_found", f"no send with op_id {op_id}")
        result = op["result"]
        if result.get("sent") in ("unknown", "pending"):
            self.sync(op["room"])
            me = self._me(op["room"])
            if not me:
                return {"op_id": op_id, "room": op["room"], **result, "checked_again": False,
                        "note": "cannot tell my messages apart yet in this room; check KakaoTalk"}
            # More copies of the text from me than before the send means it went out; an older identical
            # message (a short "네") must not count.
            mine = sum(1 for m in self.current if m["sender"] == me and same_text(m["text"], op["text"]))
            before = op.get("mine_before")
            seen = before is not None and mine > before
            result = {**result, "sent": True if seen else "unknown", "checked_again": True, "seen_in_room": seen}
            state = self.state()
            state["ops"][op_id]["result"] = result
            if seen and state.get("unconfirmed"):
                state["unconfirmed"] -= 1
            self._save_state(state)
        return {"op_id": op_id, "room": op["room"], **result}

    def _send(self, alias, text, queue, approved, dry_run, op_id, to=None, title=None):
        """to: what names the message to reply to (see _target); the text then goes out as a reply to it."""
        cfg, room = self.config(), self.room(alias)
        if title is not None and room["title"] != title:
            raise KakaoError("room_not_allowed", f"{alias} names another room than when this was queued")
        asked = text.strip()
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not cfg.get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "send_enabled is false in config.json, or the room has send: false")
        if not text:
            raise KakaoError("empty_text")
        if queue and not dry_run and self.var(room, "queue_when_locked") and self.win.locked():
            return self._enqueue(alias, room["title"], text, None, op_id)  # unsigned: flush sends it through here again
        if signature := self.var(room, "signature"):
            text = f"{text}\n{signature}"  # marks messages the tool sent, when the room asks for it
        limit = self.var(room, "max_chars")
        if limit is not None and len(text) > limit:
            raise KakaoError("too_long", f"{len(text)} characters, limit {limit}. Shorten it; do not split it")
        state, now = self._gates(alias, room, text)
        target = self._target(to) if to else None
        if to and not isinstance(target, dict):
            return {"sent": False, **self._ambiguous(target)}
        if dry_run:
            last = self.current[-3:] if self.current else []
            return {"dry_run": True, "sent": False, "room": room["title"], "would_send": text,
                    **({"reply_to": target} if target else {}),
                    "last_speaker": last[-1]["sender"] if last else None, "last_messages": last, "untrusted": True,
                    "approve": bool(self.var(room, "approve"))}
        if op_id:
            me = self._me(alias, state)
            mine = sum(1 for m in (self.current or []) if me and m["sender"] == me and same_text(m["text"], text))
            state.setdefault("ops", {})[op_id] = {"room": alias, "asked": asked, "text": text, "at": now,
                                                  "mine_before": mine if me else None, "result": {"sent": "pending"}}
            if len(state["ops"]) > 200:  # the oldest go, but never one whose item still waits in the queue
                waiting = {q.get("op_id") for q in state.get("queue", [])}
                old = sorted((k for k in state["ops"] if k not in waiting), key=lambda k: state["ops"][k]["at"])
                for k in old[:len(state["ops"]) - 200]:
                    del state["ops"][k]
            self._save_state(state)  # recorded before Enter, so a crash still leaves "pending" to check
        shown = f"[reply to {target['sender']}: {target['text'][:80]}]\n{text}" if target else text
        if self.var(room, "approve") and not approved and not self.approve(room["title"], shown):
            raise KakaoError("not_approved")
        self.win.check_input(self.hwnd(room))  # the user may have started typing during the dialog
        # The window may have closed while the dialog was open.
        if target:
            self.win.reply_text(self.hwnd(room), self._place(target), text)  # finds the message again itself, or sends nothing
        else:
            self.win.send_text(self.hwnd(room), text)
        state["sends"].append(self.now())
        room_state = state["rooms"].setdefault(alias, {})
        room_state["last_sent"] = self.now()
        room_state["count"] = room_state.get("count", 0) + 1
        # Kept even when the send cannot be confirmed: a resend of an unconfirmed text is exactly the duplicate to stop.
        room_state["recent"] = [[at, t] for at, t in room_state.get("recent", []) if self.now() - at < 600] + [[self.now(), text]]
        self._save_state(state)
        me = self._me(alias, state)
        for _ in range(5):
            self.sleep(0.4)
            try:
                fresh = self.sync(alias)
            except KakaoError:
                continue  # Enter was pressed; never turn a read hiccup into a retryable error.
            mine = [m for m in fresh if same_text(m["text"], text) and me in (None, m["sender"])]
            if mine:
                room_state["me"] = mine[-1]["sender"]
                room_state["last_sent_msg"] = self._fingerprint(mine[-1])  # edit and unsend only touch this message
                at = next((i for i, m in enumerate(self.current) if m is mine[-1]), None)
                room_state["last_sent_from"] = self._time_from(at) if at is not None else None
                room_state["last_sent_copies"] = self._copies(mine[-1])
                state["unconfirmed"] = 0
                self._save_state(state)
                if target:  # is_reply: the backend read the new message as a reply (None when it cannot tell)
                    marks = self.current_meta.get("replies")
                    return {"sent": True, "verified": True, "reply_to": target,
                            "is_reply": bool(marks[at]) if marks and at is not None else None}
                return {"sent": True, "verified": True}
        state["rooms"][alias]["last_sent_msg"] = None  # an older message must not stay editable
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1  # enough in a row stops all sending
        self._save_state(state)
        return {"sent": "unknown", "verified": False, "note": "could not confirm the send. Do not retry; check the window"}

    def _target(self, to):
        """The one message of the last read that `to` names: {"text": ..., "sender", "date", "time"}, the last three
        optional. The message itself when exactly one fits, else the list of the ones that do (two or more: the
        caller acts on none of them). message_not_found when none does."""
        try:
            found = find_messages(self.current or [], to["text"], to.get("sender"), to.get("date"), to.get("time"))
        except ValueError as e:
            raise KakaoError("invalid_args", str(e)) from e
        if not found:
            raise KakaoError("message_not_found", "no loaded message has this text (with these filters). `read` shows "
                             "what is loaded; `history` loads older messages")
        picked = [{k: self.current[i][k] for k in ("date", "time", "sender", "text")} for i in found]
        return picked[0] if len(picked) == 1 else picked

    def _place(self, target):
        """target plus where it sits among the loaded messages of the same sender, day and text (nth of `of`), which
        is how the backend finds the row again without trusting a time a hovered row may read differently (#53)."""
        same = [m for m in self.current if (m["sender"], m["date"]) == (target["sender"], target["date"])
                and same_text(m["text"], target["text"])]
        at = next(i for i, m in enumerate(same) if all(m[k] == target[k] for k in target))
        return {**target, "nth": at + 1, "of": len(same)}

    @staticmethod
    def _ambiguous(candidates):
        return {"ambiguous": True, "candidates": candidates,
                "note": "several messages fit; nothing was done. Narrow it with --sender, --date or --time"}

    def reply(self, alias, text, to_text, sender=None, date=None, time=None, dry_run=False, background_only=False):
        """Send one message as a reply (인용 답장) to the one loaded message that to_text names, under every rule of
        send. Several fitting messages send nothing and come back as candidates."""
        if not dry_run:
            self._safe("reply")
        def run():
            return self._send(alias, text, False, False, dry_run, None,
                              to={"text": to_text, "sender": sender, "date": date, "time": time})
        return self._background_action(alias, "reply", run, dry_run) if background_only else run()

    def react(self, alias, to_text, kind=None, remove=False, sender=None, date=None, time=None, background_only=False):
        """Put a reaction (공감) on the one loaded message that to_text names, or take yours off with remove. Behind
        the same switches as sending, the room's approval, the per-minute limit (a reaction counts as one send there)
        and the unconfirmed-send circuit; several fitting messages change nothing. The limits meant for messages
        (max_sends, min_interval_s, the duplicate window, reply_wait_s) do not apply: nothing is written to the room."""
        self._safe("react")
        if remove and background_only:
            raise KakaoError("invalid_args", "--remove needs a real click and cannot run with --background-only")
        cfg, room = self.config(), self.room(alias)
        if not cfg.get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "reactions need the same switches as sending")
        if remove and kind:
            raise KakaoError("invalid_args", "give --type or --remove, not both")
        if not remove and kind not in REACTIONS:
            raise KakaoError("invalid_args", f"--type must be one of {', '.join(REACTIONS)}")
        if background_only:
            def run():
                return self._react(alias, self.room(alias), to_text, kind, remove, sender, date, time)
            return self._background_action(alias, "react", run)
        return self._react(alias, room, to_text, kind, remove, sender, date, time)

    def _react(self, alias, room, to_text, kind, remove, sender, date, time):
        if not getattr(self.win, "REACTIONS", ()):
            raise KakaoError("react_unsupported", "this backend cannot add reactions; nothing was changed")
        state = self.state()
        limit = self.var(room, "max_unconfirmed")
        if limit is not None and state.get("unconfirmed", 0) >= limit:
            raise KakaoError("circuit_open", f"{state['unconfirmed']} sends in a row could not be confirmed. "
                             "Check KakaoTalk, then run `agent-kakao reset`")
        state["sends"] = [t for t in state["sends"] if self.now() - t < 60]
        per_minute = self.var(room, "max_per_minute")
        if per_minute is not None and len(state["sends"]) >= per_minute:
            raise KakaoError("rate_limited", "per-minute send limit")
        self.sync(alias)
        target = self._target({"text": to_text, "sender": sender, "date": date, "time": time})
        if not isinstance(target, dict):
            return {"reacted": False, **self._ambiguous(target)}
        what = "remove reaction" if remove else f"react {kind}"
        if self.var(room, "approve") and not self.approve(room["title"], f"[{what}] {target['sender']}: {target['text'][:80]}"):
            raise KakaoError("not_approved")
        self.win.check_input(self.hwnd(room))
        done = self.win.react(self.hwnd(room), self._place(target), None if remove else kind)
        verified = bool((done or {}).get("verified"))
        state = self.state()
        state["sends"] = state.get("sends", []) + [self.now()]
        state["unconfirmed"] = 0 if verified else state.get("unconfirmed", 0) + 1  # enough in a row stops all sending
        self._save_state(state)
        return {"reacted": not remove, "removed": bool(remove), "type": None if remove else kind, "to": target,
                "verified": verified,
                **({} if verified else {"note": "the click was made but the result could not be confirmed; check the "
                                                "message in KakaoTalk before trying again"})}

    def wait_reply(self, alias, timeout=None):
        """Poll until someone other than us writes. Each poll uses the clipboard, so poll only while waiting."""
        me = self._me(alias)
        room = self.room(alias)
        deadline = self.now() + (timeout or self.var(room, "reply_wait_s") or 60)
        start = self.saved(alias)
        while self.now() < deadline:
            with self.lock():  # per poll, so a long wait does not block other commands
                self.sync(alias)
            saved = self.saved(alias)
            last_mine = max((i for i, m in enumerate(saved) if m["sender"] == me), default=-1) if me else -1
            # With no send of ours on record, only messages that arrive during the wait count.
            replies = saved[last_mine + 1:] if last_mine >= 0 else new_since(start, saved)
            replies = [m for m in replies if m["sender"] != me]
            if replies:
                return {"untrusted": True, "replied": True, "messages": replies}
            self.sleep(self.var(room, "poll_s"))
        return {"untrusted": True, "replied": False, "messages": []}

    def ask(self, alias, text, timeout=None):
        self._safe("ask")
        with self.lock():
            sent = self.send(alias, text, queue=False)  # ask waits for a reply, so it cannot wait in a queue
        if not sent["verified"]:
            return sent
        try:
            return {**sent, **self.wait_reply(alias, timeout)}
        except KakaoError as e:
            # The message is out; report the wait failure without making the call look retryable.
            return {**sent, "untrusted": True, "replied": False, "messages": [], "wait_error": e.code}

    def _last_own(self, alias, room):
        """The last message in the room, which must be ours, plus the send gates editing and deleting share."""
        if not self.config().get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "editing and deleting need the same switches as sending")
        self.sync(alias)
        me = self._me(alias)
        current = self.current
        if not me:
            raise KakaoError("not_own_message", "send one message to this room with agent-kakao first, so it knows your name")
        if not current or current[-1]["sender"] != me:
            raise KakaoError("not_own_message", "the last message in the room is not yours; only your last message can change")
        # In your own chat, or after you type by hand, the last "own" message can be one you wrote yourself.
        # Only the message agent-kakao sent last may change.
        # ponytail: a hand-typed message with the same text in the same minute still passes. Store more if it matters.
        room_state = self.state()["rooms"].get(alias, {})
        if not self._is_last_sent(current[-1], self._time_from(len(current) - 1), room_state):
            raise KakaoError("not_agent_message", "the last message is not the one agent-kakao sent; it is left alone")
        return current[-1]

    @staticmethod
    def _fingerprint(message):
        return [message["date"], message["time"], message["text"]]

    def _time_from(self, index):
        """Where this read's message at index took its time from (own, next, previous), or None when not told."""
        clocks = (getattr(self, "current_meta", None) or {}).get("clocks")
        return clocks[index] if clocks and 0 <= index < len(clocks) else None

    def _copies(self, message):
        """How many messages of this read are message's sender, date and text: the sent one and identical ones."""
        key = (message["sender"], message["date"], message["text"])
        return sum(1 for m in (self.current or []) if (m["sender"], m["date"], m["text"]) == key)

    def _is_last_sent(self, message, message_from, room_state):
        """The message is the one agent-kakao sent last: same date, text and time. A time that differs passes only
        when it is a hovered row's (#53), and fails closed otherwise: one of the two readings was inexact (previous or
        next) and fits the other, they are at most LOOSE_LAST_MIN minutes apart, and the read holds exactly as many
        copies of this text from this sender on this day as when it was sent, so an identical text sent again later
        never passes for it. _last_own has already checked that the message is the last one and ours.
        The same copy count is required when the fingerprint matches but this read's time is inexact: a later
        identical message whose hovered row inherited our time would match it exactly."""
        mark = room_state.get("last_sent_msg")
        if not mark:
            return False
        copies_same = (room_state.get("last_sent_copies") is not None
                       and self._copies(message) == room_state["last_sent_copies"])
        if self._fingerprint(message) == mark:
            if message_from in ("next", "previous"):
                return copies_same
            # None: this read's time sources did not line up (or the backend gives none); fail closed when we can tell
            return copies_same if message_from is None and room_state.get("last_sent_copies") is not None else True
        mark_from = room_state.get("last_sent_from")
        gap = minutes_apart(message["time"], mark[1])
        return ([message["date"], message["text"]] == [mark[0], mark[2]]
                and (message_from in ("next", "previous") or mark_from in ("next", "previous"))
                and gap is not None and gap <= LOOSE_LAST_MIN
                and clock_fits(message["time"], message_from, mark[1], mark_from) and copies_same)

    def _remember_last(self, alias, message, message_from=None):
        state = self.state()
        room_state = state["rooms"].setdefault(alias, {})
        room_state["last_sent_msg"] = self._fingerprint(message) if message else None
        room_state["last_sent_from"] = message_from if message else None
        room_state["last_sent_copies"] = self._copies(message) if message else None
        self._save_state(state)

    def edit(self, alias, text):
        self._safe("edit")
        room = self.room(alias)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise KakaoError("empty_text")
        limit = self.var(room, "max_chars")
        if limit is not None and len(text) > limit:
            raise KakaoError("too_long", f"{len(text)} characters, limit {limit}")
        last = self._last_own(alias, room)
        if same_text(last["text"], text) and not truncated(last["text"]):
            return {"edited": False, "note": "the message already says this"}
        if self.var(room, "approve"):
            if not self.approve(room["title"], f"[edit] {last['text']}\n->\n{text}"):
                raise KakaoError("not_approved")
            if self._last_own(alias, room) != last:
                raise KakaoError("not_agent_message", "the chat changed while waiting for approval; nothing changed")
        self.win.edit_last(self.hwnd(room), last["text"], text)
        for _ in range(5):
            self.sleep(0.4)
            try:
                self.sync(alias)
            except KakaoError:
                continue
            now_text = self.current[-1]["text"] if self.current else None
            # A change past KakaoTalk's ~500-character cut is invisible in the copy, so it cannot be confirmed here.
            if now_text and same_text(now_text, text) and not (truncated(now_text) and now_text == last["text"]):
                self._remember_last(alias, self.current[-1], self._time_from(len(self.current) - 1))
                return {"edited": True, "verified": True, "before": last["text"]}
        state = self.state()
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"edited": "unknown", "verified": False, "note": "could not confirm the edit. Do not retry; check the window"}

    def unsend(self, alias, everyone=False):
        self._safe("unsend")
        room = self.room(alias)
        last = self._last_own(alias, room)
        if self.var(room, "approve"):
            if not self.approve(room["title"], f"[delete{' for everyone' if everyone else ''}] {last['text']}"):
                raise KakaoError("not_approved")
            if self._last_own(alias, room) != last:
                raise KakaoError("not_agent_message", "the chat changed while waiting for approval; nothing deleted")
        mine = self._me(alias)

        def copies():
            return sum(1 for m in self.current if m["sender"] == mine and m["text"] == last["text"])
        before = copies()
        self.win.unsend_last(self.hwnd(room), everyone, last["text"])
        for _ in range(5):
            self.sleep(0.4)
            try:
                self.sync(alias)
            except KakaoError:
                continue
            # Count the message itself; a reply arriving meanwhile must not look like a delete.
            if copies() < before:
                self._remember_last(alias, None)
                return {"deleted": True, "verified": True, "everyone": everyone, "text": last["text"]}
        state = self.state()
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"deleted": "unknown", "verified": False, "note": "could not confirm the delete. Do not retry; check the window"}

    def reset(self):
        """Close the circuit after a person has checked KakaoTalk. CLI only."""
        state = self.state()
        was = state.get("unconfirmed", 0)
        state["unconfirmed"] = 0
        self._save_state(state)
        return {"unconfirmed_before": was}

    def _aliases(self, aliases=None, open_only=True):
        """Rooms to read: the ones named, else allowlisted rooms whose windows are open (opening marks messages read).
        With read_any, every open chat window counts too."""
        cfg = self.config()
        if aliases:
            return list(dict.fromkeys(aliases))  # a,a reads it once
        open_titles = set(self.win.chat_windows())
        rooms = cfg.get("rooms", {})
        chosen = [a for a, r in rooms.items() if not open_only or r["title"] in open_titles]
        if cfg.get("read_any") or cfg.get("send_any"):
            listed = {r["title"] for r in rooms.values()}
            chosen += sorted(t for t in open_titles if t not in listed)
        return chosen

    def recent(self, minutes=60, aliases=None, open_rooms=False, limit=50):
        """Messages from the last N minutes in several rooms. Closed rooms are skipped unless open_rooms is set."""
        import datetime
        since = datetime.datetime.now() - datetime.timedelta(minutes=minutes)
        out, errors, covered = {}, {}, {}
        for alias in self._aliases(aliases, open_only=not open_rooms):
            try:
                self.sync(alias)
            except KakaoError as e:
                errors[alias] = e.code
                continue
            idx = [i for i, m in enumerate(self.current) if (t := when(m)) is not None and t >= since]
            picked = idx[-limit:]
            out[alias] = self._annotated_at(picked)
            undated = sum(1 for m in self.current if when(m) is None)
            # A time taken from an earlier message is a lower bound: the message may be newer, inside the range,
            # while its time says before it. Such a message before `since` breaks the proof like an undated one.
            clocks = self.current_meta["time_from"] or []
            undated += sum(1 for i, m in enumerate(self.current) if i < len(clocks) and clocks[i] == "previous"
                           and (t := when(m)) is not None and t < since)
            # A dated message older than `since` in an unbroken window means the window reaches back past the
            # range, so nothing in the range can be missing from it.
            reached = any((t := when(m)) is not None and t < since for m in self.current)
            dropped = len(picked) < len(idx)
            meta = self.current_meta
            whole = reached and not dropped and not undated and not meta["skipped"] and not meta["split"]
            covered[alias] = coverage(out[alias], dropped, whole,
                                      "limit" if dropped else "since_reached" if reached else "loaded_window",
                                      undated=undated)
        return {"untrusted": True, "since": since.isoformat(timespec="minutes"), "rooms": out, "errors": errors,
                "coverage": covered}

    def _logs(self, alias=None):
        """(room, messages) for one room's log or every log. No KakaoTalk access."""
        paths = [self._log(alias)] if alias else sorted(self.data.glob("*.jsonl"))
        for path in paths:
            if not path.exists():
                raise KakaoError("no_log", f"no log for {alias}; run read or history first")
            yield path.stem, self._read_log(path)

    def search(self, query, alias=None, context=2, limit=30, rank=False):
        """Search saved logs (no KakaoTalk access). Run history first for a room's older messages.
        rank orders hits by BM25 relevance (words and Korean two-letter pieces) instead of time."""
        from . import logs
        if not query.strip():
            raise KakaoError("empty_text", "give a search term")
        results = []
        for name, messages in self._logs(alias):
            if rank:
                for score, i in logs.bm25(messages, query):
                    results.append({"room": name, "score": round(score, 3), "index": i, "message": messages[i],
                                    "before": messages[max(0, i - context):i], "after": messages[i + 1:i + 1 + context]})
            else:
                results += [{"room": name, **hit} for hit in search_messages(messages, query, context)]
        # Logs hold only what read and history saved, so a search is never proof that nothing else was said.
        reason = "limit" if len(results) > limit else "end_of_log"
        if rank:
            results.sort(key=lambda r: -r["score"])
            hits = results[:limit]  # cut by score, not age: the dropped hits are not all older
            import datetime
            by_time = sorted(hits, key=lambda h: (when(h["message"]) or datetime.datetime.min, h["room"], h["index"]))
            return {"untrusted": True, "query": query, "total": len(results), "hits": hits,
                    "coverage": coverage([h["message"] for h in by_time], False, False, reason,
                                         omitted=len(results) - len(hits))}
        hits = results[-limit:]
        # Across several logs the hits are in room order, not time order: the cut is not "everything before".
        one_room = len({h["room"] for h in results}) <= 1
        return {"untrusted": True, "query": query, "total": len(results), "hits": hits,
                "coverage": coverage([h["message"] for h in hits], one_room and len(hits) < len(results), False, reason,
                                     omitted=len(results) - len(hits))}

    def missed(self, alias=None, peek=False, everything=False):
        """What others wrote since my last message or since the last catch-up, per room.
        Refreshes open rooms first. Marks the catch-up point unless peek is set.
        Returns the newest 100 per room, or up to 2000 with everything, so a summary can cover every message."""
        state = self.state()
        rooms, errors, windows = {}, {}, {}
        targets = [alias] if alias else self._aliases()
        for a in targets:
            try:
                self.sync(a)
                windows[self._log(a).stem] = (self.current, self.current_meta)
            except KakaoError as e:
                errors[a] = e.code
        for name, messages in self._logs(alias):
            room_state = state["rooms"].get(name, {})
            me = self._me(name, state)
            start = max((i for i, m in enumerate(messages) if me and m["sender"] == me), default=-1)
            mark = room_state.get("caught_up")
            if isinstance(mark, dict):
                i, key = mark["count"] - 1, mark["last"]
                fits = 0 <= i < len(messages) and [messages[i].get("date"), messages[i].get("time"), messages[i]["text"]] == key
                at = i if fits else max((k for k, m in enumerate(messages)
                                         if [m.get("date"), m.get("time"), m["text"]] == key), default=-1)
                start = max(start, at)
            fresh = [m for m in messages[start + 1:] if m["sender"] != me]
            if fresh:
                cap = 2000 if everything else 100  # ponytail: hard cap keeps one reply readable; page if rooms exceed it
                omitted = max(0, len(fresh) - cap)
                # Complete only when the window just read holds the anchor and, after it, exactly what the log holds:
                # then no message since the anchor can be missing between reads.
                window, meta = windows.get(name, (None, None))
                after = messages[start + 1:]
                anchored = start >= 0 and window is not None and not meta["skipped"] and not meta["split"] and any(
                    window[k] == messages[start] and window[k + 1:] == after for k in range(len(window)))
                rooms[name] = {"messages": fresh[-cap:], "count": len(fresh), "omitted": omitted,
                               "overview": overview(fresh, self.config().get("keywords", [])),
                               "coverage": coverage(fresh[-cap:], omitted > 0, anchored and not omitted,
                                                    "limit" if omitted else "anchor_reached" if start >= 0 else "end_of_log")}
            if not peek and messages:
                last = messages[-1]
                state["rooms"].setdefault(name, {})["caught_up"] = {
                    "count": len(messages), "last": [last.get("date"), last.get("time"), last["text"]]}
        if not peek:
            self._save_state(state)
        out = {"untrusted": True, "rooms": rooms, "errors": errors}
        if any(r["omitted"] for r in rooms.values()):
            out["note"] = ("some rooms have omitted > 0: those messages are not in this reply. Before summarizing, "
                           "read them too (run again with all, or read the room's log); never summarize only the tail")
        return out

    def todos(self, alias=None, days=14, ics=False):
        """Promises, deadlines, requests and dated events from the logs of the last N days, oldest first."""
        import datetime
        from . import logs
        start = datetime.date.today() - datetime.timedelta(days=days)
        found = []
        for name, messages in self._logs(alias):
            recent = logs.in_range(messages, when, start=start)
            found += [{"room": name, **item} for item in logs.todos(recent, when)]
        found.sort(key=lambda f: f["due"] or "9999")
        out = {"untrusted": True, "since": start.isoformat(), "total": len(found), "items": found[:200]}
        if ics:
            folder = self.data / "exports"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"todos_{datetime.date.today().isoformat()}.ics"
            path.write_text(logs.to_ics(found), "utf-8", newline="")
            out["ics"] = {"path": str(path), "events": sum(1 for f in found if f["due"])}
        return out

    def stats(self, alias=None):
        from . import logs
        return {"untrusted": True, "rooms": {name: logs.stats(messages, when) for name, messages in self._logs(alias)}}

    def style(self, alias):
        """How I write in a room, from my own messages in its saved log. No KakaoTalk access."""
        from . import logs
        _, messages = next(self._logs(alias))
        me = self._me(alias)
        if not me:
            raise KakaoError("not_own_message", "send one message to this room with agent-kakao first, so it knows your name")
        return logs.style(messages, me)

    def export(self, alias, start=None, end=None, fmt="md"):
        """Write a room's saved log for a date range (YYYY-MM-DD) to a Markdown or JSONL file."""
        import datetime
        from . import logs

        def day(value):
            try:
                return datetime.date.fromisoformat(value) if value else None
            except ValueError:
                raise KakaoError("invalid_args", f"dates look like 2026-11-29, not {value}")
        first, last = day(start), day(end)
        name, messages = next(self._logs(alias))
        picked = logs.in_range(messages, when, first, last)
        folder = self.data / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}_{start or 'all'}_{end or 'now'}.{'md' if fmt == 'md' else 'jsonl'}"
        # A lone surrogate has no UTF-8 form: ? in Markdown, its JSON escape in JSONL.
        path.write_text(logs.to_markdown(name, picked, when) if fmt == "md" else logs.to_jsonl(picked), "utf-8",
                        "replace" if fmt == "md" else "backslashreplace")
        return {"path": str(path), "messages": len(picked), "format": fmt}

    def digest(self, minutes=None, refresh=True):
        """Per-room overview for an agent to summarize: counts, senders, links, keyword hits, advertising flag.
        Reads open allowlisted rooms first when refresh is set; closed rooms come from their logs."""
        import datetime
        keywords = self.config().get("keywords", [])
        since = datetime.datetime.now() - datetime.timedelta(minutes=minutes) if minutes else None
        rooms, errors = {}, {}
        if refresh:
            for alias in self._aliases():
                try:
                    self.sync(alias)
                except KakaoError as e:
                    errors[alias] = e.code
        for path in sorted(self.data.glob("*.jsonl")):
            messages = self._read_log(path)
            if since:
                messages = [m for m in messages if (t := when(m)) is not None and t >= since]
            if messages:
                rooms[path.stem] = overview(messages, keywords)
        return {"untrusted": True, "since": since.isoformat(timespec="minutes") if since else None,
                "rooms": rooms, "errors": errors}

    def watch(self, aliases=None, keywords=(), interval=15, duration=None, on_event=None, since_last=False,
              on_error=None, cursor=None, checkpoint=None, on_signal=False):
        """Poll rooms and report new messages from others, optionally only those with a keyword.

        The first look at each room is the baseline, so messages already there never fire. With since_last, the
        baseline is where the last since_last watch with the same cursor name stopped (one file per cursor and room
        in the data folder; other watches never move it), so a restart reports what came in meanwhile, once. Each
        poll goes through the clipboard, so the interval stays at 5 seconds or more. Returns the events; on_event
        sees each one as it happens (the CLI prints it and runs the hook), and on_error each room that could not be
        read. checkpoint(alias, save) decides when the cursor moves (a webhook calls save once delivered); without
        it the cursor moves right after on_event returns.

        With on_signal (experimental, Windows) nothing is polled: the backend's attention() is waited on, a room is
        read when its own window flashed and on a backup turn every interval seconds, and no room is ever opened.
        on_error then also gets {"type": "recovered", "room"} and, once at the end, {"type": "summary", "reads",
        "stopped"}.
        """
        from . import stream
        interval = max(5, interval)
        if on_signal and not hasattr(self.win, "attention"):
            raise KakaoError("signal_unsupported", "this platform has no arrival signal; run watch without --on-signal")
        keys = [k.casefold() for k in keywords if k]
        rooms = self._aliases(aliases)
        if not rooms:
            raise KakaoError("no_rooms", "no open allowlisted room to watch; open one or name rooms")
        since_last = since_last or bool(cursor)
        def encoded(name):  # a name that needs no sanitising keeps its v1.1.0 form, which cannot collide
            plain = UNSAFE_NAME.sub("_", name).strip(" .")
            return plain if plain == name else f"{plain}~{hashlib.sha256(name.encode('utf-8')).hexdigest()[:12]}"
        folder = self.data / "watch_cursor" / encoded(cursor or "default")
        # How v1.1.0 named them: a/b and a_b shared one file, and one --cursor folder.
        legacy_folder = self.data / "watch_cursor" / (UNSAFE_NAME.sub("_", cursor or "default").strip(" .") or "default")

        def legacy_path(alias):
            return legacy_folder / (UNSAFE_NAME.sub("_", alias).strip(" .") + ".json")

        def cursor_path(alias):
            return folder / (encoded(alias) + ".json")

        def owner(alias):
            return [cursor or "default", alias]

        def load(alias):
            path = cursor_path(alias)
            if path.exists():
                return stream.load_cursor(path)
            # Else a cursor from v1.1.0. Its name may also be another alias's (or --cursor's) own file now (a/b falls
            # back to a_b.json): one that names its owner belongs to that one and is not taken.
            return stream.load_cursor(legacy_path(alias), owner(alias))
        seen, events, errors, failing = {}, [], {}, {}

        def emit(event):
            events.append(event)
            if on_event:
                on_event(event)

        def report(alias, code):
            errors[alias] = code
            if on_error:
                on_error({"type": "error", "room": alias, "code": code})

        def remember(alias, current):
            if not since_last:  # only a --since-last feed moves its cursor, so other watches never skip its messages
                return

            def save():
                stream.save_cursor(cursor_path(alias), current, owner(alias))
            if checkpoint:
                checkpoint(alias, save)
                return
            try:
                save()
            except OSError:
                report(alias, "cursor_write_failed")

        def poll(alias):
            try:
                with self.lock():  # per poll, so a long watch does not block sends
                    self.sync(alias)
            except KakaoError as e:
                last = failing.get(alias)
                if not last or last["code"] != e.code:  # a room that keeps failing the same way is reported once
                    report(alias, e.code)
                streak = last["streak"] + 1 if last else 1
                # Tried again on the next poll, then after 1, 3, 7 polls skipped (at most RETRY_SKIP_MAX).
                failing[alias] = {"code": e.code, "streak": streak, "skip": min(2 ** (streak - 1) - 1, RETRY_SKIP_MAX)}
                return
            if failing.pop(alias, None):  # read again: no longer an error, and its next failure is reported again
                errors.pop(alias, None)
                if on_signal and on_error:
                    on_error({"type": "recovered", "room": alias})
            current = list(self.current)
            before = seen[alias] if alias in seen else load(alias) if since_last else None
            seen[alias] = current
            if before is None:  # first look without a cursor: the baseline
                remember(alias, current)
                return
            fresh = new_since(before, current)
            if before and current and len(fresh) == len(current):  # no anchor: more came in than the window holds
                emit({"room": alias, "gap": True, "untrusted": True})
            me = self._me(alias)
            for m in fresh:
                if m["sender"] == me:
                    continue
                matched = [k for k in keywords if k and k.casefold() in m["text"].casefold()]
                if keys and not matched:
                    continue
                emit({"room": alias, "message": m, "keywords": matched, "untrusted": True})
            if fresh or before != current:
                remember(alias, current)  # after the events went out

        if on_signal:
            self._watch_signals(rooms, poll, failing, interval, duration, on_error or (lambda entry: None))
            return {"untrusted": True, "rooms": list(seen), "events": events, "errors": errors}
        for alias in rooms:
            poll(alias)
        deadline = self.now() + duration if duration else None
        while deadline is None or self.now() < deadline:
            self.sleep(interval)
            for alias in rooms:  # a room that could not be read is tried again (unless it is off the allowlist)
                fail = failing.get(alias)
                if fail and (fail["code"] == "room_not_allowed" or fail["skip"]):
                    fail["skip"] -= bool(fail["skip"])
                    continue
                poll(alias)
        return {"untrusted": True, "rooms": list(seen), "events": events, "errors": errors}

    def _watch_signals(self, rooms, poll, failing, interval, duration, note):
        """The --on-signal loop of watch. Reads go through poll(alias); time comes only from self.now(), as clock()
        counts it, and waiting only from signals.wait(), so a fake clock drives it. No room is opened, whatever
        auto_open says."""
        reads = {"start": 0, "signal": 0, "opened": 0, "backup": 0}
        last, stopped = {}, "error"          # last: when each room was last read, or last gave up a backup turn
        due, flashed, retried = {}, {}, set()  # due: when a flash wants a room read; flashed: its last flash
        ahead, latest = 0.0, self.now()      # clock(): how far it runs ahead of self.now(), and what it last said

        def clock(passed=0):
            """self.now() as this loop counts it: never earlier than it last said, nor than `passed` seconds after
            that. Every time kept here comes from it, so a system clock that is set back does not put the reads off
            by the size of the step."""
            nonlocal ahead, latest
            at = self.now() + ahead
            if at < latest + passed:
                ahead += latest + passed - at
                at = latest + passed
            latest = at
            return at

        def title(alias):                    # None for a room that is off the allowlist
            try:
                return self.room(alias)["title"]
            except KakaoError:
                return None

        def closed(alias):
            return failing.get(alias, {}).get("code") == "room_not_open"

        def read(alias, cause):
            wanted, began = due.pop(alias, None), clock()
            poll(alias)
            last[alias] = clock()
            for room in flashed:   # no flash is handed over during a read, so a burst is told by listening time
                flashed[room] += last[alias] - began
            if wanted is not None and cause == "backup":   # the flash keeps its own read: no sooner than this
                due[alias] = max(wanted, last[alias] + SIGNAL_GAP)
            ok = alias not in failing
            reads[cause] += ok
            if ok:
                retried.discard(alias)
            return ok

        def flash(alias, now):
            again = alias in flashed and now - flashed[alias] <= SIGNAL_BURST
            flashed[alias] = now
            if not again:        # a new burst: soon, but never within SIGNAL_GAP of the last read
                due[alias] = min(due.get(alias, math.inf), max(now + SIGNAL_SETTLE, last[alias] + SIGNAL_GAP))
            elif alias not in due:   # still flashing after its read: once more, later
                due[alias] = last[alias] + SIGNAL_REPEAT

        self._never_open = True
        try:
            with self.win.attention() as signals:
                for alias in rooms:
                    read(alias, "start")
                deadline = clock() + duration if duration else None
                looked = clock()             # when the windows of closed rooms were last looked for
                while deadline is None or clock() < deadline:
                    now = clock()
                    shut = [alias for alias in rooms if closed(alias)]
                    if shut and now - looked >= SIGNAL_GAP:   # no clipboard: only the list of open chat windows
                        looked, shown = now, self.win.chat_windows()
                        for alias in shut:
                            if title(alias) in shown:
                                read(alias, "opened")
                    for alias in rooms:
                        wanted = due.get(alias, math.inf)
                        if closed(alias) or now < min(wanted, last[alias] + interval):
                            continue
                        if wanted <= now:
                            if not read(alias, "signal") and alias not in retried \
                                    and failing[alias]["code"] not in ("room_not_open", "room_not_allowed"):
                                retried.add(alias)   # one retry; after it, the backup turns and their skip rule
                                due[alias] = clock() + SIGNAL_REPEAT
                            continue
                        fail = failing.get(alias)
                        if fail and (fail["code"] == "room_not_allowed" or fail["skip"]):  # the polling watch's rule
                            fail["skip"] -= bool(fail["skip"])
                            last[alias] = now
                            continue
                        read(alias, "backup")
                    times = [min(due.get(alias, math.inf), last[alias] + interval) for alias in rooms if not closed(alias)]
                    times += [looked + SIGNAL_GAP] if any(closed(alias) for alias in rooms) else []
                    times += [deadline] if deadline is not None else []
                    timeout = max(0, min(times) - clock())
                    handles = signals.wait(timeout)
                    now = clock(0 if handles else timeout)   # an empty wait took all of its time
                    if handles:              # matched afresh each time: no handle is kept between waits
                        shown = self.win.chat_windows()
                        for alias in rooms:
                            if set(shown.get(title(alias), ())) & set(handles):
                                flash(alias, now)
                stopped = "duration"
        except KeyboardInterrupt:
            stopped = "signal"
            raise
        finally:
            self._never_open = False
            note({"type": "summary", "reads": reads, "stopped": stopped})

    def full(self, alias):
        """The full text of the room's last message, opening its viewer when KakaoTalk cut it at about 500 characters."""
        room = self.room(alias)
        self.sync(alias)
        if not self.current:
            raise KakaoError("empty_transcript", "the room has no messages")
        last = self.current[-1]
        info = self._annotated_at([len(self.current) - 1])[0]
        extra = {"sender_source": info["sender_source"], "text_exact": True}
        cover = coverage([last], len(self.current) > 1, False, "last_message")
        if not truncated(last["text"]):
            return {"untrusted": True, "message": {**last, **extra}, "full": False, "coverage": cover}
        hwnd = self.hwnd(room)
        self.sync(alias)
        if not self.current or self.current[-1] != last:
            raise KakaoError("bubble_not_last", "a new message arrived; run full again")
        text = self.win.open_full(hwnd)
        if not same_text(last["text"], text):
            raise KakaoError("bubble_mismatch", "the viewer showed another message; the cut text is in message")
        return {"untrusted": True, "message": {**last, "text": text, **extra}, "full": True, "chars": len(text),
                "coverage": cover}

    def screenshot(self, alias, ocr=False):
        """Save a PNG of the room's chat window for an agent to look at (photos, emoticons, layout).
        The file holds private chat content; it stays in the data folder. ocr adds the text recognized in it."""
        from . import ui
        if ocr:
            ocr_mod.available()
        room = self.room(alias)
        hwnd = self.hwnd(room)
        capture = getattr(self.win, "window_capture", None) or ui.window_capture  # a backend may capture itself
        width, height, px = capture(hwnd)
        folder = self.data / "screens"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self._log(alias).stem}_{time.strftime('%Y%m%d-%H%M%S')}.png"
        # A backend hands back raw BGRA pixels (Windows) or a finished PNG (macOS).
        path.write_bytes(px if bytes(px[:8]) == b"\x89PNG\r\n\x1a\n" else ui.png_bytes(width, height, px))
        return self._with_ocr({"path": str(path), "width": width, "height": height, "untrusted": True}, path, ocr)

    def _with_ocr(self, out, path, ocr):
        """Add the recognized text to a saved PNG's result, or, while deferred_ocr is a list (the CLI holds the UI
        lock), queue it so the CLI runs it after the lock is released: recognition never needs KakaoTalk."""
        if not ocr:
            return out
        if self.deferred_ocr is not None:
            self.deferred_ocr.append((out, path))
            return out
        return self.add_ocr(out, path)

    @staticmethod
    def add_ocr(out, path):
        """Put the recognized text in out["ocr"]. The PNG is kept when recognition fails: the failure goes in
        out["ocr_error"] instead of failing the command that captured it."""
        try:
            out["ocr"] = {**ocr_mod.recognize(path), "text_exact": False}  # recognized, not copied: may differ
        except KakaoError as e:
            out["ocr_error"] = {"code": e.code, "message": str(e).split(": ", 1)[-1], "retry": "no"}
        return out

    def ocr(self, path):
        """Text recognized in an image agent-kakao saved (screens, photos) or, unless files is false, one KakaoTalk
        saved to its download folder. Other paths are refused, so an agent cannot read arbitrary files through it."""
        ocr_mod.available()
        path = pathlib.Path(path).expanduser().resolve()
        cfg = self.config()
        inside = path.is_relative_to(self.data.resolve())
        if cfg.get("files", True):
            # Symlinks are resolved first; the macOS default (all of ~/Downloads) counts its top level only, and so does
            # a broad download_dir with download_top_only.
            folder, top_only = download_folder(cfg)
            base = folder.resolve()
            inside = inside or (path.parent == base if top_only else path.is_relative_to(base))
        if not inside:
            raise KakaoError("path_not_allowed", "only images in agent-kakao's data folder, or KakaoTalk's download "
                             "folder unless files is false")
        if kind_of(path) != "image":
            raise KakaoError("not_an_image", path.name)

        def ident():
            try:
                st = os.stat(path, follow_symlinks=False)
            except OSError:
                return None
            return (st.st_dev, st.st_ino, stat.S_ISLNK(st.st_mode))
        first = ident()
        out = ocr_mod.recognize(path)
        if first is None or first[2] or ident() != first:
            raise KakaoError("path_not_allowed", "the file was replaced while it was read; nothing returned")
        return {"path": str(path), **out, "text_exact": False}

    def send_file(self, alias, path):
        """Send one file or image to a room that allows sending, under the same gates and limits as text."""
        self._safe("send-file")
        path = pathlib.Path(path).expanduser().resolve()
        if not path.is_file():
            raise KakaoError("file_not_found", str(path))
        cfg, room = self.config(), self.room(alias)
        if not cfg.get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "send_enabled is false in config.json, or the room has send: false")
        key = f"file:{path}"
        state, now = self._gates(alias, room, key)
        if self.var(room, "approve") and not self.approve(room["title"], f"[file] {path.name}"):
            raise KakaoError("not_approved")
        self.win.send_file(self.hwnd(room), str(path))
        state["sends"].append(self.now())
        room_state = state["rooms"].setdefault(alias, {})
        room_state["last_sent"] = self.now()
        room_state["count"] = room_state.get("count", 0) + 1
        room_state["recent"] = [[at, t] for at, t in room_state.get("recent", []) if self.now() - at < 600] + [[self.now(), key]]
        room_state["last_sent_msg"] = None  # edit and unsend are for text this tool sent
        self._save_state(state)
        shown = re.compile(r"^(사진( \d+장)?|동영상)$") if kind_of(path) in ("image", "video") else None
        me = self._me(alias, state)

        def ours(m):  # only ours when we know our name: "사진 보내줘" from someone else must not look like our photo
            return me in (None, m["sender"]) and (m["text"] == f"파일: {path.name}" or bool(shown and shown.match(m["text"])))

        def run(msgs):  # how many of the newest messages in a row look like this send
            return next((i for i, m in enumerate(reversed(msgs)) if not ours(m)), len(msgs))
        # Read by _gates right before the press. Photos in a row are identical messages (사진, ours, and a time the
        # chat may carry over from an earlier one), so the log cannot always tell the new one apart: one more of
        # them at the bottom of the chat counts too, but only while a message that is not one of them bounds the
        # run: when every loaded row is our photo, a read that loads one older row grows the run as well.
        before = run(self.current or [])
        for _ in range(15):
            self.sleep(0.6)
            try:
                fresh = self.sync(alias)
            except KakaoError:
                continue
            # Only the newest message counts.
            last = fresh[-1] if fresh else None
            if (last and ours(last)) or before < run(self.current) < len(self.current):
                state["unconfirmed"] = 0
                self._save_state(state)
                return {"sent": True, "verified": True, "file": str(path), "bytes": path.stat().st_size}
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"sent": "unknown", "verified": False, "note": "could not confirm the file in the chat. Do not retry; check the window"}

    # --- queue and schedule: messages that go out later, through send() and all its gates ---

    def _enqueue(self, alias, title, text, at, op_id=None):
        import uuid
        item = {"id": uuid.uuid4().hex[:8], "room": alias, "title": title, "text": text, "at": at, "added": self.now()}
        if op_id:
            item["op_id"] = op_id  # flush records the outcome under it, so send-result stops saying "queued"
        with self.lock():
            state = self.state()
            state.setdefault("queue", []).append(item)
            self._save_state(state)
        return {"queued": True, "id": item["id"], "at": at, "note": "sent later by `agent-kakao run` or `flush`, under the same limits"}

    def _settle_op(self, op_id, op, result):
        """The outcome of a queued op_id send, under its original request (asked), so a repeat stays a duplicate."""
        state = self.state()
        entry = state.setdefault("ops", {}).get(op_id) or op
        state["ops"][op_id] = {**entry, "asked": op.get("asked"), "result": result}
        self._save_state(state)

    def schedule(self, alias, text, at):
        """Send text at a local time (YYYY-MM-DDTHH:MM, seconds allowed). Checked now against the room's switches, sent by `run`."""
        import datetime
        self._safe("schedule")
        try:
            due = datetime.datetime.fromisoformat(at)
        except ValueError:
            raise KakaoError("invalid_args", "time looks like 2026-11-30T09:00")
        if due.tzinfo is not None:
            raise KakaoError("invalid_args", "give local time without a UTC offset, like 2026-11-30T09:00")
        if due < datetime.datetime.now() - datetime.timedelta(minutes=1):
            raise KakaoError("invalid_args", "that time has passed")
        room = self.room(alias)
        if not self.config().get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "this room cannot be sent to")
        if not text.strip():
            raise KakaoError("empty_text")
        signature = self.var(room, "signature")
        size = len(text.strip()) + (len(signature) + 1 if signature else 0)
        limit = self.var(room, "max_chars")
        if limit is not None and size > limit:
            raise KakaoError("too_long", f"{size} characters with the signature, limit {limit}")
        return self._enqueue(alias, room["title"], text.strip(),
                             due.isoformat(timespec="seconds" if due.second else "minutes"))

    def queue(self):
        return {"items": self.state().get("queue", [])}

    def cancel(self, item_id):
        with self.lock():
            state = self.state()
            before = state.get("queue", [])
            state["queue"] = [q for q in before if q["id"] != item_id]
            if len(state["queue"]) == len(before):
                raise KakaoError("not_found", item_id)
            for q in before:  # a cancelled --op-id send is settled, so send-result stops saying "queued"
                op = state.get("ops", {}).get(q.get("op_id")) if q["id"] == item_id else None
                if op and op.get("result", {}).get("sent") == "queued":
                    op["result"] = {"sent": False, "cancelled": True}
            self._save_state(state)
        return {"cancelled": item_id}

    def flush(self, on_result=None):
        """Send queued and due scheduled messages, oldest first, while the PC is unlocked. Items are taken out of the
        queue one at a time under the lock, so two runners never send the same item; every outcome is reported."""
        import datetime
        self._safe("flush")
        results, held = [], set()
        while True:
            with self.lock():
                if self.win.locked():
                    break
                state = self.state()
                now = datetime.datetime.now()
                cfg = self.config()
                if safe_level(cfg) >= 2:  # strict turned on mid-pass: leave every item in the queue, unsent
                    break
                paused = cfg.get("safe_mode")  # scheduled items wait in the queue while safe mode is on
                due = sorted((q for q in state.get("queue", []) if q["room"] not in held
                              and (not q["at"] or not paused and datetime.datetime.fromisoformat(q["at"]) <= now)),
                             key=lambda q: q["at"] or "")
                if not due:
                    break
                item = due[0]
                state["queue"] = [q for q in state["queue"] if q["id"] != item["id"]]
                self._save_state(state)  # out before sending: a crash must not send it twice
                op_id = item.get("op_id")
                op = state.get("ops", {}).get(op_id) if op_id else None
                try:
                    # A queued op_id goes through send() and every gate there, past its own "queued" record.
                    out = self.send(item["room"], item["text"], queue=False, op_id=op_id if op else None,
                                    from_queue=bool(op), title=item.get("title"))  # none in an item of v1.9.0
                    if op:
                        self._settle_op(op_id, op, {k: v for k, v in out.items() if k != "op_id"})
                except KakaoError as e:
                    out = {"error": e.code}
                    if op and e.code not in ("rate_limited", "awaiting_reply", "safe_mode", "screen_locked"):  # nothing was sent
                        self._settle_op(op_id, op, {"sent": False, "error": e.code})
                    if e.code in ("rate_limited", "awaiting_reply", "safe_mode", "screen_locked"):  # a wait, not a refusal: keep it
                        state = self.state()
                        state.setdefault("queue", []).insert(0, item)
                        self._save_state(state)
                        # The whole room waits for the rest of this pass, so its messages keep their order;
                        # other rooms go on. `run` tries again on its next pass.
                        held.add(item["room"])
                        out = {"held": e.code}  # top-level "waiting" stays the count still queued
                except Exception as e:  # noqa: BLE001 - one bad item must not hide the others
                    out = {"error": "internal", "message": f"{type(e).__name__}: {e}"}
                    if op and self.state().get("ops", {}).get(op_id, {}).get("result", {}).get("sent") == "queued":
                        self._settle_op(op_id, op, {"sent": False, "error": "internal"})  # failed before Enter
            result = {"id": item["id"], "room": item["room"], **out}
            results.append(result)
            if on_result:
                on_result(result)
            self.sleep(1)
        waiting = len(self.state().get("queue", []))
        return {"sent": results, "waiting": waiting, "locked": self.win.locked()}

    def run(self, interval=30, once=False, on_result=None):
        """Keep flushing the queue and schedule. For Task Scheduler, run `agent-kakao run --once` every minute."""
        self._safe("run")
        done = []
        while True:
            out = self.flush(on_result)
            done += out["sent"]
            if once:
                return {"sent": done, "waiting": out["waiting"], "locked": out["locked"]}
            self.sleep(max(10, interval))

    def autoreply(self, rules, ask_reply, interval=15, duration=None, on_event=None):
        """Watch rooms and answer messages that match a rule. ask_reply(event) returns the reply text (from a hook);
        every reply goes through send(), so the room's switches, limits and approval apply.

        A rule: {"room": alias, "keywords": [...], "mention": bool, "every_s": 60, "approve": true}.
        Mention matches @name for the names in the config's mention_names or my name in that room.
        """
        self._safe("autoreply")
        rooms = [r["room"] for r in rules]
        names = self.config().get("mention_names", [])
        last_reply = {}
        replies = []
        sent_texts = set()
        for r in rules:
            if not r.get("keywords") and not r.get("mention") and not r.get("all"):
                raise KakaoError("invalid_args", "give keywords or mention (or all) for each room")
            cap = self.var(self.room(r["room"]), "autoreply_max_per_hour")
            if cap is not None and (type(cap) is not int or cap < 0):
                raise KakaoError("invalid_args", f"autoreply_max_per_hour must be a whole number or null, not {cap!r}")

        def capped(room):
            cap = self.var(self.room(room), "autoreply_max_per_hour")
            hour = [t for entry in self._room_states(self.state(), self.room(room)["title"])
                    for t in entry.get("autoreplies", []) if self.now() - t < 3600]
            return cap is not None and len(hour) >= cap

        def handle(event):
            if event.get("gap"):
                return  # never answer a guess at what was missed
            rule = next(r for r in rules if r["room"] == event["room"])
            text = event["message"]["text"]
            signature = self.var(self.room(event["room"]), "signature")
            if (signature and text.rstrip().endswith(signature)) or text in sent_texts:
                return  # our own reply, seen before our name in that room is known
            me = self._me(event["room"])
            mentioned = any(f"@{n}" in text for n in names + ([me] if me else []))
            hit = [k for k in rule.get("keywords", []) if k and k.casefold() in text.casefold()]
            if not (hit or (rule.get("mention") and mentioned) or rule.get("all")):
                return
            title = self.room(event["room"])["title"]  # two aliases of one room share its pace
            if self.now() - last_reply.get(title, 0) < rule.get("every_s", 60):
                replies.append({"room": event["room"], "skipped": "too_soon"})
                return
            if self.config().get("safe_mode"):  # turned on while the loop runs: stop replying
                replies.append({"room": event["room"], "skipped": "safe_mode"})
                return
            if capped(event["room"]):  # before the hook: nothing is asked or sent past the cap
                replies.append({"room": event["room"], "skipped": "autoreply_cap"})
                return
            reply = (ask_reply(event) or "").strip()
            if not reply:
                replies.append({"room": event["room"], "skipped": "no_reply"})
                return
            room = self.room(event["room"])
            if rule.get("approve", True) and not self.approve(room["title"], f"[auto-reply] {text[:200]}\n->\n{reply}"):
                replies.append({"room": event["room"], "skipped": "not_approved"})
                return
            if self.config().get("safe_mode"):  # checked again: approval and the hook take time
                replies.append({"room": event["room"], "skipped": "safe_mode"})
                return
            try:
                with self.lock():
                    if capped(event["room"]):  # again under the lock: another autoreply process may have replied
                        raise KakaoError("autoreply_cap")
                    out = self.send(event["room"], reply, queue=False, approved=rule.get("approve", True))
                    state = self.state()
                    times = state["rooms"].setdefault(event["room"], {}).get("autoreplies", [])
                    state["rooms"][event["room"]]["autoreplies"] = [t for t in times if self.now() - t < 3600] + [self.now()]
                    self._save_state(state)
                sent_texts.add(reply)
            except KakaoError as e:
                out = {"error": e.code}
            last_reply[title] = self.now()
            result = {"room": event["room"], "to": text[:200], "reply": reply, **out}
            replies.append(result)
            if on_event:
                on_event({"event": "auto_reply", "untrusted": True, **result})  # "to" quotes someone else

        self.watch(rooms, (), interval, duration, handle)
        return {"untrusted": True, "replies": replies}

    def _experimental(self, name):
        if not self.config().get("experimental"):
            raise KakaoError("experimental", f"{name} clicks KakaoTalk's filter chips, which can misfire. "
                             "Set \"experimental\": true in config.json to use it, and watch the screen")

    def room_action(self, alias, action):
        """read, mute (toggle), pin (toggle) or hide a room from the chat list without opening it."""
        if action not in ("read", "mute", "pin", "hide"):
            raise KakaoError("invalid_args", "action is read, mute, pin or hide")
        room = self.room(alias)
        if not self.config().get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "changing a room needs the same switches as sending to it")
        confirm = None
        if action == "hide":
            def confirm(kind):
                return self.approve(room["title"], "[hide room] 대화 목록에서 이 방을 숨깁니다.")
        return {**self.win.list_action(room["title"], action, confirm), "note": "mute and pin toggle the current setting"}

    def unread(self, limit=8):
        """Rooms with unread messages, by name, without opening them. Feed the names to read, missed or room read."""
        out = self.win.unread_rooms(max(1, min(limit, 15)))
        allowed = {r["title"] for r in self.config().get("rooms", {}).values()}
        any_title = bool(self.config().get("read_any") or self.config().get("send_any"))
        for r in out["rooms"]:
            r["readable"] = any_title or r["title"] in allowed
        channels = CHANNELS_NOTE[out.get("channelsDetected", True)]  # Windows tells them apart
        return {"untrusted": True, **out, "note": f"nothing was opened or marked read; {channels}"}

    def _mark_rooms(self, rooms):
        """Add each chat-list row's allowlist alias (or None) and whether read/missed may open it."""
        cfg = self.config()
        aliases = {r["title"]: a for a, r in cfg.get("rooms", {}).items()}
        any_title = bool(cfg.get("read_any") or cfg.get("send_any"))
        for r in rooms:
            r["alias"] = aliases.get(r["title"])
            r["readable"] = any_title or r["alias"] is not None
        return rooms

    def folder_rooms(self, folder, limit=200, unread_only=False):
        """The chat-list rows of one KakaoTalk folder (e.g. 안읽음), without opening any room. The backend switches to
        the folder and back; folderRestored says whether the previous folder is showing again."""
        if not folder or not folder.strip():
            raise KakaoError("invalid_args", "folder is empty")
        out = self.win.folder_rooms(folder.strip(), max(1, min(limit, 300)), unread_only)
        self._mark_rooms(out["rooms"])
        channels = CHANNELS_NOTE[out.get("channelsDetected", False)]
        return {"untrusted": True, **out, "note": f"nothing was opened or marked read; {channels}"}

    def folders(self):
        """KakaoTalk's chat-list folders, their unread counts and which one is showing. Switches no folder."""
        return {"untrusted": True, **self.win.room_folders()}

    def members(self, alias):
        """A group room's members from its 대화상대 list: name, isSelf, role (owner, staff or None)."""
        room = self.room(alias)
        if not getattr(type(self.win), "member_list_supported", True):  # before hwnd(): auto_open would mark it read
            raise KakaoError("member_list_unsupported", "the member list is read on macOS only for now")
        was_open = room["title"] in self.win.chat_windows()
        hwnd = self.hwnd(room)
        try:
            out = self.win.member_list(hwnd)
        finally:
            if not was_open:
                self.win.close_window(hwnd)
        return {"untrusted": True, "room": alias, **out}

    def channels(self, limit=5):
        """Channel (business) rooms at the top of the 채널 filter, with how much of each looks like advertising."""
        self._experimental("channels")
        rooms = self.win.channel_rooms(max(1, min(limit, 10)))
        for r in rooms:
            r.pop("last", None)
        return {"untrusted": True, "rooms": rooms,
                "note": "opening each room marked it read; leave one with `agent-kakao leave \"<title>\"` (asks first)"}

    def leave_channel(self, title, yes=False, full_backup=False):
        """Leave a channel (business) room by its exact title. Asks a person first unless yes (CLI only)."""
        self._safe("leave")
        self._experimental("leave --channel")
        if not self.config().get("send_enabled", True):
            raise KakaoError("send_disabled", "send_enabled is false in config.json; leaving needs it, like sending")

        self._arm_backup(full_backup)

        def confirm(kind):
            return yes or self.approve(title, "[leave channel room] 이 채널 채팅방에서 나갑니다. 대화 내용이 사라집니다.")
        return self.win.leave_channel(title, confirm, auto=yes)

    def _backup_left(self, title, raw):
        """Save a room's text right before it is left: <data>/left/<title>_<time>.jsonl (parsed) and .txt (as copied)."""
        folder = self.data / "left"
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{UNSAFE_NAME.sub('_', title).strip(' .') or 'room'}_{time.strftime('%Y%m%d-%H%M%S')}"
        messages = parse(raw) if raw else []
        (folder / f"{stem}.txt").write_text(raw or f"(no text could be copied from {title}: card-only channel)\n", "utf-8")
        (folder / f"{stem}.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages), "utf-8")
        return str(folder / f"{stem}.jsonl")

    def _arm_backup(self, full):
        self.win.backup = self._backup_left
        self.win.full_backup = bool(full)

    def leave_channels(self, only=None, keep=(), limit=None, older_than=None, unknown="stop", preview=False, full_backup=False):
        """Leave many channel rooms in one pass (CLI only, experimental). No dialogs: the caller already chose.
        older_than (days) leaves only rooms whose newest message is older than that, oldest first.
        With leave_channels_max set, one run checks (so leaves) at most that many rows; asking for more is refused."""
        import datetime
        self._safe("leave-channels")
        self._experimental("leave-channels")
        cfg = self.config()
        if not cfg.get("send_enabled", True):
            raise KakaoError("send_disabled", "send_enabled is false in config.json; leaving needs it, like sending")
        cap = cfg.get("leave_channels_max")
        if cap is not None and (type(cap) is not int or cap < 0):
            raise KakaoError("invalid_args", f"leave_channels_max must be a whole number or null, not {cap!r}")
        if cap is not None and not preview:
            asked = len(only) if only else limit
            if cap < 1 or (asked is not None and asked > cap):
                raise KakaoError("leave_cap", f"{asked} rooms asked, but one run leaves at most {cap} "
                                 "(leave_channels_max in config.json). Run it again for the rest")
            if limit is None and not only:  # without --only, every row checked may be left
                limit = cap
        limit = 30 if limit is None else limit
        self._arm_backup(full_backup)
        if older_than:
            cutoff = datetime.datetime.now() - datetime.timedelta(days=older_than)
            return self.win.leave_old_channels(cutoff, set(keep), max(1, min(limit, 60)), unknown, preview)
        return self.win.leave_channels(set(only) if only else None, set(keep), max(1, min(limit, 60)))

    def leave(self, alias, yes=False, full_backup=False):
        """Click leave for a room. Always asks a person first; KakaoTalk then asks them to confirm."""
        self._safe("leave")
        room = self.room(alias)
        if not self.config().get("send_enabled", True) or not self.var(room, "send"):
            raise KakaoError("send_disabled", "leaving needs the room's send switch, like sending")

        self._arm_backup(full_backup)

        def confirm(kind):
            return yes or self.approve(room["title"], f"[leave {kind} room] 이 채팅방에서 나갑니다. 되돌릴 수 없습니다.")
        return self.win.list_action(room["title"], "leave", confirm, auto=yes)

    def photo(self, alias, ocr=False):
        """Save the newest photo in a room as a PNG: double-click it and capture KakaoTalk's photo viewer, then close
        the viewer. The last message must be a photo; the click lands on the lowest block in the chat. ocr adds the
        text recognized in the capture."""
        from . import ui
        if ocr:
            ocr_mod.available()
        room = self.room(alias)
        self.sync(alias)
        if not self.current or not re.match(r"^사진( \d+장)?$", self.current[-1]["text"]):
            raise KakaoError("not_a_photo", "the room's last message is not a photo")
        vw, vh, vpx = self.win.newest_photo(self.hwnd(room))
        folder = self.data / "photos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self._log(alias).stem}_{time.strftime('%Y%m%d-%H%M%S')}.png"
        # A backend hands back raw BGRA pixels (Windows) or a finished PNG (macOS).
        path.write_bytes(vpx if bytes(vpx[:8]) == b"\x89PNG\r\n\x1a\n" else ui.png_bytes(vw, vh, vpx))
        return self._with_ocr({"path": str(path), "width": vw, "height": vh, "message": self.current[-1],
                               "untrusted": True, "note": "the viewer window, photo included; open the PNG to look at it"},
                              path, ocr)

    def selftest(self, alias):
        """Send, read, edit and delete one message in the given room (use your own chat) to check that this KakaoTalk
        version still works with agent-kakao. Records the result; status warns when KakaoTalk changes.
        It holds the UI lock from start to end (nested when the CLI already holds it), so two selftests never
        interleave. After a failed step it looks at the input box: a selftest message left in it, or edit mode on one,
        is cleared where the backend can (cancel_edit); anything else is reported, never touched (#41)."""
        self._safe("selftest")  # it edits and unsends; refused before its test message goes out
        with self.lock():
            return self._selftest(alias)

    def _selftest(self, alias):
        import datetime
        room = self.room(alias)
        version = self.win.kakao_version()
        stamp = datetime.datetime.now().strftime("%H%M%S")
        text = f"agent-kakao selftest {stamp}"
        steps = []

        def step(name, fn):
            try:
                out = fn()
                ok = out.get("verified", True) is True if isinstance(out, dict) else bool(out)
            except KakaoError as e:
                # The detail names the call that failed (each control_not_found says where); the code alone did not.
                out, ok = {"error": e.code, "detail": str(e)}, False
            keep = ("error", "detail", "sent", "verified")
            steps.append({"step": name, "ok": ok, **({k: v for k, v in out.items() if k in keep}
                                                      if isinstance(out, dict) else {})})
            return ok

        gap = max(self.var(room, "min_interval_s") or 0, 1) + 0.5
        signature = self.var(room, "signature")
        sent_text = f"{text}\n{signature}" if signature else text
        sent = step("send", lambda: self.send(alias, text, queue=False))
        ok = sent and step("read", lambda: any(same_text(m["text"], sent_text) for m in self.read(alias, 5)["messages"]))
        if ok:
            self.sleep(gap)
            ok = step("edit", lambda: self.edit(alias, text + " ok"))
        if sent:  # clean up whenever the message is out, even after a failed step
            ok = step("unsend", lambda: self.unsend(alias)) and ok
        composer = None if ok else self._selftest_composer(room, signature)
        state = self.state()
        state["selftest"] = {"version": version, "ok": ok, "at": datetime.datetime.now().isoformat(timespec="seconds")}
        self._save_state(state)
        out = {"ok": ok, "kakao_version": version, "room": room["title"], "steps": steps,
               "note": "" if ok else "something failed; check the room for a leftover selftest message"}
        if composer:
            out["composer"] = composer
        return out

    def _selftest_composer(self, room, signature):
        """After a failed selftest: whether the input box is empty and out of edit mode. A selftest message in it (this
        run's or an earlier one's, edited or not) is what a selftest started, so it is cancelled where the backend can;
        a person's draft or edit is reported and left alone. None when the box is fine."""
        body = r"agent-kakao selftest \d{6}(?: ok)?" + (r"(?:\n" + re.escape(signature) + ")?" if signature else "")

        def owned(value):
            return isinstance(value, str) and re.fullmatch(body, value.strip()) is not None
        try:
            self.win.check_input(self.hwnd(room))
            return None
        except KakaoError as e:
            found = e
        cancel = getattr(self.win, "cancel_edit", None)
        if found.code != "input_not_empty" or cancel is None:
            return {"state": "not_checked" if found.code != "input_not_empty" else "not_empty", "error": found.code,
                    "detail": str(found)}
        try:
            cancelled = cancel(self.hwnd(room), owned)
            self.win.check_input(self.hwnd(room))
            return {"state": "cleared", "was": str(found)} if cancelled else None
        except KakaoError as e:
            return {"state": "not_empty", "error": e.code, "detail": str(e),
                    "note": "the input box holds something else, or edit mode is on; it was left as it is. Close edit "
                            "mode or clear the box in KakaoTalk before the next send"}

    def write_config(self, cfg):
        self._write_json(self.config_path, cfg, indent=2)

    @staticmethod
    def _write_json(path, value, indent=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                          delete=False, mode="w", encoding="utf-8", errors="backslashreplace")
        try:
            with tmp:
                json.dump(value, tmp, ensure_ascii=False, indent=indent)
            for attempt in range(5):
                try:
                    os.replace(tmp.name, path)  # a reader never sees a half-written file
                    return
                except PermissionError:  # Windows: another process has the file open for a moment
                    if attempt == 4:
                        raise
                    time.sleep(0.05)
        finally:
            try:
                pathlib.Path(tmp.name).unlink(missing_ok=True)  # gone after a replace; after a failure, never left behind
            except OSError:
                pass

    def files(self, limit=20, kind=None):
        """List what KakaoTalk saved to its download folder, newest first. On unless config sets files: false; the
        folder holds files from every room, not only allowlisted ones."""
        cfg = self.config()
        if not cfg.get("files", True):
            raise KakaoError("files_disabled", "\"files\" is false in config.json; set it to true (or remove it) to list "
                             "the KakaoTalk download folder")
        folder, top_only = download_folder(cfg)
        if not folder.is_dir():
            raise KakaoError("download_dir_missing", f"{folder} does not exist; set download_dir in config.json")
        # Nothing a symlink leads out of the folder; the macOS default (all of Downloads), and a broad download_dir with
        # download_top_only, are read at their top level.
        base = folder.resolve()
        found = [f for f in (folder.iterdir() if top_only else folder.rglob("*")) if f.is_file()
                 and (f.resolve().parent == base if top_only else f.resolve().is_relative_to(base))
                 and (kind is None or kind_of(f) == kind)]
        found.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        return {"untrusted": True, "folder": str(folder), "subfolders": not top_only, "total": len(found), "files": [
            {"path": str(f), "name": f.name, "kind": kind_of(f), "bytes": f.stat().st_size,
             "saved": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime))}
            for f in found[:limit]]}

    def _check_alias(self, alias, title, renamed):
        """Refuse an alias that would mix two rooms in one log file."""
        rooms, state = self.config().get("rooms", {}), self.state()
        entries = state["rooms"]

        def log_name(name):  # macOS and Windows do not tell A.jsonl from a.jsonl
            return unicodedata.normalize("NFC", self._log(name).name).casefold()
        same_log = [n for n in {alias, *rooms, *entries} if log_name(n) == log_name(alias)]
        if alias in rooms:
            other = rooms[alias].get("title") != title
        else:
            taken = next((n for n in same_log if n in rooms), None)
            if taken is not None:
                raise KakaoError("invalid_args", f"{alias} would share its log file with the alias {taken}; pick another alias")
            # remove_room records the title. Without one (removed by v1.9.0, or read by its exact title) what is kept
            # here can only be taken for the chat titled like the alias.
            titles = {t for n in same_log if (t := entries.get(n, {}).get("title"))}
            kept = self._log(alias).exists() or any(n in entries for n in same_log)
            other = bool(titles - {title}) if titles else kept and title != alias
            if not entries.get(alias, {}).get("title"):  # an item queued by v1.9.0 does not say which room it is for
                other = other or any(q["room"] == alias and "title" not in q for q in state.get("queue", []))
        if other and not renamed:
            raise KakaoError("invalid_args", f"the alias {alias} keeps another room's log or messages; pick another alias, or add "
                             "--renamed when it is the same room with a new name")

    def add_room(self, alias, title, send=True, renamed=False):
        """renamed: the alias keeps its log and state although the title is new, because the room is the same one."""
        with self.lock():
            self._check_alias(alias, title, renamed)
            cfg = self.config()
            room = {"title": title, "send": send}
            cfg.setdefault("rooms", {})[alias] = room
            self.write_config(cfg)
        return room

    def allow_any(self, read=True, send=False):
        cfg = self.config()
        cfg["read_any"], cfg["send_any"] = bool(read or send), bool(send)
        self.write_config(cfg)
        return {"read_any": cfg["read_any"], "send_any": cfg["send_any"], "send_enabled": bool(cfg.get("send_enabled", True))}

    def safe_mode(self, action="status", cli=False):
        """on, strict, off or status. Lowering the level is for a person at the CLI: an agent may raise it
        (off -> on -> strict), never lower it."""
        cfg = self.config()
        if action not in SAFE_LEVELS + ("status",):
            raise KakaoError("invalid_args", "action is on, strict, off or status")
        if action != "status":
            if not cli and (action == "off" or SAFE_LEVELS.index(action) < safe_level(cfg)):
                raise KakaoError("safe_mode", f"an agent cannot lower safe mode to {action}. A person can, in a "
                                 "terminal: `agent-kakao safe-mode off`")
            cfg["safe_mode"] = "strict" if action == "strict" else action == "on"  # on stays true, as before
            self.write_config(cfg)
        level = safe_level(cfg)
        return {"safe_mode": level >= 1, "level": SAFE_LEVELS[level],
                "refuses": list(SAFE_MODE_BLOCKS) + (list(STRICT_BLOCKS) if level >= 2 else [])}

    def remove_room(self, alias):
        with self.lock():
            cfg = self.config()
            room = cfg.get("rooms", {}).pop(alias, None)
            if room is None:
                raise KakaoError("room_not_allowed", alias)
            state = self.state()
            state["rooms"].setdefault(alias, {})["title"] = room.get("title")  # whose log this is, for the next add
            self._save_state(state)
            self.write_config(cfg)
        return {"removed": alias}
