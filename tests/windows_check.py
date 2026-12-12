"""Run: python tests/windows_check.py. backends/windows.py against a fake Win32 desktop (tests/winfakes.py), on any OS.
No real window, clipboard, mouse or KakaoTalk is touched."""
import ctypes
import datetime
import os
import pathlib
import tempfile
import types

from fakes import code, run_all
from winfakes import DLL, VK_RETURN, Room, fake_ctypes, make
from agent_kakao.backends import windows
from agent_kakao.messages import export_title


def sent(world):
    return [e[1] for e in world.log if e[0] == "sent"]


def opened(world):
    return [e[1] for e in world.log if e[0] == "opened"]


def chat(world, title="방"):
    room = next(r for r in world.rooms if r.title == title)
    return room, world.open(room).h


# --- process, lock and window discovery ---

class Version:
    """version.dll: a VS_FIXEDFILEINFO for 26.10.0.5364, or no version resource (size 0), or no root block."""

    def __init__(self, size=64, root=True):
        self.size, self.root = size, root

    def GetFileVersionInfoSizeW(self, exe, _):
        return self.size

    def GetFileVersionInfoW(self, exe, _, n, info):
        return True

    def VerQueryValueW(self, info, sub, ref, length):
        self.fixed = (windows.w.DWORD * 4)(0xFEEF04BD, 0x10000, (26 << 16) | 10, (0 << 16) | 5364)
        ref._obj.value = ctypes.addressof(self.fixed)
        return self.root


def test_kakao_version_reads_the_fixed_file_info():
    win, world, _ = make()
    with fake_ctypes(version=DLL(Version())):
        assert win.kakao_version() == "26.10.0.5364"
    assert win.kakao_exe().endswith("KakaoTalk.exe")


def test_kakao_version_is_none_without_version_info():
    win, world, _ = make()
    for version in (Version(size=0), Version(root=False)):
        with fake_ctypes(version=DLL(version)):
            assert win.kakao_version() is None


def test_kakao_exe_is_none_when_kakaotalk_is_not_running():
    win, world, _ = make(main_title=None)
    assert win.kakao_exe() is None and win.kakao_version() is None


def test_kakao_exe_is_none_when_the_process_cannot_be_opened_or_named():
    win, world, _ = make()
    world.main.pid = 9
    assert win.kakao_exe() is None
    world.main.pid, world.exe = 4242, ""
    assert win.kakao_exe() is None


def test_english_main_window_title_is_found():
    win, world, _ = make(main_title="KakaoTalk")
    assert win.kakao_exe()


def test_locked_follows_the_input_desktop():
    win, world, _ = make()
    assert win.locked() is False
    world.locked = True
    assert win.locked() is True


def test_chat_windows_lists_only_visible_windows_with_input_and_list():
    win, world, _ = make([Room("방"), Room("숨김")])
    _, hwnd = chat(world)
    _, hidden = chat(world, "숨김")
    world.wins[hidden].visible = False
    assert win.chat_windows() == {"방": [hwnd]}, "the main window and hidden rooms are not chat windows"


def test_missing_control_raises_control_not_found():
    win, world, _ = make([Room("방")])
    room, hwnd = chat(world)
    world.wins[hwnd].find(windows.EDIT_CLASS).visible = False
    assert code(lambda: win.check_input(hwnd)) == "control_not_found"


# --- clipboard and reading ---

def test_read_raw_copies_the_transcript_and_restores_the_clipboard():
    win, world, _ = make([Room("방", lines=["[상대] [오후 2:01] 안녕"])])
    world.clip = "내 클립보드"
    _, hwnd = chat(world)
    assert win.read_raw(hwnd) == "[상대] [오후 2:01] 안녕"
    assert world.clip == "내 클립보드"


def test_read_raw_puts_the_ctrl_key_state_back():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    win.read_raw(hwnd)
    assert not world.kb[0x11] & 0x80, "Ctrl must not stay down for KakaoTalk's thread"
    attaches = [e for e in world.log if e[0] == "attach"]
    assert attaches and attaches[-1][2] is False, "the input threads are detached again"


def test_read_raw_stops_when_the_clipboard_holds_an_image():
    win, world, _ = make([Room("방")])
    world.clip_other = True
    _, hwnd = chat(world)
    assert code(lambda: win.read_raw(hwnd)) == "clipboard_has_non_text"
    assert world.clip_other, "the image is left on the clipboard"


def test_read_raw_empty_copy_raises_and_restores():
    win, world, _ = make([Room("방")])
    world.clip, world.copy_lines = "이전", []
    _, hwnd = chat(world)
    assert code(lambda: win.read_raw(hwnd)) == "empty_transcript"
    assert world.clip == "이전"


def test_read_raw_restores_an_empty_clipboard_as_empty():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    win.read_raw(hwnd)
    assert world.clip is None


def test_busy_clipboard_raises_after_retries():
    win, world, _ = make([Room("방")])
    world.clip_busy = 1000
    _, hwnd = chat(world)
    assert code(lambda: win.read_raw(hwnd)) == "clipboard_busy"


def test_clipboard_retries_a_briefly_busy_clipboard():
    win, world, _ = make([Room("방", lines=["[상대] [오후 2:01] 안녕"])])
    world.clip_busy = 3
    _, hwnd = chat(world)
    assert "안녕" in win.read_raw(hwnd)


def test_set_clip_raises_when_global_alloc_fails():
    win, world, _ = make()
    world.alloc_fails = True
    assert code(lambda: win._set_clip("x")) == "clipboard_busy"


def test_read_all_scrolls_up_until_nothing_older_loads():
    room = Room("방", lines=["[상대] [오후 2:01] 새것"])
    room.older = [f"[상대] [오전 9:{i:02d}] 옛날 {i}" for i in range(50)]
    win, world, _ = make([room])
    _, hwnd = chat(world)
    raw = win.read_all(hwnd)
    assert "옛날 0" in raw and "새것" in raw and not room.older


# --- the input box and sending ---

def test_check_input_accepts_the_placeholders_and_refuses_a_draft():
    win, world, _ = make([Room("방")])
    room, hwnd = chat(world)
    box = world.wins[hwnd].find(windows.EDIT_CLASS)
    for placeholder in windows.INPUT_PLACEHOLDERS:
        box.text = placeholder
        assert win.check_input(hwnd) == box.h
    box.text = "쓰다 만 글"
    assert code(lambda: win.check_input(hwnd)) == "input_not_empty"


