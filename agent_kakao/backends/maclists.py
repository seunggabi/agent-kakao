"""KakaoTalk for macOS: a group room's member list and the chat list's folders, through AX only (no mouse, keys or
clipboard). Pure parsers first, so they are tested without AX; then the AX steps, which take a MacOS backend.

Ported from kakaotalk-ax (src/macos_ax_logic.rs, src/macos_live.rs): the member-list and folder parsing, switching and
recovery, error codes and retry timings. Copyright (c) 2026 HyunSeob Lee, MIT License: see THIRD_PARTY_NOTICES.

Member list: a group room's window has a button titled `대화상대 N명` (description `N`). Pressing it opens an
AXPopover under the button, holding one table, one row per member: a cell with the name as its first static text and
badge images described `badge me` (you), `badge openchat king` (owner: 방장, 팀장) or `badge openchat staff` (부방장).
1:1 rooms and your own chat have no such button.

Folders: above the chat list sits an AXList titled `채팅방 폴더` whose section holds one group per folder, labelled
`<name> 폴더` or `<name> 폴더, 새로운 메시지 N개`. Its AXSelectedChildren is settable: setting it switches the folder,
and the chat-list table reloads in place."""
import re
import sys

from ..errors import KakaoError
from .ax import AXFailure
from .macos import (MAX_DEPTH, OWN_CHAT_PREFIX, SKIP_ROLES, UNREAD_RE, _get, _kids, _node, _quiet, _scan, _str, _walk,
                    channel_row)

MEMBER_TITLE_RE = re.compile(r"대화상대 (\d+)명")
BADGE_SELF, BADGE_OWNER, BADGE_STAFF = "badge me", "badge openchat king", "badge openchat staff"
MEMBER_LIMIT, MEMBER_BUDGET_S = 3000, 60.0
PRESS_WAITS_S = (0.7, 0.7, 1.5)  # KakaoTalk ignores a press for about 0.5 s after the list closed
# After giving up, keep looking this long (every LATE_LOOK_S) and close any list that turns up: a slow press can
# open it well after the last wait, and on a room whose window was already open nothing else would close it.
LATE_LOOK_S, LATE_WATCH_S = 0.25, 3.0
CLOSE_WAIT_S, CLOSE_RETRY_S = 1.0, 0.5
FOLDER_BAR, FOLDER_SUFFIX, FOLDER_UNREAD = "채팅방 폴더", " 폴더", ", 새로운 메시지 "
UNREAD_FOLDER = "안읽음"
SWITCH_WAIT_S, RESTORE_WAIT_S, SETTLE_S, SIGNATURE_ROWS = 2.0, 3.0, 0.1, 8
ROOM_ROWS_MAX = 300
MUTED_FLAG, PINNED_FLAG = "알림 끄기", "핀 설정됨"
# A chat-list title starts with the room's kind; the chat window's title does not.
KIND_PREFIXES = ((OWN_CHAT_PREFIX, "self"), ("오픈채팅, ", "open"), ("팀채팅, ", "team"))
CLOCK_RE = re.compile(r"(?:(?:오전|오후) )?\d{1,2}:\d{2}")
DATE_RE = re.compile(r"\d{1,2}월 \d{1,2}일|\d{4}\. ?\d{1,2}\. ?\d{1,2}\.?|어제")


# --- pure parsing ---

def parse_member_button(title, description):
    """The member count of a `대화상대 N명` button whose description is the same N, else None."""
    m = MEMBER_TITLE_RE.fullmatch(title or "")
    if not m or (description or "") != m[1]:
        return None
    return int(m[1])


def member_role(badges):
    """owner (방장, 팀장), staff (부방장) or None, from a member row's badge descriptions."""
    if BADGE_OWNER in badges:
        return "owner"
    if BADGE_STAFF in badges:
        return "staff"
    return None


def member_item(name, badges):
    return {"name": name, "isSelf": BADGE_SELF in badges, "role": member_role(badges)}


