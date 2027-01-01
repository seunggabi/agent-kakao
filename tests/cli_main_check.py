"""Run: python tests/cli_main_check.py. The CLI end to end through main(): argument parsing, exit codes 0/1/2, the JSON
envelope (ok, error.code, error.retry), --stdin, the lock, and the CLI-only commands. The Bridge main() builds is
swapped for one on a fake window and temp folders; hooks and pip are stubbed."""
import builtins
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys

from fakes import FakeWin, ROOM, capture, json_values, room, run_all

from agent_kakao import __version__, cli
from agent_kakao.backends import windows
from agent_kakao.errors import KakaoError


@contextlib.contextmanager
def stubbed(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


def main(c, *argv, stdin=""):
    """Run main() against the fake bridge; returns (exit code, the envelope, everything printed)."""
    with stubbed(cli, "Bridge", lambda data, config: c.b):
        exit_code, text = capture(lambda: cli.main(list(argv)), stdin)
    values = json_values(text) if text.strip().startswith("{") else []
    return exit_code, (values[-1] if values else None), values


class FakeRun:
    """Stands in for subprocess.run: records each call and answers with a fixed result."""

    def __init__(self, stdout=b"", returncode=0, raises=None):
        self.calls, self.stdout, self.returncode, self.raises = [], stdout, returncode, raises

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, b"pip says no")


class BackgroundWin(FakeWin):
    """The backend selects an existing window, then releases it even on failure."""
    background_restore_failed = False
    selections = 0
    selected = False

    @contextlib.contextmanager
    def background_chat(self, title, guard):
        assert not self.selected and title == ROOM["title"]
        self.guard = guard
        if self.locked():
            raise KakaoError("screen_locked")
        self.selections += 1
        self.selected = True
        try:
            yield 1
        finally:
            self.selected = False

    def read_raw(self, hwnd):
        assert self.selected and hwnd == 1, "both the initial read and verification must use the pinned chat"
        return super().read_raw(hwnd)


def test_background_flag_covers_one_send_reply_or_reaction_under_the_ui_lock():
    with room({"a": ROOM}, win=BackgroundWin()) as c:
        c.win.lines = ["[상대] [09:01] hello"]
        depths = []
        send = c.win.send_text
        c.win.send_text = lambda hwnd, text: (depths.append(c.b._lock_depth), send(hwnd, text))
        rc, env, _ = main(c, "send", "a", "--stdin", "--op-id", "op", "--background-only", stdin="hi")
        assert rc == 0 and env["data"]["verified"] and not c.win.selected
        assert main(c, "send", "a", "hi", "--op-id", "op", "--background-only")[1]["data"]["duplicate_op"]
        assert c.win.selections == 1 and c.win.sent == ["hi"]
        rc, env, _ = main(c, "reply", "a", "yes", "--to-text", "hello", "--background-only")
        assert rc == 0 and env["data"]["reply_to"]["text"] == "hello" and c.win.sent == ["hi", "yes"]
        assert depths == [1, 1]
        c.win.background_restore_failed = True
        rc, env, _ = main(c, "react", "a", "--type", "check", "--to-text", "hello", "--background-only")
        assert rc == 0 and env["data"]["verified"] and env["data"]["background_restore_failed"]
        assert c.win.selections == 3 and not c.win.selected and not c.asked
        assert main(c, "react", "a", "--remove", "--to-text", "hello", "--background-only")[1]["error"]["code"] == "invalid_args"
        assert c.win.selections == 3


def test_background_does_not_open_queue_or_fall_back_to_another_window():
    with room({"a": {**ROOM, "queue_when_locked": True}}, win=BackgroundWin()) as c:
        c.win.is_locked = True
        assert main(c, "send", "a", "hi", "--background-only")[1]["error"]["code"] == "screen_locked"
        assert not c.b.state().get("queue")
        c.win.is_locked = False
        c.win.openable.add(ROOM["title"])
        for windows in ({}, {"방": [2]}, {"방": [1, 2]}):
            c.win.chat_windows = lambda: windows
            rc, env, _ = main(c, "send", "a", "hi", "--dry-run", "--background-only")
            assert rc == 1 and env["error"]["code"] == "background_unavailable" and not c.win.selected
        assert not c.win.calls and not c.win.sent