def test_send_text_pastes_presses_enter_once_and_restores():
    win, world, _ = make([Room("방")])
    world.clip = "원래 클립"
    _, hwnd = chat(world)
    world.fg = world.other.h
    win.send_text(hwnd, "안녕\n두 줄")
    assert sent(world) == ["안녕\n두 줄"]
    assert world.clip == "원래 클립" and world.fg == world.other.h, "clipboard and the person's window come back"


def test_send_text_without_focus_presses_nothing():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.fg, world.refuse_fg = world.other.h, True
    assert code(lambda: win.send_text(hwnd, "안녕")) == "focus_failed"
    assert not sent(world) and not [e for e in world.log if e[0] == "key"]


def test_send_text_mismatched_paste_clears_the_box_and_never_presses_enter():
    win, world, _ = make([Room("방")])
    room, hwnd = chat(world)
    box = world.wins[hwnd].find(windows.EDIT_CLASS)
    real_key = world.key

    def mangled(vk, ctrl):
        real_key(vk, ctrl)
        if vk == ord("V"):
            box.text += "!"  # an IME or a hook changed the text
    world.key = mangled
    assert code(lambda: win.send_text(hwnd, "안녕")) == "paste_mismatch"
    assert not sent(world) and box.text == "" and ("tap", VK_RETURN) not in world.log


def test_send_text_clipboard_failure_after_enter_is_not_an_error():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)

    def busy():
        world.clip_busy = 1000
    world.after_enter = busy
    win.send_text(hwnd, "한 번만")
    assert sent(world) == ["한 번만"], "an error here would invite a duplicate send"


def test_send_text_clipboard_failure_before_enter_raises():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.refuse_fg = True
    world.fg = world.other.h
    real = win._focus

    def focus_then_busy(h, e):
        world.clip_busy = 1000
        return real(h, e)
    win._focus = focus_then_busy
    assert code(lambda: win.send_text(hwnd, "x")) == "clipboard_busy"
    assert not sent(world)


# --- opening rooms through the chat-list search ---

def test_open_room_finds_the_exact_title_and_tidies_up():
    win, world, _ = make([Room("가족 여행 2"), Room("가족 여행")])
    hwnd = win.open_room("가족 여행")
    assert world.wins[hwnd].title == "가족 여행"
    assert world.panel.visible and world.search.visible, "Ctrl+Tab and Ctrl+F reached the search box"
    assert world.search.text == "" and world.fg == world.other.h, "search cleared, the person's window back"
    assert ("closed", "가족 여행 2") in world.log, "a partial match opened first is closed again"


def test_open_room_reports_rooms_it_opened_and_closed():
    win, world, _ = make([Room("가족 모임")])
    e = None
    try:
        win.open_room("가족")
    except windows.KakaoError as err:
        e = err
    assert e.code == "room_not_found" and "가족 모임" in str(e)
    assert not win.chat_windows(), "the wrong room is not left open"


def test_open_room_falls_back_to_plain_words_for_symbols():
    win, world, _ = make([Room("[공지] 팀")])
    world.symbol_search = False
    assert world.wins[win.open_room("[공지] 팀")].title == "[공지] 팀"


def test_open_room_with_nothing_found_says_so():
    win, world, _ = make([])
    assert code(lambda: win.open_room("없는 방")) == "room_not_found"


def test_open_room_restores_a_minimized_main_window():
    win, world, _ = make([Room("방")])
    world.main.iconic = True
    win.open_room("방")
    assert ("show", world.main.h, 9) in world.log


def test_open_room_needs_kakaotalk_running():
    win, world, _ = make(main_title=None)
    assert code(lambda: win.open_room("방")) == "kakao_not_running"


def test_open_room_stops_when_the_main_window_cannot_come_forward():
    win, world, _ = make([Room("방")])
    world.refuse_fg = True
    try:
        win.open_room("방")
    except windows.KakaoError as e:
        assert e.code == "focus_failed" and str(e).startswith("focus_failed: "), "it says what did not come forward"
    else:
        raise AssertionError("expected focus_failed")
    assert not opened(world)


def test_open_room_on_a_locked_session_says_screen_locked():
    win, world, _ = make([Room("방")])
    world.refuse_fg = world.locked = True
    assert code(lambda: win.open_room("방")) == "screen_locked"
    assert not opened(world)


def test_send_text_on_a_locked_session_says_screen_locked():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.fg, world.refuse_fg, world.locked = world.other.h, True, True
    assert code(lambda: win.send_text(hwnd, "안녕")) == "screen_locked"
    assert not sent(world) and not [e for e in world.log if e[0] == "key"]


def test_lock_check_that_fails_keeps_focus_failed():
    win, world, _ = make([Room("방")])
    world.refuse_fg = True

    def broken():
        raise OSError("no input desktop API")
    win.locked = broken
    assert code(lambda: win.open_room("방")) == "focus_failed", "the lock check fails open"


def test_screen_locked_is_a_wait():
    from agent_kakao import cli
    assert cli.RETRY["screen_locked"] == "wait"


def test_open_room_without_the_chat_tab_stops():
    win, world, _ = make([Room("방")])
    real = world.key
    world.key = lambda vk, ctrl: None if vk == 0x09 else real(vk, ctrl)
    assert code(lambda: win.open_room("방")) == "chat_tab_unavailable"


def test_open_room_without_the_search_box_stops():
    win, world, _ = make([Room("방")])
    real = world.key
    world.key = lambda vk, ctrl: None if vk == ord("F") else real(vk, ctrl)
    assert code(lambda: win.open_room("방")) == "search_unavailable"


def test_close_window_waits_until_the_window_is_gone():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    win.close_window(hwnd, wait=3)
    assert not world.wins[hwnd].alive


# --- chat-list menu actions (read, mute, pin, hide, leave) without opening the room ---

def test_list_action_marks_read_after_checking_the_rename_name():
    room = Room("가족", unread=3)
    win, world, scr = make([room])
    scr.pos = (7, 7)
    out = win.list_action("가족", "read")
    assert out == {"room": "가족", "action": "read", "kind": "chat"}
    assert room.unread == 0 and not opened(world), "read from the menu, the room never opened"
    assert scr.pos == (7, 7) and world.search.text == "", "cursor and search box are put back"
    assert not any(w.alive for w in world.top if w.cls == windows.CHAT_CLASS and w.owner), "rename dialog closed"


def test_list_action_skips_rows_whose_name_differs():
    first, target = Room("가족 여행"), Room("가족")
    win, world, _ = make([first, target])
    win.list_action("가족", "mute")
    assert "mute" in target.flags and "mute" not in first.flags


def test_list_action_refuses_channel_rows_and_closes_the_menu():
    win, world, _ = make([Room("채널", kind="channel")])
    assert code(lambda: win.list_action("채널", "mute")) == "not_supported"
    assert world.menu is None