def parse_folder_label(text):
    """(name, unread) from a folder tab label, or None for anything else (the folder-management button). unread
    is 0 without the suffix, None when the suffix is there but not a count. The suffix is split off from the right,
    so a folder name may hold ", "."""
    if not isinstance(text, str):
        return None
    head, unread = text, 0
    at = text.rfind(FOLDER_UNREAD)
    if at >= 0:
        head, rest = text[:at], text[at + len(FOLDER_UNREAD):]
        unread = int(rest[:-1]) if rest.endswith("개") and rest[:-1].isdigit() else None
    if not head.endswith(FOLDER_SUFFIX) or not head[:-len(FOLDER_SUFFIX)]:
        return None
    return head[:-len(FOLDER_SUFFIX)], unread


def split_kind(shown):
    """(window title, kind) of a chat-list title: `나와의 채팅, 이름` -> (이름, self). kind is None for a plain title."""
    for prefix, kind in KIND_PREFIXES:
        if shown.startswith(prefix) and shown[len(prefix):]:
            return shown[len(prefix):], kind
    return shown, None


def _looks_like_time(text):
    return bool(CLOCK_RE.fullmatch(text) or DATE_RE.fullmatch(text))


def row_facts(labels):
    """What a chat-list row shows after its title: `안읽음 N`, `N명`, `<time>[, 알림 끄기][, 핀 설정됨]`. A value the
    labels do not show readably is None, never a guess: unread is 0 only when no unread label is shown at all, and
    muted and pinned are known only once the time label was recognised."""
    out = {"unread": 0, "memberCount": None, "time": None, "muted": None, "pinned": None}
    for label in labels:
        label = (label or "").strip()
        if label.startswith("안읽음"):
            n = UNREAD_RE.fullmatch(label)
            out["unread"] = int(n[1]) if n else None
            continue
        if label.endswith("명") and label[:-1].replace(",", "").isdigit():
            out["memberCount"] = int(label[:-1].replace(",", ""))
            continue
        first, *flags = label.split(", ")
        if all(f in (MUTED_FLAG, PINNED_FLAG) for f in flags) and (_looks_like_time(first) or flags):
            out.update(time=first, muted=MUTED_FLAG in flags, pinned=PINNED_FLAG in flags)
    return out


def room_entry(texts):
    """A chat-list row from its cell's static texts, title first; None for a row with no title (not built yet)."""
    if not texts or not texts[0]:
        return None
    title, kind = split_kind(texts[0])
    facts = row_facts(texts[1:])
    # A group room named like your own chat shows a member count; your own chat never does.
    if kind == "self" and facts["memberCount"] is not None:
        title, kind = texts[0], None
    return {"title": title, "shown": texts[0], "kind": kind, **facts}


def members_result(member_count, items, stop, skipped, table_rows, was_open, closed):
    complete = stop == "complete" and skipped == 0 and len(items) == member_count
    return {"memberCount": member_count, "members": items, "complete": complete, "stopReason": stop,
            "skippedRows": skipped, "tableRows": table_rows, "listWasOpen": was_open, "listClosed": closed}


# --- members, on the chat window ---

def _popover(button):
    return next((k for k in _kids(button) if _str(k, "AXRole") == "AXPopover"), None)


def _member_button(window):
    found = [(b, n) for name, buttons in _scan(window)["buttons"].items() for b in buttons
             if (n := parse_member_button(_str(b, "AXTitle"), _str(b, "AXDescription"))) is not None]
    if not found:
        raise KakaoError("member_list_unavailable", "this room has no member list (1:1 rooms and your own chat "
                         "have none)")
    if len(found) > 1:
        raise KakaoError("member_list_unavailable", "several member buttons; nothing was pressed")
    return found[0]


def _open_popover(mac, button):
    """Press the button until its popover shows. The button toggles, so before every press look again whether an
    earlier slow press opened it meanwhile."""
    for wait in PRESS_WAITS_S:
        found = _popover(button)
        if found is not None:
            return found
        _quiet(button.perform, "AXPress")
        deadline = mac.clock() + wait
        while mac.clock() < deadline:
            mac.sleep(0.05)
            found = _popover(button)
            if found is not None:
                return found
    # A press that opened it just now, or later still, is closed again. Every list seen is cancelled (never a press:
    # the button toggles), and the look goes on to the end in case a later press opens another.
    deadline = mac.clock() + LATE_WATCH_S
    while True:
        late = _quiet(_popover, button)
        if late is not None:
            _quiet(late.perform, "AXCancel")
        if mac.clock() >= deadline:
            break
        mac.sleep(LATE_LOOK_S)
    raise KakaoError("member_list_not_observed", "the member list did not open; nothing else was done")