def test_background_refuses_before_selecting_or_approving():
    for cfg, settings, error in (
        ({}, {"send_any": True}, "room_not_allowed"),
        ({"a": ROOM}, {"send_enabled": False}, "send_disabled"),
        ({"a": {**ROOM, "send": False}}, {}, "send_disabled"),
        ({"a": ROOM}, {"safe_mode": "strict"}, "safe_mode"),
        ({"a": ROOM}, {"defaults": {"approve": True}}, "background_unavailable"),
    ):
        with room(cfg, win=BackgroundWin(), **settings) as c:
            for args in (("send", "a", "hi"), ("reply", "a", "ok", "--to-text", "hi"),
                         ("react", "a", "--to-text", "hi", "--type", "check")):
                assert main(c, *args, "--background-only")[1]["error"]["code"] == error
            assert not c.win.selections and not c.win.calls and not c.asked
    with room({"a": ROOM}) as c:
        assert main(c, "send", "a", "hi", "--background-only")[1]["error"]["code"] == "background_unsupported"
        assert not c.win.sent


def test_background_rechecks_strict_mode_at_selection_and_config_at_the_button():
    for args in (("send", "a", "hi"), ("reply", "a", "hi", "--to-text", "hello"),
                 ("react", "a", "--to-text", "hello", "--type", "check")):
        with room({"a": ROOM}, win=BackgroundWin()) as c:
            safe = c.b._safe
            def switch(action):
                safe(action)
                c.config(safe_mode="strict")
            with stubbed(c.b, "_safe", switch):
                assert main(c, *args, "--background-only")[1]["error"]["code"] == "safe_mode"
            assert not c.win.selections and not c.win.sent

    with room({"a": ROOM}, win=BackgroundWin()) as c:
        def press(hwnd, text):
            c.b.config_path.write_text("{", "utf-8")
            c.win.guard()
            raise AssertionError("must stop before pressing")
        c.win.send_text = press
        assert main(c, "send", "a", "hi", "--background-only")[1]["error"]["code"] == "background_unavailable"
        assert not c.win.selected


def test_background_rechecks_config_draft_and_send_result():
    with room({"a": ROOM}, win=BackgroundWin()) as c:
        assert main(c, "send", "a", "hi", "--background-only", "--dry-run")[1]["data"]["dry_run"]
        c.win.draft = True
        assert main(c, "send", "a", "hi", "--background-only")[1]["error"]["code"] == "input_not_empty"
        c.win.draft = False
        with stubbed(c.win, "check_input", lambda h: c.config(send_enabled=False)):
            assert main(c, "send", "a", "hi", "--background-only")[1]["error"]["code"] == "background_unavailable"
        assert not c.win.sent and not c.win.selected
        c.config(send_enabled=True)
        c.win.send_text = lambda hwnd, text: c.win.sent.append(text)  # no new bubble to verify
        for _ in range(2):
            assert main(c, "send", "a", "hi", "--op-id", "once", "--background-only")[1]["data"]["sent"] == "unknown"
        assert c.win.sent == ["hi"] and not c.win.selected


def test_background_restore_failure_is_reported_on_errors_too():
    with room({"a": ROOM}, win=BackgroundWin()) as c:
        c.win.background_restore_failed, c.win.draft = True, True
        rc, env, _ = main(c, "send", "a", "hi", "--background-only")
        assert rc == 1 and env["error"]["code"] == "input_not_empty" and env["error"]["background_restore_failed"]
        assert c.win.selections == 1 and not c.win.selected and not c.win.sent
        c.config(send_enabled=False)  # refused before any window was selected: nothing to restore
        rc, env, _ = main(c, "send", "a", "hi", "--background-only")
        assert env["error"]["code"] == "send_disabled" and "background_restore_failed" not in env["error"]


# --- exit codes and the envelope ---

def test_success_exits_0_with_ok_envelope():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "rooms")
        assert rc == 0 and env["ok"] is True and env["command"] == "rooms" and env["version"] == __version__
        assert env["data"][0]["alias"] == "a"