def test_list_action_tells_a_favourite_channel_from_a_chat_by_its_last_item():
    win, world, _ = make([Room("즐겨찾는 채널", kind="favourite")])
    assert code(lambda: win.list_action("즐겨찾는 채널", "mute")) == "not_supported"


def test_list_action_refuses_an_action_the_menu_lacks():
    win, world, _ = make([Room("가족")])
    assert code(lambda: win.list_action("가족", "leave")) == "not_supported"
    assert world.menu is None


def test_list_action_asks_before_any_menu_opens():
    win, world, _ = make([Room("가족")])
    assert code(lambda: win.list_action("가족", "hide", confirm=lambda kind: False)) == "not_approved"
    assert not [e for e in world.log if e[0] == "click"]


def test_list_action_with_no_row_is_room_not_found():
    win, world, _ = make([])
    assert code(lambda: win.list_action("없는 방", "pin")) == "room_not_found"


def test_list_action_unknown_menu_presses_escape_and_clicks_nothing():
    room = Room("가족")
    room.flags.add("odd")
    win, world, _ = make([room])
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AGENT_KAKAO_DEBUG"] = tmp
        try:
            assert code(lambda: win.list_action("가족", "pin")) == "menu_unexpected"
        finally:
            del os.environ["AGENT_KAKAO_DEBUG"]
        assert list(pathlib.Path(tmp).glob("menu_*.png")), "the odd menu is saved for debugging"
    assert world.menu is None and room.flags == {"odd"}


def test_list_action_leave_saves_a_backup_first_and_leaves_confirmation_to_the_person():
    room = Room("오픈채팅", kind="open", lines=["[상대] [오후 2:01] 마지막 대화"])
    win, world, _ = make([room])
    saved = []
    win.backup = lambda title, raw: saved.append((title, raw)) or "backup.txt"
    out = win.list_action("오픈채팅", "leave")
    assert saved == [("오픈채팅", "[상대] [오후 2:01] 마지막 대화")] and out["backup"] == "backup.txt"
    assert "note" in out and room in world.rooms, "KakaoTalk's own confirmation is left open"


def test_list_action_leave_auto_presses_the_confirmation():
    room = Room("오픈채팅", kind="open")
    win, world, _ = make([room])
    out = win.list_action("오픈채팅", "leave", auto=True)
    assert out["left"] is True and room not in world.rooms


def test_confirmation_of_another_shape_is_cancelled():
    room = Room("오픈채팅", kind="open")
    win, world, _ = make([room])
    world.leave_dialog_size = (500, 400)
    assert win.list_action("오픈채팅", "leave", auto=True)["left"] is False
    assert room in world.rooms


def test_confirmation_without_two_buttons_is_cancelled():
    room = Room("오픈채팅", kind="open")
    win, world, _ = make([room])
    world.one_button = True
    assert win.list_action("오픈채팅", "leave", auto=True)["left"] is False and room in world.rooms


def test_confirmation_that_never_appears_is_not_left():
    room = Room("오픈채팅", kind="open")
    win, world, _ = make([room])
    world.no_leave_dialog = True
    assert win.list_action("오픈채팅", "leave", auto=True)["left"] is False


# --- the 안읽음 filter: names from the rename dialog, nothing opened ---

def test_unread_rooms_names_rooms_without_opening_them():
    rooms = [Room("가족", unread=2), Room("읽은 방"), Room("광고 채널", kind="channel", unread=1), Room("회사", unread=5)]
    win, world, _ = make(rooms)
    out = win.unread_rooms(limit=8)
    assert [r["title"] for r in out["rooms"]] == ["가족", "회사"] and out["channels"] == 1
    assert out["filter_reset"] is True and world.chip == 0 and not opened(world)
    assert [r.unread for r in rooms] == [2, 0, 1, 5], "nothing was marked read"


def test_unread_rooms_reports_a_failed_filter_reset():
    win, world, _ = make([Room("가족", unread=2)])
    real = win._reset_all_chip
    calls = []

    def reset(main):
        calls.append(main)
        return real(main) if len(calls) == 1 else False  # the reset after reading does not take
    win._reset_all_chip = reset
    assert win.unread_rooms()["filter_reset"] is False


def test_unread_rooms_counts_special_rows_and_unnamed_rooms():
    odd, blank = Room("댓글 모음", unread=1), Room("이름 없음", unread=1, name="")
    odd.flags.add("odd")
    win, world, _ = make([odd, blank])
    out = win.unread_rooms()
    assert out["other_rows"] == 1 and out["unnamed"] == 1 and out["rooms"] == []


def test_unread_rooms_stops_when_the_filter_shows_no_count_badge():
    win, world, _ = make([Room("가족", unread=2)])
    world.no_badge = True
    assert code(lambda: win.unread_rooms()) == "menu_unexpected"
    assert world.chip == 0, "the filter goes back to 전체"


def test_unread_rooms_stops_when_no_rename_dialog_appears():
    win, world, _ = make([Room("가족", unread=2)])
    world.rename_rect = (150, 300, 900, 900)
    assert code(lambda: win.unread_rooms()) == "dialog_not_found"


def test_unread_rooms_stops_when_the_chip_row_is_not_at_its_start():
    win, world, _ = make([Room("가족", unread=2)])
    world.chip_scrolls = True
    assert code(lambda: win.unread_rooms()) == "chips_not_found"


def test_chip_clicks_need_the_main_window_in_front():
    win, world, _ = make([Room("가족", unread=2)])
    main = world.main.h
    world.refuse_fg, world.fg = True, world.other.h
    assert code(lambda: win._select_chip(main, lambda n: 1)) == "focus_failed"
    assert code(lambda: win._reset_all_chip(main)) == "focus_failed"


def test_click_chip_needs_at_least_two_chips():
    win, world, _ = make([Room("가족")])
    world.chips = lambda: [(88, 140)]
    world.fg = world.main.h
    assert code(lambda: win._click_chip(world.main.h, lambda n: 0)) == "chips_not_found"


def test_click_chip_past_the_last_chip_is_chips_not_found():
    win, world, _ = make([Room("가족")])
    world.fg = world.main.h
    assert code(lambda: win._click_chip(world.main.h, lambda n: n + 2)) == "chips_not_found"


def test_chip_that_never_turns_on_raises():
    win, world, _ = make([Room("가족")])
    world.fg = world.main.h
    real = world.click
    world.click = lambda x, y, right=False: None if 235 <= y < 265 else real(x, y, right)
    assert code(lambda: win._select_chip(world.main.h, lambda n: 1)) == "chips_not_found"