def _member_rows(mac, popover, limit):
    tables = [el for el in _walk(popover, 0, 8) if _str(el, "AXRole") == "AXTable"]
    if len(tables) != 1:
        raise KakaoError("member_list_unavailable", f"expected one member table, found {len(tables)}")
    rows = [r for r in _kids(tables[0]) if _str(r, "AXRole") == "AXRow"]
    items, skipped, start = [], 0, mac.clock()
    for pos, row in enumerate(rows):
        if mac.clock() - start > MEMBER_BUDGET_S:
            return items, "time_limit", skipped, len(rows)
        last = pos + 1 == len(rows)
        cells = [c for c in _kids(row) if _str(c, "AXRole") == "AXCell"]
        name, badges = None, []
        for k in _kids(cells[0]) if len(cells) == 1 else []:
            role = _str(k, "AXRole")
            if role == "AXStaticText" and name is None:
                name = _str(k, "AXValue")
            elif role == "AXImage" and _str(k, "AXDescription"):
                badges.append(_str(k, "AXDescription"))
        if not name:
            skipped += not last  # the table ends with an empty spacer row
            continue
        items.append(member_item(name, badges))
        if len(items) >= limit:
            return items, "complete" if pos + 2 >= len(rows) else "limit", skipped, len(rows)
    return items, "complete", skipped, len(rows)


def members(mac, window, limit=MEMBER_LIMIT):
    """Read the room's member list: press 대화상대 N명, read the popover's rows, close it with AXCancel on the
    popover. A list that was already open is read and left open. The popover's search field is never touched."""
    button, count = _member_button(window)
    already = _popover(button)
    popover = already if already is not None else _open_popover(mac, button)
    closed = False
    try:
        items, stop, skipped, table_rows = _member_rows(mac, popover, limit)
    finally:
        if already is None:
            _quiet(popover.perform, "AXCancel")
            deadline = mac.clock() + CLOSE_WAIT_S
            retry = mac.clock() + CLOSE_RETRY_S
            while True:
                try:
                    still = _popover(button)
                except AXFailure:
                    still = popover
                closed = still is None
                if closed or mac.clock() >= deadline:
                    break
                if mac.clock() >= retry:  # a cancel the list missed is sent again, to the list showing now
                    _quiet(still.perform, "AXCancel")
                    retry = mac.clock() + CLOSE_RETRY_S
                mac.sleep(0.05)
    return members_result(count, items, stop, skipped, table_rows, already is not None, closed)


# --- folders, on the main window ---

def search_fields(main):
    """The text fields of the main window outside the chat list: the room search, once it was shown."""
    stack = [(0, main)]
    while stack:
        depth, el = stack.pop()
        role = _str(el, "AXRole")
        if role in ("AXTextField", "AXSearchField"):
            yield el
        if depth < MAX_DEPTH and role not in SKIP_ROLES and role != "AXTable":
            stack.extend((depth + 1, k) for k in _kids(el))


def search_active(main):
    """True when a room search is typed in the main window: the list then shows search results, not a folder."""
    return any(_str(el, "AXValue") for el in search_fields(main))


def folder_bar(main):
    """(bar, [{"name", "unread", "group"}], selected index or None)."""
    bars, stack = [], [(0, main)]
    while stack:
        depth, el = stack.pop()
        role, kids, title = _node(el, "AXTitle")
        if role == "AXList" and title == FOLDER_BAR:
            bars.append(el)
        if depth < MAX_DEPTH and role != "AXTable":  # the chat list's 200 rows take 17 s and hold no folder
            stack.extend((depth + 1, k) for k in kids)
    if len(bars) != 1:
        raise KakaoError("folders_unavailable", f"expected one folder bar, found {len(bars)}")
    groups = []
    for k in _kids(bars[0]):
        groups.extend(_kids(k) if _str(k, "AXRole") == "AXList" else [k])
    folders = []
    for g in groups:
        label = next((_str(t, "AXValue") for t in _kids(g) if _str(t, "AXRole") == "AXStaticText"), None)
        parsed = parse_folder_label(label)
        if parsed:
            folders.append({"name": parsed[0], "unread": parsed[1], "group": g})
    if not folders:
        raise KakaoError("folders_unavailable", "the folder bar shows no folders")
    selected = _get(bars[0], "AXSelectedChildren") or []
    index = next((i for i, f in enumerate(folders) if len(selected) == 1 and f["group"] == selected[0]), None)
    return bars[0], folders, index