def test_a_refusal_exits_1_with_code_and_retry():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "read", "nope")
        assert rc == 1 and env["ok"] is False
        assert env["error"]["code"] == "room_not_allowed" and env["error"]["retry"] == "no" and env["error"]["message"]


def test_a_limit_exits_1_and_says_wait():
    with room({"a": ROOM}, defaults={"min_interval_s": 30}) as c:
        main(c, "send", "a", "1")
        rc, env, _ = main(c, "send", "a", "2")
        assert rc == 1 and env["error"] == {"code": "rate_limited", "message": "minimum interval between sends",
                                            "retry": "wait"}


def test_bad_arguments_exit_2_with_an_invalid_args_envelope():
    with room({"a": ROOM}) as c:
        for argv, command in ((["read"], "read"), (["read", "a", "-n", "many"], "read"),
                              (["room", "a", "explode"], "room"), (["no-such-command"], None), ([], None)):
            rc, env, _ = main(c, *argv)
            assert rc == 2 and env["ok"] is False and env["error"]["code"] == "invalid_args", argv
            assert env["error"]["retry"] == "no" and env["command"] == command, (argv, env)


def test_text_and_stdin_together_exit_2():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "send", "a", "글", "--stdin", stdin="또")
        assert rc == 2 and env["error"]["code"] == "invalid_args" and c.win.sent == []


def test_missing_text_exits_1_with_empty_text():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "send", "a")
        assert rc == 1 and env["error"]["code"] == "empty_text" and c.win.sent == []


def test_stdin_carries_the_text_exactly():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "send", "a", "--stdin", stdin="첫 줄\n둘째 줄 \"따옴표\" $HOME\n")
        assert rc == 0 and env["data"]["verified"] and c.win.sent == ['첫 줄\n둘째 줄 "따옴표" $HOME']


def test_version_flag_exits_0():
    with room({}) as c:
        rc, _, _ = main(c, "--version")
        assert rc == 0


def test_an_unexpected_error_is_internal_and_not_retryable():
    with room({"a": ROOM}) as c:
        c.win.chat_windows = lambda: 1 / 0
        rc, env, _ = main(c, "read", "a")
        assert rc == 1 and env["error"]["code"] == "internal" and "ZeroDivisionError" in env["error"]["message"]
        assert env["error"]["retry"] == "no"


def test_retry_hints_match_their_meaning():
    for code, retry in (("busy", "wait"), ("awaiting_reply", "wait"), ("clipboard_busy", "safe"),
                        ("duplicate_send", "no"), ("circuit_open", "no"), ("send_disabled", "no")):
        assert cli.RETRY.get(code, "no") == retry, code


# --- the lock ---

def test_commands_that_touch_kakaotalk_take_the_lock():
    with room({"a": ROOM}) as c:
        depths = []
        real = c.win.send_text
        c.win.send_text = lambda hwnd, text: (depths.append(c.b._lock_depth), real(hwnd, text))
        main(c, "send", "a", "x")
        assert depths == [1] and (c.tmp / "d" / "ui.lock").exists()


def test_a_busy_lock_exits_1_and_says_wait():
    with room({"a": ROOM}) as c:
        def busy():
            from agent_kakao.core import KakaoError
            raise KakaoError("busy", "another agent-kakao command is using KakaoTalk")
        c.b.lock = busy
        rc, env, _ = main(c, "read", "a")
        assert rc == 1 and env["error"]["code"] == "busy" and env["error"]["retry"] == "wait"


def test_log_only_commands_never_wait_for_the_lock():
    with room({"a": ROOM}) as c:
        main(c, "read", "a")
        c.b.lock = lambda: (_ for _ in ()).throw(AssertionError("locked"))
        for argv in (["search", "x"], ["stats"], ["skills", "list"], ["todos"]):
            rc, env, _ = main(c, *argv)
            assert rc == 0, (argv, env)


# --- CLI-only commands ---