# --- channel rooms through the 채널 filter ---

def channels(*titles, promo=False):
    text = "(광고) 쿠폰 할인" if promo else "공지"
    return [Room(t, kind="channel", lines=["2026년 11월 29일 일요일", f"[{t}] [오후 2:01] {text}"]) for t in titles]


def test_channel_rooms_reads_the_first_rooms_and_goes_back_to_all():
    win, world, _ = make(channels("쇼핑", "은행", promo=True) + [Room("가족")])
    out = win.channel_rooms(limit=5)
    assert [r["title"] for r in out] == ["쇼핑", "은행"] and out[0]["promotional_share"] == 1.0
    assert world.chip == 0 and not win.chat_windows()


def test_channel_rooms_with_an_unreadable_room_counts_no_messages():
    win, world, _ = make(channels("쇼핑"))
    world.copy_lines = []
    out = win.channel_rooms()
    assert out[0]["messages"] == 0 and out[0]["last"] is None


def test_list_menu_without_the_chat_list_clicks_nothing():
    win, world, _ = make([Room("가족")])
    world.fg = world.main.h  # the chat tab (and its list) is not showing
    assert code(lambda: win._list_menu(world.main.h, 36)) == "chat_tab_unavailable"
    assert not [e for e in world.log if e[0] == "click"], "no click lands on whatever is at the screen's corner"


def test_channel_filter_must_show_channel_menus():
    win, world, _ = make([Room("가족")])
    world.fg, world.panel.visible = world.main.h, True
    assert code(lambda: win._prove_channel_filter(world.main.h)) == "menu_unexpected"


def test_leave_channel_leaves_the_exact_title_after_a_backup():
    win, world, _ = make(channels("쇼핑몰 2", "쇼핑몰"))
    saved = []
    win.backup = lambda title, raw: saved.append(title) or "b.txt"
    out = win.leave_channel("쇼핑몰", confirm=lambda kind: True, auto=True)
    assert out["left"] is True and out["backup"] == "b.txt" and saved == ["쇼핑몰"]
    assert [r.title for r in world.rooms] == ["쇼핑몰 2"] and world.chip == 0


def test_leave_channel_without_auto_leaves_the_filter_for_the_person():
    win, world, _ = make(channels("쇼핑몰"))
    out = win.leave_channel("쇼핑몰", confirm=lambda kind: True)
    assert "note" in out and world.chip == 3


def test_leave_channel_needs_approval():
    win, world, _ = make(channels("쇼핑몰"))
    assert code(lambda: win.leave_channel("쇼핑몰", confirm=lambda kind: False)) == "not_approved"
    assert not [e for e in world.log if e[0] == "click"]


def test_leave_channel_not_in_view_is_room_not_found():
    win, world, _ = make(channels("다른 채널"))
    assert code(lambda: win.leave_channel("쇼핑몰", confirm=lambda kind: True)) == "room_not_found"
    assert world.chip == 0


def test_leave_channels_leaves_wanted_rooms_and_keeps_the_rest():
    win, world, _ = make(channels("광고1", "은행", "광고2"))
    out = win.leave_channels(wanted={"광고1", "광고2"})
    assert out["left"] == ["광고1", "광고2"] and out["kept"] == ["은행"] and out["filter_restored"] is True
    assert [r.title for r in world.rooms] == ["은행"]


def test_leave_channels_keeps_its_results_when_the_filter_cannot_be_restored():
    win, world, _ = make(channels("광고1"))
    real = win._confirm_in_window

    def left_then_lose_focus(main, before):
        ok = real(main, before)
        world.refuse_fg, world.fg = True, world.other.h  # the person clicked into another app
        return ok
    win._confirm_in_window = left_then_lose_focus
    out = win.leave_channels()
    assert out["left"] == ["광고1"] and out["filter_restored"] is False


def test_leave_channels_keeps_rooms_already_left_when_a_later_step_fails():
    win, world, _ = make(channels("광고1", "광고2"))
    real, calls = win._list_menu, []

    def second_leave_fails(main, y):
        calls.append(y)
        if len(calls) > 2:  # proving the filter, then the first leave
            raise windows.KakaoError("chat_tab_unavailable")
        return real(main, y)
    win._list_menu = second_leave_fails
    out = win.leave_channels()
    assert out["left"] == ["광고1"] and out["stopped"] == "error:chat_tab_unavailable"
    assert out["filter_restored"] is True


def test_leave_channels_stops_at_a_failed_confirmation():
    win, world, _ = make(channels("광고1", "광고2"))
    world.one_button = True
    out = win.leave_channels()
    assert out["left"] == [] and [f["room"] for f in out["failed"]] == ["광고1"]


def old(title, day):
    return Room(title, kind="channel", lines=[f"{day.year}년 {day.month}월 {day.day}일 월요일",
                                              f"[{title}] [오후 2:01] 공지"])


def long_list(*bottom):
    """A 채널 filter longer than the view, newest first, so End shows the oldest at the bottom."""
    return [old(f"새 채널 {i}", datetime.date(2026, 11, 20)) for i in range(8)] + list(bottom)


CUTOFF = datetime.datetime(2026, 6, 1)


def test_leave_old_channels_preview_lists_old_rooms_and_stops_at_a_recent_one():
    win, world, _ = make(long_list(old("작년 2", datetime.date(2025, 5, 1)), old("작년 1", datetime.date(2025, 1, 1))))
    out = win.leave_old_channels(CUTOFF, preview=True)
    assert [r["room"] for r in out["would_leave"]] == ["작년 1", "작년 2"] and out["stopped"].startswith("recent:")
    assert len(world.rooms) == 10 and out["filter_restored"] is True


def test_leave_old_channels_leaves_oldest_first_and_keeps_kept_rooms():
    win, world, _ = make(long_list(old("작년 2", datetime.date(2025, 5, 1)), old("지킴", datetime.date(2024, 1, 1)),
                                   old("작년 1", datetime.date(2025, 1, 1))))
    out = win.leave_old_channels(CUTOFF, keep=("지킴",))
    assert [r["room"] for r in out["left"]] == ["작년 1", "작년 2"] and out["kept"] == ["지킴"]
    assert "지킴" in [r.title for r in world.rooms]


def test_leave_old_channels_stops_at_a_room_without_a_date():
    win, world, _ = make(long_list(Room("날짜 없음", kind="channel", lines=[])))
    out = win.leave_old_channels(CUTOFF)
    assert out["stopped"] == "no_date:날짜 없음" and out["left"] == []


