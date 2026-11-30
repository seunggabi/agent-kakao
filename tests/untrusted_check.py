"""Run: python tests/untrusted_check.py. Calls every MCP tool on a fake KakaoTalk where everything other people control
(sender names, message text, window and room titles, folder names and previews, member names, file names) contains a
marker, and checks the rule from cli.TRUSTED_OUTPUT: any result that carries the marker has top-level
"untrusted": true, and a command listed as trusted never carries it."""
import datetime
import json
import pathlib

from fakes import FakeWin, capture, json_values, room, run_all

from agent_kakao import cli

EVIL = "EVIL"  # stands for text someone else wrote; a result showing it must say untrusted


class Win(FakeWin):
    def __init__(self):
        super().__init__()
        today = datetime.date.today()
        self.lines = [f"{today.year}년 {today.month}월 {today.day}일", f"[{EVIL}상대] [10:00] {EVIL} 내일까지 자료 보내주세요"]
        self.extra_windows = {f"{EVIL}방": [2]}
        self.full_text = f"{EVIL} 전체 텍스트"

    def unread_rooms(self, limit):
        return {"rooms": [{"title": f"{EVIL}방", "unread": 2}], "channels": 1}

    def room_folders(self):
        return {"folders": [{"name": f"{EVIL}폴더", "unread": 1}], "current": "전체"}

    def folder_rooms(self, folder, limit, unread_only=False):
        return {"folder": folder, "rooms": [{"title": f"{EVIL}방", "unread": 1, "preview": f"{EVIL} 미리보기"}],
                "folderChanged": True, "folderRestored": True}

    def member_list(self, hwnd):
        return {"members": [{"name": f"{EVIL}이름", "isSelf": False, "role": None}], "memberCount": 1, "complete": True}


def calls(tmp, queued):
    attachment = tmp / "보낼파일.txt"
    attachment.write_text("x", "utf-8")
    image = tmp / "d" / "photos" / "x.png"
    return [
        ("send", {"alias": "a", "text": "안녕", "op_id": "op"}), ("edit", {"alias": "a", "text": "안녕하세요"}),
        ("unsend", {"alias": "a"}), ("send", {"alias": "a", "text": "미리", "dry_run": True}),
        ("send_result", {"op_id": "op"}), ("doctor", {}), ("status", {}), ("rooms", {}), ("rooms", {"folder": "전체"}),
        ("read", {"alias": "a"}), ("history", {"alias": "a"}), ("ask", {"alias": "a", "text": "질문", "timeout": 5}),
        ("wait", {"alias": "a", "timeout": 1}),
        ("missed", {"peek": True}), ("full", {"alias": "a"}), ("send_file", {"alias": "a", "path": str(attachment)}),
        ("schedule", {"alias": "a", "text": "나중", "at": "2999-01-01T09:00"}), ("queue", {}), ("cancel", {"id": queued}),
        ("recent", {"minutes": 100000}), ("search", {"query": EVIL}), ("todos", {}),
        ("stats", {}), ("export", {"alias": "a"}), ("digest", {}), ("watch", {"duration": 1, "interval": 5}),
        ("screenshot", {"alias": "a"}), ("style", {"alias": "a"}),
        ("room", {"alias": "a", "action": "read"}), ("photo", {"alias": "a"}), ("ocr", {"path": str(image)}),
        ("unread", {}), ("folders", {}), ("members", {"alias": "a"}), ("files", {}), ("safe_mode", {"action": "status"}),
        ("skills", {"name": "kakao"}),
    ]


# Tools that may fail on the fake (no OCR engine on every CI runner; the last message is not a photo).
MAY_FAIL = {"photo", "ocr"}
# Results that must show the marker, so the check cannot pass by planting it nowhere.
MUST_CARRY = {"status", "read", "history", "ask", "wait", "recent", "search", "missed", "todos", "stats", "digest",
              "full", "unread", "folders", "members", "files", "rooms"}


def test_every_mcp_tool_marks_what_others_wrote():
    with room({"a": {"title": "방", "send": True}}, win=Win(), files=True) as c:
        downloads = c.tmp / "downloads"
        downloads.mkdir()
        (downloads / f"{EVIL}.pdf").write_bytes(b"x")
        c.config(download_dir=str(downloads))
        queued = c.b.schedule("a", "취소할 것", "2999-01-01T10:00")["id"]
        requests = calls(c.tmp, queued)
        replies = {}
        for start, end in ((0, 3), (3, len(requests))):  # edit and unsend first, before the other side answers
            if start:
                c.win.reply = f"{EVIL} 답장"
            lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                 "params": {"name": f"kakao_{n}", "arguments": a}}, ensure_ascii=False)
                     for i, (n, a) in enumerate(requests[start:end], start + 1)]
            _, text = capture(lambda: cli.serve_mcp(c.b), "\n".join(lines) + "\n")
            replies.update({r["id"]: r for r in map(json.loads, text.splitlines())})
        tools = {f"kakao_{n.replace('-', '_')}" for n, spec in cli.COMMANDS.items() if spec[1]}
        assert {f"kakao_{n}" for n, _ in requests} == tools, "every MCP tool is called"
        carried = set()
        for i, (name, args) in enumerate(requests, 1):
            out = json.loads(replies[i]["result"]["content"][0]["text"])
            command = out["command"]
            if not out["ok"]:
                assert name in MAY_FAIL, (name, out["error"])
                continue
            data = out["data"]
            if EVIL not in json.dumps(data, ensure_ascii=False):
                continue
            carried.add(command)
            assert command not in cli.TRUSTED_OUTPUT, f"{command} is listed as trusted but shows others' text"
            assert isinstance(data, dict) and data.get("untrusted") is True, (name, args, data)
        assert MUST_CARRY <= carried, MUST_CARRY - carried


def test_every_object_result_outside_the_trusted_list_is_marked():
    with room({"a": {"title": "방", "send": True}}) as c:
        for command in ("send", "stats", "export", "style", "files", "status", "rooms", "history"):
            assert cli.envelope(command, lambda: {"x": 1})["data"] == {"untrusted": True, "x": 1}
        for command in cli.TRUSTED_OUTPUT:
            assert "untrusted" not in cli.envelope(command, lambda: {"x": 1})["data"], command
        assert cli.envelope("rooms", lambda: [1])["data"] == [1], "list results keep their shape"
        assert cli.envelope("read", lambda: {"untrusted": True, "n": 1})["data"] == {"untrusted": True, "n": 1}
        assert c.b  # the bridge is unused here; the rule lives in the envelope


def test_the_cli_marks_too():
    with room({"a": {"title": "방", "send": True}}, win=Win()) as c:
        c.b.read("a")
        real, cli.Bridge = cli.Bridge, lambda data, config: c.b
        try:
            code, text = capture(lambda: cli.main(["history", "a"]))
        finally:
            cli.Bridge = real
        out = json_values(text)[-1]
        assert code == 0 and out["data"]["untrusted"] is True and f"{EVIL}상대" in out["data"]["senders"], out


def test_new_fields_only():
    """Marking adds one key; every field the result had before is still there, unchanged."""
    with room({"a": {"title": "방", "send": True}}, win=Win()) as c:
        before = c.b.history("a")
        after = cli.envelope("history", lambda: c.b.history("a"))["data"]
        assert after == before and before["untrusted"] is True, "history marks itself now (#34); nothing else changed"
        assert isinstance(pathlib.Path(after["log"]), pathlib.Path)


run_all(globals(), "untrusted")