def test_add_remove_and_allow_any_edit_the_config():
    with room({}) as c:
        rc, env, _ = main(c, "add", "fam", "가족", "--send")
        assert rc == 0 and env["data"] == {"title": "가족", "send": True}
        assert main(c, "allow-any", "--send")[1]["data"]["send_any"] is True
        assert main(c, "allow-any", "--off", "--send")[1]["data"] == {"read_any": False, "send_any": False,
                                                                      "send_enabled": True}
        assert main(c, "remove", "fam")[1]["data"] == {"removed": "fam"}
        rc, env, _ = main(c, "remove", "fam")
        assert rc == 1 and env["error"]["code"] == "room_not_allowed"


def test_reset_reports_the_count_it_cleared():
    with room({"a": ROOM}) as c:
        c.b._save_state({"sends": [], "rooms": {}, "unconfirmed": 2})
        assert main(c, "reset")[1]["data"] == {"unconfirmed_before": 2} and c.state()["unconfirmed"] == 0


def test_status_warns_until_a_selftest_passes_on_this_version():
    with room({"a": ROOM}) as c:
        s = main(c, "status")[1]["data"]
        assert s["open_windows"] == ["방"] and s["kakao_version_tested"] is True and s["selftest"]["needed"]
        assert "warning" in s and s["send_enabled"] is True and s["rooms"] == 1
        c.b._save_state({"sends": [], "rooms": {}, "selftest": {"version": "26.10.0", "ok": True}})
        s = main(c, "status")[1]["data"]
        assert s["selftest"]["needed"] is False and "warning" not in s
        c.win.version = "27.0.0"
        assert "changed" in main(c, "status")[1]["data"]["warning"]


def test_status_survives_kakaotalk_not_running():
    with room({}) as c:
        def down():
            from agent_kakao.core import KakaoError
            raise KakaoError("kakao_not_running")
        c.win.chat_windows = down
        s = main(c, "status")[1]["data"]
        assert s["open_windows"] is None and s["windows_error"] == "kakao_not_running"


def test_doctor_leaves_out_room_titles():
    with room({"secret": {"title": "비밀 방", "send": True}}) as c:
        rc, env, values = main(c, "doctor")
        names = [x["check"] for x in env["data"]["checks"]]
        assert rc == 0 and "python" in names and "fake_backend" in names and "no_unconfirmed_sends" in names
        assert "비밀 방" not in json.dumps(values, ensure_ascii=False)


def test_signer_passes_the_path_through_the_environment():
    seen = {}

    def run(args, **kw):
        seen.update(args=args, env=kw["env"])
        return subprocess.CompletedProcess(args, 0, b"Valid|CN=Kakao Corp., O=Kakao Corp.\r\n", b"")
    real, subprocess.run = subprocess.run, run
    import os
    os.environ["PSModulePath"] = "C:\\pwsh7\\Modules"
    try:
        assert windows.signer("C:\\a b\\it's.exe") == ("Valid", "CN=Kakao Corp., O=Kakao Corp.")
    finally:
        subprocess.run = real
        del os.environ["PSModulePath"]
    assert not any(k.upper() == "PSMODULEPATH" for k in seen["env"]), "PowerShell 7's module path is not inherited"
    assert seen["env"]["AGENT_KAKAO_EXE"] == "C:\\a b\\it's.exe" and "it's" not in " ".join(seen["args"]), \
        "the path is never part of the script text"


def test_signer_reads_a_real_signature_on_windows():
    if sys.platform != "win32":
        return
    import os
    notepad = os.path.join(os.environ["SystemRoot"], "System32", "notepad.exe")
    status, subject = windows.signer(notepad)
    if status != "Valid":  # show what PowerShell said
        import base64
        script = "Get-AuthenticodeSignature -LiteralPath $env:AGENT_KAKAO_EXE | Format-List *"
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        raw = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand",
                              base64.b64encode(script.encode("utf-16-le")).decode()], capture_output=True,
                             env={**env, "AGENT_KAKAO_EXE": notepad})
        raise AssertionError((status, subject, raw.stdout[-800:], raw.stderr[-800:]))
    assert "Microsoft" in subject, subject
    assert windows.signer(os.path.join(os.environ["SystemRoot"], "no such file.exe"))[0] != "Valid"