def test_leave_old_channels_can_keep_undated_rooms():
    win, world, _ = make(long_list(Room("날짜 없음", kind="channel", lines=[])))
    world.copy_lines = []
    out = win.leave_old_channels(CUTOFF, unknown="keep", limit=3)
    assert len(out["kept"]) == 3 and out["left"] == []


def test_leave_old_channels_records_an_error_and_what_was_done():
    win, world, _ = make(long_list(old("작년 2", datetime.date(2025, 5, 1)), old("작년 1", datetime.date(2025, 1, 1))))
    real = win._list_menu
    calls = []

    def later_menus_fail(main, y):
        calls.append(y)
        if len(calls) > 2:  # proving the filter, then the first leave
            raise windows.KakaoError("menu_not_found")
        return real(main, y)
    win._list_menu = later_menus_fail
    out = win.leave_old_channels(CUTOFF)
    assert [r["room"] for r in out["left"]] == ["작년 1"] and out["stopped"] == "error:menu_not_found"


def test_leave_old_channels_stops_when_a_row_will_not_open():
    win, world, _ = make(long_list(old("작년", datetime.date(2025, 1, 1))))
    world.open = lambda room: None
    assert win.leave_old_channels(CUTOFF)["stopped"] == "could_not_open"


def test_leave_old_channels_on_a_short_list_leaves_nothing():
    """Known limit: with fewer channel rows than the view, End does not scroll and the bottom row is empty, so the
    first double-click finds no room. Pinned so a fix is a deliberate change; nothing is left either way."""
    rooms = [old("작년", datetime.date(2025, 1, 1))]
    win, world, _ = make(rooms)
    out = win.leave_old_channels(CUTOFF)
    assert out["stopped"] == "could_not_open" and out["left"] == [] and world.rooms == rooms


def test_leave_old_channels_stops_at_the_top_of_the_list():
    win, world, _ = make(long_list())
    out = win.leave_old_channels(datetime.datetime(2027, 1, 1), keep=tuple(r.title for r in world.rooms))
    assert out["stopped"] == "top_reached"


# --- the right-click menu on the last own bubble: edit and delete ---

def test_edit_last_replaces_the_text_after_seeing_the_original():
    room = Room("방", own=["첫", "원래 글"])
    win, world, scr = make([room])
    world.clip = "클립"
    _, hwnd = chat(world)
    scr.pos = (3, 4)
    win.edit_last(hwnd, "원래 글", "고친 글")
    assert room.own[-1] == "고친 글" and [e for e in world.log if e[0] == "edited"] == [("edited", "고친 글")]
    assert world.clip == "클립" and scr.pos == (3, 4)


def test_edit_last_never_presses_enter_when_the_box_shows_something_else():
    room = Room("방", own=["다른 글"])
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.edit_last(hwnd, "원래 글", "고친 글")) == "edit_unverified"
    assert room.own == ["다른 글"] and "editing" not in room.flags, "Escape left edit mode"
    assert ("tap", VK_RETURN) not in world.log


def test_edit_last_without_an_edit_item_is_menu_unexpected():
    room = Room("방", own=["원래 글"])
    room.edit_ok = False
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.edit_last(hwnd, "원래 글", "x")) == "menu_unexpected"
    assert world.menu is None and room.own == ["원래 글"]


def test_edit_last_stops_if_focus_is_lost_before_typing():
    room = Room("방", own=["원래 글"])
    win, world, _ = make([room])
    _, hwnd = chat(world)
    real, calls = win._focus, []

    def second_fails(h, e):
        calls.append(h)
        return real(h, e) and len(calls) < 2
    win._focus = second_fails
    assert code(lambda: win.edit_last(hwnd, "원래 글", "x")) == "focus_failed"
    assert room.own == ["원래 글"]


def test_edit_last_mismatched_paste_never_presses_enter():
    room = Room("방", own=["원래 글"])
    win, world, _ = make([room])
    _, hwnd = chat(world)
    real = world.key
    world.key = lambda vk, ctrl: real(vk, ctrl) if vk != ord("V") else None
    assert code(lambda: win.edit_last(hwnd, "원래 글", "고친 글")) == "paste_mismatch"
    assert room.own == ["원래 글"]


def test_bubble_menu_needs_an_own_bubble_at_the_bottom():
    room = Room("방", own=[], bottom="other")
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.edit_last(hwnd, "x", "y")) == "bubble_not_found"


def test_bubble_menu_refuses_a_bubble_with_messages_below_it():
    room = Room("방", own=["원래 글"], bottom="scrolled")
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.edit_last(hwnd, "원래 글", "y")) == "bubble_not_last"
    assert not [e for e in world.log if e[0] == "click" and e[3]], "no right-click"


def test_bubble_menu_that_does_not_open_is_menu_not_found():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    real = world.click
    world.click = lambda x, y, right=False: None if right else real(x, y, right)
    assert code(lambda: win.edit_last(hwnd, "마지막 메시지", "y")) == "menu_not_found"


def test_white_input_area_without_a_menu_is_never_clicked_as_one():
    """A tall white input area is the tallest bright column when no menu opened; the real theme is unverified, so
    pin the safe outcome: an error, the menu dismissed, no left click on a supposed item."""
    room = Room("방", own=["원래 글"])
    win, world, _ = make([room])
    world.white_chrome = True
    _, hwnd = chat(world)
    real = world.click
    world.click = lambda x, y, right=False: None if right else real(x, y, right)
    assert code(lambda: win.edit_last(hwnd, "원래 글", "y")) in ("menu_not_found", "menu_unexpected")
    clicks = [e for e in world.log if e[0] == "click"]
    assert all(e[1:3] == win._background for e in clicks), "only the chat background was clicked"
    assert room.own == ["원래 글"] and ("tap", VK_RETURN) not in world.log


def test_bubble_menu_needs_the_chat_window_in_front():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.refuse_fg, world.fg = True, world.other.h
    assert code(lambda: win.edit_last(hwnd, "마지막 메시지", "y")) == "focus_failed"
    assert code(lambda: win.unsend_last(hwnd, True, "마지막 메시지")) == "focus_failed"
    assert code(lambda: win.open_full(hwnd)) == "focus_failed"
    assert not [e for e in world.log if e[0] == "click"]


def test_bubble_menu_that_loses_the_foreground_makes_no_right_click():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    real = world.click

    def steal(x, y, right=False):
        real(x, y, right)
        world.fg = world.other.h
    world.click = steal
    assert code(lambda: win.edit_last(hwnd, "마지막 메시지", "y")) == "focus_failed"
    assert not [e for e in world.log if e[0] == "click" and e[3]]