def list_folders(mac):
    main = mac.chat_list_window()
    if search_active(main):
        raise KakaoError("room_search_active", "a room search is typed in KakaoTalk; clear it first")
    _, folders, index = folder_bar(main)
    return {"folders": [{"name": f["name"], "unread": f["unread"], "selected": i == index}
                        for i, f in enumerate(folders)],
            "selected": folders[index]["name"] if index is not None else None}


def _texts(row):
    cells = [below for role, below in map(_node, _kids(row)) if role == "AXCell"]
    return [t for t in (v if isinstance(v, str) else None for role, _, v in (_node(k, "AXValue") for k in cells[0])
                        if role == "AXStaticText")
            if t is not None] if cells else []


def _rows(table):
    return [r for r in _kids(table) if _str(r, "AXRole") == "AXRow"]


def signature(table):
    """What the chat list shows, cheaply: its row count and the first rows' titles."""
    rows = _rows(table)
    return len(rows), [(_texts(r) or [None])[0] for r in rows[:SIGNATURE_ROWS]]


def read_rooms(table, limit, unread_only=False):
    """Rows of the chat list as room entries, at most limit; rows not built yet are counted in other_rows. A row
    channel_row() calls a channel is counted in channels, not listed (it cannot tell yet: channelsDetected)."""
    rooms, other, channels, detected = [], 0, 0, False
    for row in _rows(table):
        texts = _texts(row)
        entry = room_entry(texts)
        if entry is None:
            other += 1
            continue
        if not unread_only or entry["unread"] != 0:
            kind = channel_row(texts)
            detected = detected or kind is not None
            if kind is True:
                channels += 1
            else:
                rooms.append(entry)
    return {"rooms": rooms[:limit], "other_rows": other, "more": len(rooms) > limit, "channels": channels,
            "channelsDetected": detected}


def unread_rooms(mac, limit):
    """MacOS.unread_rooms through the 안읽음 folder: a few rows instead of the whole list, and not only the newest
    LIST_MAX rooms. None when the folder cannot be read and the previous one shows (again), or its label counts unread
    messages but no row was read (its rows came late): the caller scans the list."""
    try:
        out = in_folder(mac, UNREAD_FOLDER, sys.maxsize, unread_only=True)
    except KakaoError as e:
        if e.code == "folder_not_restored":
            raise
        return None
    if out["folder"]["unread"] and not (out["rooms"] or out["channels"] or out["other_rows"]):
        return None
    rooms = [{"title": r["shown"], "row": i, "unread": r["unread"]} for i, r in enumerate(out["rooms"])]
    return {"rooms": rooms[:limit], "left_out": len(rooms[limit:]), "channels": out["channels"],
            "other_rows": out["other_rows"], "unnamed": 0, "filter_reset": out["folderRestored"],
            "channelsDetected": out["channelsDetected"]}


def _scroll_bar(table):
    area = _get(table, "AXParent")
    if area is None or not hasattr(area, "attr"):
        return None
    bars = [k for k in _kids(area) if _str(k, "AXRole") == "AXScrollBar"]
    vertical = [b for b in bars if _str(b, "AXOrientation") == "AXVerticalOrientation"] or bars
    return vertical[0] if len(vertical) == 1 else None


def _select(mac, bar, group, table, before, wait):
    """Select the folder's group and wait until the selection shows it and the chat list has reloaded (its
    signature differs from before, then holds still for a moment). A reload never seen raises, so a read never
    reports the previous folder's rooms under the new folder's name."""
    try:
        bar.set("AXSelectedChildren", [group])
    except AXFailure as e:
        raise KakaoError("folder_select_failed", f"KakaoTalk refused the folder switch ({e})") from e
    deadline = mac.clock() + wait

    def shows():
        sel = _get(bar, "AXSelectedChildren") or []
        return len(sel) == 1 and sel[0] == group
    while not shows():
        if mac.clock() >= deadline:
            raise KakaoError("folder_select_not_observed", "KakaoTalk did not select this folder (live, the "
                             "ChatGPT folder leaves the selection empty: it is not a plain room folder)")
        mac.sleep(0.03)
    current = signature(table)
    while current == before:
        if mac.clock() >= deadline:
            raise KakaoError("folder_reload_not_observed", "the chat list did not visibly reload after the switch")
        mac.sleep(0.04)
        current = signature(table)
    while True:
        mac.sleep(SETTLE_S)
        after = signature(table)
        if after == current:
            return
        if mac.clock() >= deadline:
            raise KakaoError("folder_reload_not_observed", "the chat list kept changing after the switch")
        current = after