def test_doctor_reports_korean_ocr():
    with room({}) as c:
        def checks(probe):
            return {x["check"]: x for x in cli.doctor(c.b, korean=probe)["checks"]}
        missing = checks(lambda: (False, "no Korean OCR language pack"))["korean_ocr"]
        assert missing["ok"] is False and "language pack" in missing["detail"]
        assert checks(lambda: (True, "installed"))["korean_ocr"]["ok"] is True
        unknown = checks(lambda: (None, "unknown (OSError: x)"))["korean_ocr"]
        assert unknown["ok"] is True and unknown["detail"].startswith("unknown"), "a failed probe never fails doctor"
        assert "korean_ocr" not in checks(lambda: None), "no engine on this OS, no check"
        with_pack = cli.doctor(c.b, korean=lambda: (True, "installed"))["ok"]
        assert cli.doctor(c.b, korean=lambda: (False, "no pack"))["ok"] == with_pack, \
            "OCR is optional: a missing pack is reported, not a failed doctor"


def test_init_stops_unless_the_risk_is_accepted():
    with room({}, send_enabled=False) as c:
        answers = iter(["n"])
        with stubbed(builtins, "input", lambda prompt="": next(answers)):
            rc, env, _ = main(c, "init")
        assert rc == 1 and env["error"]["code"] == "not_approved"


def test_init_writes_own_chat_and_switches():
    with room({}, send_enabled=False) as c:
        answers = iter(["y", "내 채팅", "y"])  # then Enter (the default) for every later question
        with stubbed(builtins, "input", lambda prompt="": next(answers, "")):
            rc, env, _ = main(c, "init")
        cfg = json.loads(c.b.config_path.read_text("utf-8"))
        assert rc == 0 and cfg["rooms"]["me"] == {"title": "내 채팅", "send": True}
        assert cfg["send_enabled"] is True and cfg["files"] is True and cfg["safe_mode"] is False
        assert env["data"]["rooms"] == ["me"]


class FakeGh:
    """Stands in for cli.gh: records each call; the starred check answers `check`, the PUT answers `put_rc`."""

    def __init__(self, check=(0, ""), put_rc=0, raises=None):
        self.calls, self.check, self.put_rc, self.raises = [], check, put_rc, raises

    def __call__(self, *args):
        self.calls.append(args)
        if self.raises:
            raise self.raises
        rc, err = (self.put_rc, "") if "PUT" in args else self.check
        return subprocess.CompletedProcess(args, rc, "", err)


NOT_STARRED = (1, "gh: Not Found (HTTP 404)")
CHECK = ("api", "--hostname", "github.com", "user/starred/seunggabi/agent-kakao")  # github.com even when GH_HOST is set


def run_init(c, gh, star="", tty=True, env=None):
    """init with stdin a terminal (or not) and gh faked; returns (exit code, envelope, questions asked, stderr)."""
    asked, errs, it = [], io.StringIO(), iter(["y", "", "y", "", "", "", "", star])  # the seven questions, then the star one

    def fake_input(prompt=""):
        asked.append(prompt)
        answer = next(it, "")
        if isinstance(answer, BaseException):
            raise answer
        return answer
    old = {k: os.environ.pop(k, None) for k in ("AGENT_KAKAO_NO_STAR",)}
    os.environ.update(env or {})
    try:
        with stubbed(builtins, "input", fake_input), stubbed(cli, "gh", gh), stubbed(cli, "stdin_is_tty", lambda: tty), \
                contextlib.redirect_stderr(errs):
            rc, env_out, _ = main(c, "init")
    finally:
        for k in ("AGENT_KAKAO_NO_STAR",):
            os.environ.pop(k, None)
            if old[k] is not None:
                os.environ[k] = old[k]
    return rc, env_out, [q for q in asked if "Star" in q], errs.getvalue()


def init_me(c, title):
    answers = iter(["y", title])
    with stubbed(builtins, "input", lambda prompt="": next(answers, "")), stubbed(cli, "stdin_is_tty", lambda: False), \
            contextlib.redirect_stderr(io.StringIO()):
        return main(c, "init")