def test_menu_delete_index_needs_exactly_one_submenu_item():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    win._background = (640, 580)
    rows = [(0, 0, 10, 10, False), (0, 24, 10, 34, False)]
    assert code(lambda: win._menu_delete_index(hwnd, rows)) == "menu_unexpected"


def test_unsend_last_deletes_for_everyone_after_the_copy_matches():
    room = Room("방", own=["지울 글"])
    win, world, _ = make([room])
    world.clip = "클립"
    _, hwnd = chat(world)
    win.unsend_last(hwnd, True, "지울 글")
    assert room.own == [] and ("deleted", "delete_everyone") in world.log and world.clip == "클립"


def test_unsend_last_only_for_me_picks_the_shorter_item():
    room = Room("방", own=["지울 글"])
    win, world, _ = make([room])
    _, hwnd = chat(world)
    win.unsend_last(hwnd, False, "지울 글")
    assert ("deleted", "delete_me") in world.log


def test_unsend_last_refuses_a_bubble_with_other_text():
    room = Room("방", own=["다른 글"])
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.unsend_last(hwnd, True, "지울 글")) == "bubble_mismatch"
    assert room.own == ["다른 글"]


def test_unsend_last_without_delete_for_everyone_says_so():
    room = Room("방", own=["지울 글"])
    room.everyone = False
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert code(lambda: win.unsend_last(hwnd, True, "지울 글")) == "unsend_unavailable"
    assert room.own == ["지울 글"] and world.menu is None


def test_unsend_last_without_a_submenu_deletes_nothing():
    win, world, _ = make([Room("방", own=["지울 글"])])
    world.no_submenu = True
    _, hwnd = chat(world)
    assert code(lambda: win.unsend_last(hwnd, True, "지울 글")) == "menu_not_found"


def test_unsend_last_without_a_confirm_button_escapes_selection_mode():
    room = Room("방", own=["지울 글"])
    win, world, _ = make([room])
    world.no_button = True
    _, hwnd = chat(world)
    assert code(lambda: win.unsend_last(hwnd, True, "지울 글")) == "menu_unexpected"
    assert room.own == ["지울 글"] and world.selection is None
    assert not [e for e in world.log if e[0] == "ticked_other"]


def test_copy_bubble_needs_a_copy_item_above_delete():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    win._background = (640, 580)
    assert code(lambda: win._copy_bubble(hwnd, [(0, 0, 9, 9, False), (0, 100, 9, 109, True)], 1)) == "menu_unexpected"


def test_copy_bubble_that_copies_nothing_returns_none():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    rows = [(0, 0, 9, 9, False), (0, 24, 9, 33, False), (0, 48, 9, 57, True)]
    assert win._copy_bubble(hwnd, rows, 2) is None


# --- 전체보기 viewer, photos, files ---

def test_open_full_copies_the_viewer_and_closes_it():
    room = Room("방", own=[], bottom="other", full="아주 긴\r\n전체 글")
    win, world, _ = make([room])
    _, hwnd = chat(world)
    assert win.open_full(hwnd) == "아주 긴\n전체 글"
    assert not win._viewers()


def test_open_full_without_a_viewer_raises():
    win, world, _ = make([Room("방", own=[], bottom="other", full="x")])
    world.no_viewer = True
    _, hwnd = chat(world)
    assert code(lambda: win.open_full(hwnd)) == "viewer_not_found"


def test_open_full_without_any_bubble_raises():
    win, world, _ = make([Room("방", own=[], bottom="none")])
    _, hwnd = chat(world)
    assert code(lambda: win.open_full(hwnd)) == "bubble_not_found"


def test_open_full_window_without_a_text_pane_is_not_taken_for_the_viewer():
    win, world, _ = make([Room("방", own=[], bottom="other", full="x")])
    world.viewer_body = False
    _, hwnd = chat(world)
    assert code(lambda: win.open_full(hwnd)) == "viewer_not_found"
    assert world.clip is None, "nothing was copied from it"


def test_open_full_empty_copy_raises():
    win, world, _ = make([Room("방", own=[], bottom="other", full="")])
    _, hwnd = chat(world)
    assert code(lambda: win.open_full(hwnd)) == "empty_transcript"


def test_newest_photo_captures_the_viewer_and_closes_it():
    win, world, scr = make([Room("방", bottom="photo")])
    _, hwnd = chat(world)
    scr.pos = (1, 2)
    width, height, px = win.newest_photo(hwnd)
    assert (width, height) == (60, 40) and len(px) == 60 * 40 * 4
    assert scr.pos == (1, 2) and not [w for w in world.top if w.alive and w.rect == (200, 100, 260, 140)]


def test_newest_photo_without_a_photo_block_raises():
    win, world, _ = make([Room("방", own=[], bottom="none")])
    _, hwnd = chat(world)
    assert code(lambda: win.newest_photo(hwnd)) == "bubble_not_found"


def test_newest_photo_viewer_that_never_opens_raises():
    win, world, _ = make([Room("방", bottom="photo")])
    world.no_viewer = True
    _, hwnd = chat(world)
    assert code(lambda: win.newest_photo(hwnd)) == "viewer_not_found"


def test_newest_photo_needs_focus():
    win, world, _ = make([Room("방", bottom="photo")])
    _, hwnd = chat(world)
    world.refuse_fg, world.fg = True, world.other.h
    assert code(lambda: win.newest_photo(hwnd)) == "focus_failed"


def files(world):
    return [e[1] for e in world.log if e[0] == "file_sent"]


def test_send_file_types_the_path_and_presses_send():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.fg = world.other.h
    win.send_file(hwnd, "C:\\사진\\a.jpg")
    assert files(world) == ["C:\\사진\\a.jpg"] and world.fg == world.other.h


def test_send_file_ignores_a_picker_left_open_for_another_room():
    win, world, _ = make([Room("방"), Room("다른 방")])
    _, other = chat(world, "다른 방")
    world.focus = world.wins[other].find(windows.EDIT_CLASS).h
    world.key(ord("T"), True)  # the person left a picker open in another room
    _, hwnd = chat(world)
    win.send_file(hwnd, "C:\\a.txt")
    assert files(world) == ["C:\\a.txt"]


def test_send_file_without_a_picker_sends_nothing():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    real = world.key
    world.key = lambda vk, ctrl: None if vk == ord("T") else real(vk, ctrl)
    assert code(lambda: win.send_file(hwnd, "C:\\a.txt")) == "picker_not_found"


def test_send_file_with_an_unexpected_picker_cancels_it():
    win, world, _ = make([Room("방")])
    world.odd_picker = True
    _, hwnd = chat(world)
    assert code(lambda: win.send_file(hwnd, "C:\\a.txt")) == "picker_unexpected"
    assert not any(w.alive and w.cls == "#32770" for w in world.top) and not files(world)