def in_folder(mac, folder, limit, unread_only=False):
    """Switch the chat list to folder, read its rows, and switch back to the folder that was showing, restoring its
    scroll position. Once a switch was tried the restore always runs, and its result is reported: folderRestored
    in the result, or in the message of an error raised on the way."""
    main = mac.chat_list_window()
    if search_active(main):
        raise KakaoError("room_search_active", "a room search is typed in KakaoTalk; clear it first. Nothing changed")
    bar, folders, original = folder_bar(main)
    target = [i for i, f in enumerate(folders) if f["name"] == folder]
    if not target:
        raise KakaoError("folder_not_found", f"folders: {[f['name'] for f in folders]}")
    if len(target) > 1:
        raise KakaoError("folder_ambiguous", "several folders have this name; nothing changed")
    if original is None:
        raise KakaoError("folder_selection_unknown", "the folder showing now cannot be told, so it could not be "
                         "restored; nothing changed")
    target = target[0]
    table = mac.chat_list_table(main)
    changed = target != original
    scroll = _scroll_bar(table)
    position = _get(scroll, "AXValue") if scroll is not None else None
    restored, error = None, None
    try:
        if changed:
            _select(mac, bar, folders[target]["group"], table, signature(table), SWITCH_WAIT_S)
        out = read_rooms(table, limit, unread_only)
    except BaseException as e:  # noqa: BLE001 - every failure after a switch, Ctrl+C too, goes through the restore
        error = e
    if changed:
        restored = _restore(mac, bar, folders[original]["group"], table, scroll, position)
    if error is not None and not isinstance(error, Exception):
        raise error
    picked = folders[target]
    if changed and not restored:
        why = f" ({error})" if error is not None else ""
        raise KakaoError("folder_not_restored", f"KakaoTalk may still show the {picked['name']} folder; switch back "
                         f"by hand before trusting the chat list{why}") from error
    if isinstance(error, KakaoError):
        detail = str(error)[len(error.code) + 2:]
        if changed:
            detail = f"{detail}; the folder was switched back" if detail else "the folder was switched back"
        raise KakaoError(error.code, detail) from error
    if error is not None:
        note = "; the folder was switched back" if changed else ""
        raise KakaoError("control_not_found", f"the chat list did not answer ({error}){note}") from error
    return {"folder": {"name": picked["name"], "unread": picked["unread"]}, "folderChanged": changed,
            "folderRestored": restored, **out}


def _restore(mac, bar, group, table, scroll, position):
    """Select the previous folder again; True once the selection shows it. Nothing but the selection decides the
    result: reading the list (for the reload wait) or the scroll bar may fail without making it False."""
    before = _quiet(signature, table)
    _quiet(bar.set, "AXSelectedChildren", [group])
    deadline, back = mac.clock() + RESTORE_WAIT_S, False
    while True:
        try:
            sel = _get(bar, "AXSelectedChildren") or []
            back = len(sel) == 1 and sel[0] == group
        except Exception:  # noqa: BLE001 - an unreadable selection is not a restored one
            back = False
        if back or mac.clock() >= deadline:
            break
        mac.sleep(0.03)
    if not back:
        return False
    # Best effort: let the list reload before the scroll position is set, or the reload would reset it.
    while before is not None and mac.clock() < deadline and _quiet(signature, table) in (before, None):
        mac.sleep(0.04)
    mac.sleep(SETTLE_S)
    if isinstance(position, (int, float)):
        bar_now = _quiet(_scroll_bar, table) or scroll
        if bar_now is not None:
            _quiet(bar_now.set, "AXValue", float(position))
    return True