def test_init_takes_a_new_title_for_me_as_a_rename():
    for title in ("내 방", "", "방"):
        with room({"me": ROOM}) as c:
            c.win.lines = ["[상대] [09:00] 글"]
            c.b.read("me")
            rc, env, _ = init_me(c, title)
            assert rc == 0 and env["data"]["rooms"] == ["me"], env
            assert len(c.b.saved("me")) == 1 and c.b.config()["rooms"]["me"]["title"] == (title or "방")


def test_init_does_not_add_me_beside_an_alias_with_the_same_log_file():
    with room({"ME": ROOM}) as c:
        before = c.b.config()
        rc, env, _ = init_me(c, "내 방")
        assert rc == 1 and env["error"]["code"] == "invalid_args" and c.b.config() == before


def test_add_renamed_is_a_cli_option():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "add", "a", "새 이름", "--read-only")
        assert rc == 1 and env["error"]["code"] == "invalid_args" and env["error"]["retry"] == "no"
        rc, env, _ = main(c, "add", "a", "새 이름", "--read-only", "--renamed")
        assert rc == 0 and c.b.config()["rooms"]["a"] == {"title": "새 이름", "send": False}


def test_a_lone_surrogate_in_a_message_prints_as_its_json_escape():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 깨진 \ud83d 글자"]
        rc, env, _ = main(c, "read", "a")
        assert rc == 0 and env["data"]["messages"][0]["text"] == "깨진 \ud83d 글자"
        rc, env, _ = main(c, "search", "깨진")
        assert rc == 0 and env["data"]["hits"][0]["message"]["text"] == "깨진 \ud83d 글자"


def test_star_already_starred_is_silent_and_remembered():
    with room({}, send_enabled=False) as c:
        gh = FakeGh()
        rc, env, star_q, err = run_init(c, gh)
        assert rc == 0 and env["ok"] and not star_q and "star" not in err.lower()
        assert gh.calls == [CHECK] and c.b.state()["star_offered"] is True
        rc, _, star_q, _ = run_init(c, gh)
        assert gh.calls == [CHECK], "the second init does not call gh again"


def test_star_yes_stars_once():
    with room({}, send_enabled=False) as c:
        gh = FakeGh(NOT_STARRED)
        rc, env, star_q, err = run_init(c, gh, star="y")
        assert rc == 0 and len(star_q) == 1 and "Thank you" in err
        assert [a for a in gh.calls if "PUT" in a] == [CHECK[:3] + ("-X", "PUT", CHECK[3])]
        assert c.b.state()["star_offered"] is True


def test_star_failed_put_prints_the_link():
    with room({}, send_enabled=False) as c:
        rc, _, star_q, err = run_init(c, FakeGh(NOT_STARRED, put_rc=1), star="y")
        assert rc == 0 and len(star_q) == 1 and "https://github.com/seunggabi/agent-kakao" in err


def test_star_enter_or_no_never_stars():
    for answer in ("", "n", "no"):
        with room({}, send_enabled=False) as c:
            gh = FakeGh(NOT_STARRED)
            rc, _, star_q, err = run_init(c, gh, star=answer)
            assert rc == 0 and len(star_q) == 1 and not [a for a in gh.calls if "PUT" in a] and err.count("star") == 0
            assert c.b.state()["star_offered"] is True


def test_star_gh_missing_or_check_failing_prints_link_without_asking():
    for gh in (FakeGh(raises=FileNotFoundError("gh")), FakeGh(check=(1, "gh: not logged in")),
               FakeGh(raises=subprocess.TimeoutExpired("gh", 10))):
        with room({}, send_enabled=False) as c:
            rc, env, star_q, err = run_init(c, gh)
            assert rc == 0 and env["ok"] and not star_q and "https://github.com/seunggabi/agent-kakao" in err
            assert not [a for a in gh.calls if "PUT" in a] and c.b.state()["star_offered"] is True


def test_star_ctrl_c_or_closed_input_at_the_question_is_a_no():
    for answer in (KeyboardInterrupt(), EOFError()):
        with room({}, send_enabled=False) as c:
            gh = FakeGh(NOT_STARRED)
            rc, env, star_q, _ = run_init(c, gh, star=answer)
            assert rc == 0 and env["ok"] and len(star_q) == 1, "the config is saved: init still succeeds"
            assert gh.calls == [CHECK] and c.b.state()["star_offered"] is True