def test_send_file_when_the_picker_errors_cancels_only_its_picker():
    win, world, _ = make([Room("방")])
    world.picker_error = True
    _, hwnd = chat(world)
    assert code(lambda: win.send_file(hwnd, "C:\\없는.txt")) == "file_dialog_not_found"
    assert not any(w.alive and w.title == "열기" for w in world.top)


def test_send_file_rejected_by_kakaotalk_closes_its_dialog():
    win, world, _ = make([Room("방")])
    world.reject_file = True
    _, hwnd = chat(world)
    assert code(lambda: win.send_file(hwnd, "C:\\a.exe")) == "file_rejected"
    assert not files(world)


def test_send_file_dialog_of_another_size_is_not_pressed():
    win, world, _ = make([Room("방")])
    world.dialog_size = (800, 700)
    _, hwnd = chat(world)
    assert code(lambda: win.send_file(hwnd, "C:\\a.txt")) == "file_dialog_not_found"
    assert not files(world)


def test_send_file_dialog_that_cannot_be_focused_is_closed():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    real = world.picker_open

    def open_behind(picker):
        real(picker)
        world.refuse_fg, world.fg = True, hwnd
    world.picker_open = open_behind
    assert code(lambda: win.send_file(hwnd, "C:\\a.txt")) == "focus_failed"
    assert not files(world)


def test_send_file_needs_focus():
    win, world, _ = make([Room("방")])
    _, hwnd = chat(world)
    world.refuse_fg, world.fg = True, world.other.h
    assert code(lambda: win.send_file(hwnd, "C:\\a.txt")) == "focus_failed"


# --- KakaoTalk's own save of a chat (history_export) ---

def saving(older=()):
    """A chat window for 방 in front of nothing of ours, and an empty folder that goes with the test HOME."""
    room = Room("방", lines=["2026년 11월 29일 일요일", "[가나] [오후 2:01] 안녕"])
    room.older = list(older)
    win, world, _ = make([room])
    _, hwnd = chat(world)
    world.fg = world.other.h
    return win, world, hwnd, pathlib.Path(tempfile.mkdtemp(dir=os.environ["AGENT_KAKAO_HOME"]))


def dialogs(world):
    return [w for w in world.top if w.alive and w.cls == "#32770"]


def progress_windows(world, hwnd):
    return [w for w in world.top if w.cls == windows.CHAT_CLASS and w.owner and w.owner.h == hwnd]


def test_export_all_saves_reads_and_deletes_its_file():
    win, world, hwnd, folder = saving()
    raw = win.export_all(hwnd, folder)
    assert export_title(raw) == "방" and "[가나] [오후 2:01] 안녕" in raw
    assert list(folder.iterdir()) == [] and win.last_load == {"stop_reason": "exported"}
    assert world.fg == world.other.h and not dialogs(world)
    progress = progress_windows(world, hwnd)
    assert progress and not any(w.alive for w in progress), "the progress window is closed"
    assert not [e for e in world.log if e[0] in ("click", "tap")], "nothing in it is pressed"


def test_export_all_keeps_other_files_in_the_folder():
    win, world, hwnd, folder = saving()
    (folder / "KakaoTalk_20261129_내가저장.txt").write_text("내 파일", "utf-8")
    (folder / "agent-kakao-export-old.txt").write_text("지난번 것", "utf-8")
    win.export_all(hwnd, folder)
    assert sorted(p.name for p in folder.iterdir()) == ["KakaoTalk_20261129_내가저장.txt", "agent-kakao-export-old.txt"]


def test_export_all_never_touches_a_file_already_at_its_path():
    win, world, hwnd, folder = saving()
    saved_uuid = windows.uuid
    windows.uuid = types.SimpleNamespace(uuid4=lambda: types.SimpleNamespace(hex="fixed"))
    try:
        (folder / "agent-kakao-export-fixed.txt").write_text("남의 파일", "utf-8")
        assert code(lambda: win.export_all(hwnd, folder)) == "save_dialog_unexpected"
    finally:
        windows.uuid = saved_uuid
    assert (folder / "agent-kakao-export-fixed.txt").read_text("utf-8") == "남의 파일" and not dialogs(world)


def test_export_all_without_a_save_dialog_saves_nothing():
    win, world, hwnd, folder = saving()
    world.no_save_dialog = True
    assert code(lambda: win.export_all(hwnd, folder)) == "save_dialog_not_found"
    assert len([e for e in world.log if e == ("key", ord("S"), True)]) == windows.SAVE_TRIES
    assert list(folder.iterdir()) == [] and world.fg == world.other.h


def test_export_all_with_an_unexpected_dialog_cancels_it():
    win, world, hwnd, folder = saving()
    world.odd_save_dialog = True
    assert code(lambda: win.export_all(hwnd, folder)) == "save_dialog_unexpected"
    assert not dialogs(world) and list(folder.iterdir()) == []


def test_export_all_ignores_a_save_dialog_of_another_room():
    win, world, _, folder = saving()
    world.rooms.append(Room("다른 방"))
    _, other = chat(world, "다른 방")
    world.focus = world.wins[other].find(windows.EDIT_CLASS).h
    world.key(ord("S"), True)  # the person left a save dialog open in another room
    theirs = dialogs(world)[0]
    _, hwnd = chat(world)
    assert export_title(win.export_all(hwnd, folder)) == "방" and theirs.alive


def test_export_all_that_never_finishes_times_out_and_cleans_up():
    win, world, hwnd, folder = saving()
    world.export_stalls = True
    assert code(lambda: win.export_all(hwnd, folder)) == "export_timeout"
    assert list(folder.iterdir()) == [] and not any(w.alive for w in progress_windows(world, hwnd))


def test_export_all_of_a_file_that_is_not_utf8():
    win, world, hwnd, folder = saving()
    world.export_encoding = "cp949"
    assert code(lambda: win.export_all(hwnd, folder)) == "export_unreadable"
    assert list(folder.iterdir()) == []


def test_export_all_reads_a_file_with_a_bom():
    win, world, hwnd, folder = saving()
    world.export_encoding = "utf-8-sig"
    assert export_title(win.export_all(hwnd, folder)) == "방"


def test_export_all_with_a_draft_presses_nothing():
    win, world, hwnd, folder = saving()
    world.wins[hwnd].find(windows.EDIT_CLASS).text = "쓰다 만 글"
    assert code(lambda: win.export_all(hwnd, folder)) == "input_not_empty"
    assert not [e for e in world.log if e[0] == "key"]


