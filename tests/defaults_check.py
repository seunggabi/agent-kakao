"""Run: python tests/defaults_check.py. The permissive defaults: a config without send_enabled or files acts as if
both were true, an explicit false is kept, add allows sending unless --read-only, and init's Enter means yes for
sending and files but no for safe mode. The allowlist, safe mode and MCP limits stay as they were."""
import builtins
import json

from fakes import ROOM, capture, code, room, run_all

from agent_kakao import cli
from agent_kakao.backends import ocr as ocr_mod


def stubbed_input(answers):
    """input() that returns the given answers, then Enter (the default) for every later question."""
    it = iter(answers)
    old = builtins.input
    builtins.input = lambda prompt="": next(it, "")
    return old


def main(c, *argv):
    old = cli.Bridge
    cli.Bridge = lambda data, config: c.b
    try:
        exit_code, text = capture(lambda: cli.main(list(argv)))
    finally:
        cli.Bridge = old
    return exit_code, json.loads(text) if text.strip().startswith("{") else None


def saved(c):
    return json.loads(c.b.config_path.read_text("utf-8"))


def test_absent_send_enabled_sends():
    with room({"a": ROOM}) as c:
        c.config(send_enabled=None)
        assert "send_enabled" not in saved(c)
        assert c.b.send("a", "안녕")["verified"] and c.win.sent, "no send_enabled key: sending is on"


def test_explicit_send_enabled_false_is_kept():
    with room({"a": ROOM}, send_enabled=False) as c:
        assert code(lambda: c.b.send("a", "x")) == "send_disabled" and c.win.sent == []
        assert saved(c)["send_enabled"] is False, "nothing rewrites an explicit false"


def test_room_send_false_stays_read_only():
    with room({"a": {"title": "방", "send": False}}) as c:
        c.config(send_enabled=None)
        assert code(lambda: c.b.send("a", "x")) == "send_disabled", "an explicit send: false keeps a room read only"
        assert c.win.sent == [] and c.b.rooms()[0]["send"] is False


def test_room_without_send_key_can_send():
    with room({"b": {"title": "방"}}) as c:
        c.config(send_enabled=None)
        assert c.b.rooms()[0]["send"] is True, "a hand-written room without send may send"
        assert c.b.send("b", "안녕")["verified"] and c.win.sent == ["안녕"]


def test_defaults_send_false_makes_rooms_read_only():
    with room({"b": {"title": "방"}}, defaults={"send": False}) as c:
        assert code(lambda: c.b.send("b", "x")) == "send_disabled", "config defaults can still turn the room default off"
        assert c.win.sent == []


def test_allowlist_still_comes_first():
    with room({}) as c:
        c.config(send_enabled=None)
        assert code(lambda: c.b.send("아무 방", "x")) == "room_not_allowed", "no allow-any by default"


def test_no_config_file_reads_as_defaults():
    with room({}) as c:
        c.b.config_path.unlink()
        assert c.b.config() == {"rooms": {}}
        assert cli.status(c.b)["send_enabled"] is True and cli.status(c.b)["safe_mode"] is False


def test_status_doctor_and_allow_any_report_the_default():
    with room({"a": ROOM}) as c:
        c.config(send_enabled=None)
        assert cli.status(c.b)["send_enabled"] is True
        detail = next(x["detail"] for x in cli.doctor(c.b, korean=lambda: (True, ""))["checks"] if x["check"] == "config")
        assert "send_enabled=True" in detail and "files=True" in detail
        assert c.b.allow_any()["send_enabled"] is True
        c.config(send_enabled=False, files=False)
        detail = next(x["detail"] for x in cli.doctor(c.b, korean=lambda: (True, ""))["checks"] if x["check"] == "config")
        assert "send_enabled=False" in detail and "files=False" in detail
        assert cli.status(c.b)["send_enabled"] is False


def test_absent_files_lists_the_download_folder():
    with room({}) as c:
        folder = c.tmp / "받은 파일"
        folder.mkdir()
        (folder / "a.pdf").write_bytes(b"x")
        c.config(download_dir=str(folder))
        assert "files" not in saved(c)
        assert [f["name"] for f in c.b.files()["files"]] == ["a.pdf"], "no files key: listing is on"


def test_explicit_files_false_is_kept():
    with room({}) as c:
        c.config(files=False, download_dir=str(c.tmp))
        assert code(lambda: c.b.files()) == "files_disabled"
        image = c.tmp / "x.png"
        image.write_bytes(b"x")
        old = ocr_mod.available
        ocr_mod.available = lambda: None  # so the files gate is reached on runners without an OCR engine
        try:
            assert code(lambda: c.b.ocr(str(image))) == "path_not_allowed"
        finally:
            ocr_mod.available = old


def test_add_allows_sending_by_default():
    with room({}) as c:
        rc, env = main(c, "add", "fam", "가족")
        assert rc in (0, None) and env["data"] == {"title": "가족", "send": True}
        assert saved(c)["rooms"]["fam"]["send"] is True


def test_add_read_only():
    with room({}) as c:
        rc, env = main(c, "add", "fam", "가족", "--read-only")
        assert rc in (0, None) and env["data"]["send"] is False
        assert code(lambda: c.b.send("fam", "x")) == "send_disabled" and c.win.sent == []