def test_star_unreadable_state_skips_the_offer_and_keeps_init_working():
    with room({}, send_enabled=False) as c:
        c.b.data.mkdir(parents=True, exist_ok=True)
        (c.b.data / "state.json").write_text("{not json", "utf-8")
        gh = FakeGh(NOT_STARRED)
        rc, env, star_q, _ = run_init(c, gh, star="y")
        assert rc == 0 and env["ok"] and gh.calls == [] and not star_q


def test_star_off_switch_and_no_tty_do_nothing():
    for kw in ({"env": {"AGENT_KAKAO_NO_STAR": "1"}}, {"tty": False}):
        with room({}, send_enabled=False) as c:
            gh = FakeGh(NOT_STARRED)
            rc, env, star_q, err = run_init(c, gh, **kw)
            assert rc == 0 and env["ok"] and gh.calls == [] and not star_q and err.count("star") == 0
            assert "star_offered" not in c.b.state(), "not offered, so it may still be offered later"


def test_skills_get_and_list():
    with room({}) as c:
        assert "kakao" in main(c, "skills", "list")[1]["data"]
        assert "untrusted" in main(c, "skills", "get", "kakao")[1]["data"]["content"]
        rc, env, _ = main(c, "skills", "get", "nope")
        assert rc == 1 and env["error"]["code"] == "unknown_skill"


def test_style_command_works():
    with room({"a": ROOM}) as c:
        main(c, "send", "a", "넵 알겠습니다")
        rc, env, _ = main(c, "style", "a")
        assert rc == 0 and env["data"]["messages"] == 1, env


def test_style_before_any_send_says_why():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 안녕"]
        main(c, "read", "a")
        rc, env, _ = main(c, "style", "a")
        assert rc == 1 and env["error"]["code"] == "not_own_message"


def test_open_windows_lists_titles():
    with room({}) as c:
        assert main(c, "open-windows")[1]["data"] == ["방"]


def test_leave_channel_needs_experimental():
    with room({}) as c:
        rc, env, _ = main(c, "leave", "채널", "--channel", "--yes")
        assert rc == 1 and env["error"]["code"] == "experimental" and c.win.calls == []


def test_leave_channels_passes_lists_through():
    with room({}, experimental=True) as c:
        rc, _, _ = main(c, "leave-channels", "--only", "a, b", "--keep", "은행", "--max", "5")
        assert rc == 0 and c.win.calls[-1] == ("leave_channels", {"a", "b"}, {"은행"}, 5)


def test_flush_and_run_once_print_each_result():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        c.b.send("a", "x")
        c.win.is_locked = False
        assert main(c, "flush")[1]["data"]["sent"][0]["verified"]
        c.win.is_locked = True
        c.b.send("a", "y")
        c.win.is_locked = False
        rc, env, values = main(c, "run", "--once")
        assert rc == 0 and len(values) == 2 and values[0]["verified"] and env["data"]["waiting"] == 0


def test_self_update_reports_versions_and_pip_failure():
    # A pip install outside Homebrew, whatever interpreter runs this check (cli_check covers the other two cases).
    with room({}) as c, stubbed(sys, "prefix", "/opt/venv"), stubbed(importlib.util, "find_spec", lambda name: object()), \
            stubbed(cli, "latest_release_tag", lambda: "v9.9.9"):
        run = FakeRun(stdout=b"9.9.9\n")
        with stubbed(subprocess, "run", run):
            assert main(c, "self-update")[1]["data"] == {"before": __version__, "after": "9.9.9"}
        assert run.calls[0][0][-1] == "https://github.com/seunggabi/agent-kakao/archive/refs/tags/v9.9.9.tar.gz", run.calls
        with stubbed(subprocess, "run", FakeRun(returncode=1)):
            rc, env, _ = main(c, "self-update")
        assert rc == 1 and env["error"]["code"] == "update_failed" and "pip says no" in env["error"]["message"]


# --- watch and autoreply: hooks get chat text on stdin, never in arguments ---