def test_export_all_presses_ctrl_s_again_only_into_the_chat_window():
    win, world, hwnd, folder = saving()
    world.no_save_dialog, real = True, world.key

    def key(vk, ctrl):  # the person clicks back into their own app while the save dialog is awaited
        real(vk, ctrl)
        if ctrl and vk == ord("S"):
            world.fg, world.focus = world.other.h, None
    world.key = key
    assert code(lambda: win.export_all(hwnd, folder)) == "focus_failed"
    assert len([e for e in world.log if e == ("key", ord("S"), True)]) == 1 and list(folder.iterdir()) == []


def test_export_all_cancels_every_save_dialog_its_presses_opened():
    win, world, hwnd, folder = saving()
    real, presses = world.key, []

    def key(vk, ctrl):  # the first press's dialog is slow and shows up with the second press's own
        if not (ctrl and vk == ord("S")):
            return real(vk, ctrl)
        presses.append(vk)
        world.log.append(("key", vk, ctrl))
        if len(presses) == 2:
            world.open_save(world.wins[hwnd])
            world.open_save(world.wins[hwnd])
    world.key = key
    assert export_title(win.export_all(hwnd, folder)) == "방"
    assert len(presses) == 2 and dialogs(world) == [] and list(folder.iterdir()) == []


def test_export_all_needs_focus():
    win, world, hwnd, folder = saving()
    world.refuse_fg = True
    assert code(lambda: win.export_all(hwnd, folder)) == "focus_failed"
    assert not [e for e in world.log if e[0] == "key"]


# --- construction, approval, what is not there yet ---

def test_constructor_wires_user32_and_kernel32():
    win, world, _ = make()
    assert win.u.EnumWindows.argtypes and win.k.GlobalLock.restype is windows.w.LPVOID


def test_screen_is_made_once_on_first_use():
    win, world, _ = make()
    del win._ui, win._scr
    made = []
    from agent_kakao import ui
    saved = ui.Screen
    ui.Screen = lambda: made.append(1) or "screen"
    try:
        assert win._screen() == (ui, "screen") and win._screen() == (ui, "screen") and made == [1]
    finally:
        ui.Screen = saved


def test_approve_dialog_is_yes_only_on_idyes():
    seen = []

    class User32:
        def MessageBoxTimeoutW(self, owner, body, title, flags, lang, timeout):
            seen.append((body, title, timeout))
            return 6 if "보낼" in body else 7
    with fake_ctypes(user32=DLL(User32())):
        assert windows.approve_dialog("방", "보낼 글") is True
        assert windows.approve_dialog("방", "[leave 방]") is False
    assert "Send this message?" in seen[0][0] and "Do this?" in seen[1][0] and seen[0][2] == windows.APPROVE_TIMEOUT_MS


def test_member_list_is_not_supported_yet():
    win, world, _ = make()
    assert windows.Win32.member_list_supported is False
    assert code(lambda: win.member_list(1)) == "member_list_unsupported"


def test_folders_are_not_supported_yet_and_touch_nothing():
    win, world, _ = make([Room("가족", unread=1)])
    assert code(win.room_folders) == "folder_unsupported"
    assert code(lambda: win.folder_rooms("업무", 8, unread_only=True)) == "folder_unsupported"
    assert not world.log, "no click, key or window was used"


# --- ui.Screen and ui.window_capture over fake user32/gdi32 ---

class Gdi:
    """user32 and gdi32 for ui.py: a 3x2 screen of one BGRA colour, a cursor, and a log of mouse and key events."""

    def __init__(self):
        self.log, self.pos, self.live = [], (40, 50), set()

    def GetDC(self, h):
        return 1

    def ReleaseDC(self, h, dc):
        self.log.append("release")
        return 1

    def CreateCompatibleDC(self, dc):
        self.live.add("dc")
        return 2

    def CreateCompatibleBitmap(self, dc, width, height):
        self.live.add("bmp")
        return 3

    def SelectObject(self, dc, obj):
        return 4

    def SetStretchBltMode(self, dc, mode):
        return 1

    def StretchBlt(self, *args):
        self.log.append(("blt", args[3], args[4]))
        return 1

    def PrintWindow(self, h, dc, flags):
        self.log.append(("print", h, flags))
        return 1

    def GetWindowRect(self, h, ref):
        ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = 10, 10, 13, 12
        return 1

    def GetDIBits(self, dc, bmp, start, lines, pixels, info, usage):
        ctypes.memmove(pixels, b"\x01\x02\x03\xff" * (len(pixels.raw) // 4), len(pixels.raw))
        return lines

    def DeleteObject(self, obj):
        self.live.discard("bmp")
        return 1

    def DeleteDC(self, dc):
        self.live.discard("dc")
        return 1

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.pos
        return 1

    def SetCursorPos(self, x, y):
        self.pos = (x, y)
        return 1

    def mouse_event(self, flags, *rest):
        self.log.append(("mouse", flags))

    def keybd_event(self, vk, scan, flags, extra):
        self.log.append(("key", vk, flags))


def screen():
    from agent_kakao import ui
    gdi = Gdi()
    dll = DLL(gdi)
    with fake_ctypes(user32=dll, gdi32=dll):
        scr = ui.Screen()
    ui.time = windows.time
    return ui, scr, gdi


def test_screen_grab_returns_top_down_bgra_and_frees_gdi_objects():
    ui, scr, gdi = screen()
    assert scr.grab(0, 0, 3, 2, scale=2) == (6, 4, b"\x01\x02\x03\xff" * 24)
    assert ("blt", 6, 4) in gdi.log and not gdi.live and "release" in gdi.log


def test_screen_cursor_click_and_press():
    ui, scr, gdi = screen()
    assert scr.cursor() == (40, 50)
    scr.move(7, 8)
    scr.click(1, 2, right=True)
    scr.press(0x1B)
    assert gdi.pos == (1, 2) and [e for e in gdi.log if e[0] == "mouse"] == [("mouse", 0x0008), ("mouse", 0x0010)]
    assert [e for e in gdi.log if e[0] == "key"] == [("key", 0x1B, 0), ("key", 0x1B, 2)]


def test_window_capture_prints_the_window_even_when_covered():
    from winfakes import REAL_WINDOW_CAPTURE
    gdi = Gdi()
    dll = DLL(gdi)
    with fake_ctypes(user32=dll, gdi32=dll):
        width, height, px = REAL_WINDOW_CAPTURE(77)
    assert (width, height) == (3, 2) and len(px) == 24 and ("print", 77, 2) in gdi.log and not gdi.live


if __name__ == "__main__":
    run_all(dict(globals()), "windows")