def test_add_send_is_a_compatible_no_op():
    with room({}) as c:
        rc, env = main(c, "add", "fam", "가족", "--send")
        assert rc in (0, None) and env["data"]["send"] is True


def test_add_send_and_read_only_conflict():
    with room({}) as c:
        rc, _ = main(c, "add", "fam", "가족", "--send", "--read-only")
        assert rc == 2 and "fam" not in saved(c)["rooms"]


def test_init_enter_means_yes_for_send_and_files_no_for_safe_mode():
    with room({}) as c:
        c.config(send_enabled=None)
        old = stubbed_input(["y"])  # accept the risk, then Enter for every question
        try:
            rc, env = main(c, "init")
        finally:
            builtins.input = old
        cfg = saved(c)
        assert rc in (0, None) and env["ok"]
        assert cfg["send_enabled"] is True and cfg["files"] is True
        assert cfg["safe_mode"] is False, "Enter leaves safe mode off"
        assert cfg["defaults"]["send"] is True, "Enter lets rooms without their own send setting send"
        assert cfg["send_any"] is True and cfg["read_any"] is True, "Enter in init allows any room by exact title"
        assert env["data"]["rooms_send_by_default"] is True and env["data"]["send_any"] is True


def test_init_keeps_an_explicit_no_as_the_default():
    with room({}, send_enabled=False, files=False) as c:
        old = stubbed_input(["y"])
        try:
            main(c, "init")
        finally:
            builtins.input = old
        cfg = saved(c)
        assert cfg["send_enabled"] is False and cfg["files"] is False, "Enter keeps what the config already said"


def test_init_keeps_safe_mode_when_already_on():
    with room({}, safe_mode="strict") as c:
        old = stubbed_input(["y"])
        try:
            main(c, "init")
        finally:
            builtins.input = old
        assert saved(c)["safe_mode"] == "strict"


def init_with(c, answers):
    """Run init with answers in prompt order: risk, own chat title, send_enabled, files, rooms send by default,
    allow-any --send, safe mode. Missing answers are Enter."""
    old = stubbed_input(answers)
    try:
        rc, env = main(c, "init")
    finally:
        builtins.input = old
    assert rc in (0, None) and env["ok"], env
    return saved(c)


def test_init_rooms_send_by_default_answer_no():
    with room({"b": {"title": "방"}}) as c:
        cfg = init_with(c, ["y", "", "y", "y", "n"])
        assert cfg["defaults"]["send"] is False and cfg["defaults"]["min_interval_s"] == 0, "other defaults kept"
        assert code(lambda: c.b.send("b", "x")) == "send_disabled", "a room without send is now read only"


def test_init_rooms_send_by_default_enter_keeps_an_explicit_no():
    with room({}, defaults={"send": False}) as c:
        assert init_with(c, ["y"])["defaults"]["send"] is False


def test_init_allow_any_send_answer_yes():
    with room({}) as c:
        cfg = init_with(c, ["y", "", "y", "y", "y", "y"])
        assert cfg["read_any"] is True and cfg["send_any"] is True
        assert c.b.send("방", "안녕")["verified"], "an exact title outside the allowlist may send"


def test_config_without_any_keys_is_allowlist_only():
    with room({}) as c:
        assert "send_any" not in saved(c) and "read_any" not in saved(c)
        assert code(lambda: c.b.send("방", "x")) == "room_not_allowed", "only init's answer opens every room"


def test_init_allow_any_enter_keeps_an_explicit_no():
    with room({}, read_any=True, send_any=False) as c:
        cfg = init_with(c, ["y"])
        assert cfg["send_any"] is False and cfg["read_any"] is True, "Enter keeps an existing no"


def test_init_allow_any_answer_no_keeps_read_any():
    with room({}, read_any=True, send_any=True) as c:
        cfg = init_with(c, ["y", "", "y", "y", "y", "n"])
        assert cfg["send_any"] is False and cfg["read_any"] is True, "no turns off sending anywhere, not reading"


def test_mcp_cannot_send_when_a_person_turned_sending_off():
    with room({"a": ROOM}, send_enabled=False) as c:
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "kakao_send", "arguments": {"alias": "a", "text": "x"}}})
        _, text = capture(lambda: cli.serve_mcp(c.b), line + "\n")
        reply = json.loads(text.splitlines()[0])
        assert "send_disabled" in reply["result"]["content"][0]["text"] and c.win.sent == []
        assert saved(c)["send_enabled"] is False


def test_mcp_text_description_has_no_cli_flag():
    with room({}) as c:
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        _, text = capture(lambda: cli.serve_mcp(c.b), line + "\n")
        tools = {t["name"]: t for t in json.loads(text.splitlines()[0])["result"]["tools"]}
        assert "--stdin" not in json.dumps(tools["kakao_send"]["inputSchema"])
        assert not {"kakao_add", "kakao_allow_any", "kakao_init"} & set(tools), "allowlist changes stay CLI only"


def test_webhook_secret_help_names_the_signed_string():
    sub = next(a for a in cli.parser()._actions if a.dest == "cmd" or getattr(a, "choices", None) and "watch" in a.choices)
    help_text = next(a.help for a in sub.choices["watch"]._actions if "--webhook-secret" in a.option_strings)
    assert "<X-Agent-Kakao-Timestamp>.<body>" in help_text and "X-Agent-Kakao-Signature" in help_text


run_all(globals(), "defaults")