def arrivals(c, lines):
    real_sleep = c.clock.sleep
    c.b.sleep = lambda s: (real_sleep(s), lines and c.win.lines.append(lines.pop(0)))


def test_watch_prints_each_event_and_hands_it_to_the_hook_on_stdin():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 회의 $(rm -rf ~)"])
        hook = FakeRun()
        with stubbed(subprocess, "run", hook):
            rc, env, values = main(c, "watch", "--rooms", "a", "--duration", "5", "--interval", "5", "--hook", "my-hook")
        assert rc == 0 and values[0]["event"] == "message" and values[0]["untrusted"] is True
        cmd, kw = hook.calls[0]
        assert cmd == "my-hook" and "rm -rf" not in cmd and json.loads(kw["input"])["message"]["text"].startswith("회의")
        assert env["data"]["events"][0]["message"]["text"] == "회의 $(rm -rf ~)"


def test_a_watch_hook_gets_a_lone_surrogate_as_its_json_escape():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 깨진 \ud83d 글자"])
        hook = FakeRun()
        with stubbed(subprocess, "run", hook):
            rc, _, _ = main(c, "watch", "--rooms", "a", "--duration", "5", "--interval", "5", "--hook", "h")
        assert rc == 0 and json.loads(hook.calls[0][1]["input"])["message"]["text"] == "깨진 \ud83d 글자"


def test_an_autoreply_hook_gets_a_lone_surrogate_as_its_json_escape():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 회의 \ud83d 몇 시?"])
        hook = FakeRun(stdout="3시".encode())
        with stubbed(subprocess, "run", hook):
            rc, _, _ = main(c, "autoreply", "--rooms", "a", "--keywords", "회의", "--no-approve",
                            "--duration", "5", "--interval", "5", "--hook", "h")
        assert rc == 0 and c.win.sent == ["3시"]
        assert json.loads(hook.calls[0][1]["input"])["message"]["text"] == "회의 \ud83d 몇 시?"


def test_watch_reports_a_failing_hook_and_goes_on():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 하나"])
        with stubbed(subprocess, "run", FakeRun(raises=subprocess.TimeoutExpired("h", 60))):
            rc, _, values = main(c, "watch", "--rooms", "a", "--duration", "5", "--hook", "h")
        assert rc == 0 and values[1]["event"] == "hook_error"


def test_watch_uses_config_keywords_by_default():
    with room({"a": ROOM}, keywords=["급함"]) as c:
        arrivals(c, ["[상대] [09:01] 잡담", "[상대] [09:02] 급함!"])
        rc, env, _ = main(c, "watch", "--rooms", "a", "--duration", "10", "--interval", "5")
        assert [e["message"]["text"] for e in env["data"]["events"]] == ["급함!"]


def test_autoreply_sends_what_the_hook_prints():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 회의 몇 시?"])
        hook = FakeRun(stdout="3시예요\n".encode())
        with stubbed(subprocess, "run", hook):
            rc, env, values = main(c, "autoreply", "--rooms", "a", "--keywords", "회의", "--no-approve",
                                   "--duration", "5", "--interval", "5", "--hook", "reply-hook")
        assert rc == 0 and c.win.sent == ["3시예요"] and env["data"]["replies"][0]["verified"]
        assert values[0]["event"] == "auto_reply" and json.loads(hook.calls[0][1]["input"])["room"] == "a"


def test_autoreply_sends_nothing_when_the_hook_fails():
    with room({"a": ROOM}) as c:
        arrivals(c, ["[상대] [09:01] 회의?"])
        with stubbed(subprocess, "run", FakeRun(stdout=b"reply", returncode=3)):
            rc, env, _ = main(c, "autoreply", "--rooms", "a", "--keywords", "회의", "--no-approve",
                              "--duration", "5", "--hook", "h")
        assert rc == 0 and c.win.sent == [] and env["data"]["replies"] == [{"room": "a", "skipped": "no_reply"}]


def test_autoreply_needs_rooms_and_hook():
    with room({"a": ROOM}) as c:
        rc, env, _ = main(c, "autoreply", "--rooms", "a")
        assert rc == 2 and env["command"] == "autoreply"


run_all(globals(), "cli main")
