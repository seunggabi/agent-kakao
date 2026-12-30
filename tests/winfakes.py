"""A fake Windows desktop for tests/windows_check.py, so backends/windows.py runs on any OS without a real KakaoTalk.

World stands in for user32 and kernel32 over a small window tree (KakaoTalk's main window, chat windows, dialogs),
a clipboard, a keyboard and a screen painted from rectangles. It answers the way KakaoTalk does as far as the backend
can tell: a double-click on a chat-list row opens that room, Ctrl+A/Ctrl+C on a chat copies its transcript, a right
click on a row or an own bubble shows a menu drawn in pixels, and so on. Everything it did is in world.log.
"""
import contextlib
import ctypes
import pathlib
import types

import fakes  # noqa: F401  (tripwires and the temp HOME, before agent_kakao)
from agent_kakao import ui
from agent_kakao.backends import windows
from agent_kakao.backends.windows import CHAT_CLASS, EDIT_CLASS, LIST_CLASS

REAL_WINDOW_CAPTURE = ui.window_capture  # make() swaps it for the world's

WHITE, DESK, BORDER, INK = (255, 255, 255), (170, 170, 170), (160, 160, 160), (30, 30, 30)  # BGR
CHAT_BG, YELLOW, CHIP, CHIP_ON = (186, 206, 224), (0, 229, 254), (235, 235, 235), (25, 25, 25)
BADGE, RED, PHOTO, LINE = (40, 80, 230), (40, 40, 230), (90, 140, 60), (200, 200, 200)
VK_CONTROL, VK_RETURN, VK_ESCAPE, VK_TAB, VK_END = 0x11, 0x0D, 0x1B, 0x09, 0x23
MAIN = (100, 100, 500, 800)
CHAT = (600, 100, 1000, 800)
CHIPS = [(88, 140), (150, 230), (240, 300), (310, 370)]  # 전체, 안읽음, 친구, 채널: x in main-window pixels
FOLDER = {0: lambda r: True, 1: lambda r: r.unread > 0, 2: lambda r: r.kind != "channel",
          3: lambda r: r.kind in ("channel", "favourite")}
# Chat-list menus: item names per group, as KakaoTalk draws them.
LIST_ITEMS = {
    "chat": [["open"], ["rename", "pin"], ["mute", "read", "notify"], ["block", "hide"]],
    "channel": [["open"], ["pin"], ["mute", "read", "notify"], ["block", "leave"]],
    "open": [["open"], ["rename", "pin", "x"], ["mute", "read", "notify"], ["leave"]],
    "favourite": [["open"], ["pin", "x"], ["mute", "read", "notify"], ["block", "leave"]],
    "odd": [["open"], ["a", "b", "c", "d"]],
}


class Fn:
    """A DLL function: callable, and takes argtypes/restype like a ctypes one."""

    def __init__(self, f):
        self.f = f

    def __call__(self, *args):
        return self.f(*args)


class DLL:
    def __init__(self, impl):
        self.__dict__["_impl"], self.__dict__["_fns"] = impl, {}

    def __getattr__(self, name):
        fns = self.__dict__["_fns"]
        if name not in fns:
            fns[name] = Fn(getattr(self.__dict__["_impl"], name))
        return fns[name]


class Wnd:
    def __init__(self, world, cls, title="", parent=None, rect=(0, 0, 0, 0), ctrl=0, owner=None, visible=True,
                 text="", pid=4242, thread=100):
        world.next += 1
        self.h, self.cls, self.title, self.parent, self.rect = world.next, cls, title, parent, rect
        self.ctrl, self.owner, self.visible, self.text, self.pid, self.thread = ctrl, owner, visible, text, pid, thread
        self.alive, self.kids, self.room, self.selected_all, self.iconic = True, [], None, False, False
        world.wins[self.h] = self
        (parent.kids if parent else world.top).append(self)

    def find(self, cls):
        return next(k for k in self.kids if k.cls == cls)


class Room:
    def __init__(self, title, kind="chat", unread=0, lines=None, own=None, bottom="own", full=None, name=None,
                 newest="2026년 11월 29일 일요일"):
        self.title, self.kind, self.unread, self.bottom, self.full = title, kind, unread, bottom, full
        self.name = title if name is None else name  # what the rename dialog shows
        self.lines = lines if lines is not None else [newest, f"[상대] [오후 2:01] {title} 안녕"]
        self.own = own if own is not None else ["첫 메시지", "마지막 메시지"]
        self.older, self.edit_ok, self.everyone, self.scrolled_up = [], True, True, False
        self.flags, self.window = set(), None


class World:
    def __init__(self, rooms=(), main_title="카카오톡", edit_class=EDIT_CLASS):
        self.edit_class = edit_class  # KakaoTalk 26.11: "Edit" instead of RICHEDIT50W
        self.next, self.wins, self.top, self.log = 1000, {}, [], []
        self.rooms = list(rooms)
        self.fg = self.focus = None
        self.refuse_fg = self.locked = self.chip_scrolls = False
        self.kb, self.ctrl = bytearray(256), False
        self.clip, self.clip_other, self.clip_busy, self.alloc_fails, self.allocs = None, False, 0, False, {}
        self.menu = self.submenu = None
        self.chip, self.query, self.symbol_search, self.at_end = 0, "", True, False
        self.selection = self.pending_delete = None
        self.photo_clicks, self.picker_error, self.reject_file, self.dialog_size = 0, False, False, (300, 300)
        self.leave_dialog_size, self.no_viewer, self.viewer_body, self.no_menu = (280, 180), False, True, False
        self.copy_lines = None  # override what Ctrl+C copies
        self.no_save_dialog = self.odd_save_dialog = self.export_stalls = False  # KakaoTalk's own save (Ctrl+S)
        self.export_encoding = "utf-8"
        self.hung = None
        self.save_folder, self.save_deaf = None, False  # where the save dialog opens; whether it ignores a new name
        self.exe = "C:\\Program Files (x86)\\Kakao\\KakaoTalk\\KakaoTalk.exe"
        self.other = Wnd(self, "Notepad", "메모장", rect=(0, 0, 50, 50), pid=1, thread=200)  # the person's own app
        self.fg = self.other.h
        if main_title:
            self.main = Wnd(self, CHAT_CLASS, main_title, rect=MAIN)
            self.panel = Wnd(self, "EVA_Window", parent=self.main, ctrl=1150, visible=False, rect=MAIN)
            self.search = Wnd(self, "Edit", parent=self.panel, ctrl=100, visible=False, rect=(110, 200, 490, 225))
            self.list = Wnd(self, LIST_CLASS, parent=self.panel, ctrl=1003, rect=(100, 280, 500, 800))

    # --- user32 ---
    def EnumWindows(self, cb, lp):
        for wnd in list(self.top):
            if wnd.alive and not cb(wnd.h, lp):
                break
        return True

    def EnumChildWindows(self, parent, cb, lp):
        def walk(wnd):
            for kid in list(wnd.kids):
                if kid.alive:
                    cb(kid.h, lp)
                    walk(kid)
        walk(self.wins[parent])
        return True

    def GetClassNameW(self, h, buf, size):
        buf.value = self.wins[h].cls[:size - 1]
        return len(buf.value)

    def GetWindowTextW(self, h, buf, size):
        buf.value = self.wins[h].title[:size - 1]
        return len(buf.value)

    def IsWindowVisible(self, h):
        wnd = self.wins.get(h)
        while wnd:
            if not (wnd.alive and wnd.visible):
                return False
            wnd = wnd.parent
        return h in self.wins

    def IsWindow(self, h):
        return h in self.wins and self.wins[h].alive

    def GetWindowRect(self, h, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = self.wins[h].rect if h in self.wins else (0, 0, 0, 0)
        return True

    def GetClientRect(self, h, ref):
        left, top, right, bottom = self.wins[h].rect
        r = ref._obj
        r.left, r.top, r.right, r.bottom = 0, 0, right - left, bottom - top
        return True

    def FindWindowW(self, cls, title):
        return next((wnd.h for wnd in self.top if wnd.alive and wnd.cls == cls and wnd.title == title), None)

    def GetParent(self, h):
        return self.wins[h].parent.h

    def GetDlgCtrlID(self, h):
        return self.wins[h].ctrl

    def ShowWindow(self, h, cmd):
        self.log.append(("show", h, cmd))
        if cmd == 9:
            self.wins[h].iconic = False
        return True

    def IsIconic(self, h):
        return self.wins[h].iconic

    def GetForegroundWindow(self):
        return self.fg

    def SetForegroundWindow(self, h):
        if self.refuse_fg and h != self.other.h:
            return False
        self.fg = h
        return True

    def SetFocus(self, h):
        self.focus = h
        return h

    def GetFocus(self):
        return self.focus

    def GetWindowThreadProcessId(self, h, ref):
        wnd = self.wins[h]
        if ref is not None:
            ref._obj.value = wnd.pid
        return wnd.thread

    def AttachThreadInput(self, me, other, attach):
        self.log.append(("attach", other, bool(attach)))
        return True

    def GetKeyboardState(self, state):
        ctypes.memmove(state, bytes(self.kb), 256)
        return True

    def SetKeyboardState(self, state):
        self.kb = bytearray(bytes(state))
        return True

    def keybd_event(self, vk, scan, flags, extra):
        if vk == VK_CONTROL:
            self.ctrl = not flags & 2
        elif not flags & 2:
            self.key(vk, self.ctrl)

    def PostMessageW(self, h, msg, wp, lp):
        return self.message(h, msg, wp, lp)

    def SendMessageTimeoutW(self, h, msg, wp, lp, flags, ms, result):
        if self.hung is True or msg in (self.hung or ()):  # True: nothing is answered; else these messages are not
            return 0
        result._obj.value = int(self.message(h, msg, wp, lp) or 0)
        return 1

    def OpenClipboard(self, h):
        if self.clip_busy:
            self.clip_busy -= 1
            return False
        return True

    def CloseClipboard(self):
        return True

    def EmptyClipboard(self):
        self.clip, self.clip_other = None, False
        return True

    def IsClipboardFormatAvailable(self, fmt):
        return fmt == 13 and self.clip is not None

    def CountClipboardFormats(self):
        return (self.clip is not None) + self.clip_other

    def GetClipboardData(self, fmt):
        if self.clip is None:
            return None
        return self._alloc(ctypes.create_unicode_buffer(self.clip))

    def SetClipboardData(self, fmt, handle):
        self.clip = bytes(self.allocs[handle]).decode("utf-16-le").split("\0")[0]
        self.log.append(("clip", self.clip))
        return handle

    def OpenInputDesktop(self, flags, inherit, access):
        return None if self.locked else 77

    def CloseDesktop(self, h):
        return True

    def ScreenToClient(self, h, ref):
        point = ref._obj
        point.x, point.y = point.x - self.wins[h].rect[0], point.y - self.wins[h].rect[1]
        return True

    def GetWindow(self, h, cmd):
        owner = self.wins[h].owner
        return owner.h if cmd == 4 and owner else None

    # --- kernel32 ---
    def GetCurrentThreadId(self):
        return 1

    def _alloc(self, buf):
        self.next += 1
        self.allocs[self.next] = buf
        return self.next

    def GlobalAlloc(self, flags, n):
        return None if self.alloc_fails else self._alloc(ctypes.create_string_buffer(n))

    def GlobalLock(self, h):
        return ctypes.addressof(self.allocs[h]) if h in self.allocs else None

    def GlobalUnlock(self, h):
        return True

    def OpenProcess(self, access, inherit, pid):
        return 55 if pid == 4242 else None

    def QueryFullProcessImageNameW(self, process, flags, buf, size):
        buf.value = self.exe
        return bool(self.exe)

    def CloseHandle(self, h):
        return True

    # --- what KakaoTalk does ---
    def window_of(self, h):
        wnd = self.wins[h]
        while wnd.parent:
            wnd = wnd.parent
        return wnd

    def chat_window(self, room):
        chat = Wnd(self, CHAT_CLASS, room.title, rect=CHAT)
        Wnd(self, self.edit_class, parent=chat, rect=(600, 650, 1000, 800))
        Wnd(self, LIST_CLASS, parent=chat, rect=(600, 160, 1000, 650))
        chat.room, room.window = room, chat
        return chat

    def open(self, room):
        if room.window and room.window.alive:
            self.fg = room.window.h
            return room.window
        chat = self.chat_window(room)
        self.fg = chat.h
        room.unread = 0
        self.log.append(("opened", room.title))
        return chat

    def close(self, wnd):
        wnd.alive = False
        if self.fg == wnd.h:
            self.fg = self.main.h if wnd.owner or wnd.room else None
        self.log.append(("closed", wnd.title or wnd.cls))

    def visible_rooms(self):
        def found(r):
            return all(word in r.title for word in self.query.split()) and (self.symbol_search or not any(not c.isalnum() and not c.isspace()
                                                                              for c in self.query))
        return [r for r in self.rooms if FOLDER[self.chip](r) and found(r)]

    def row_at(self, y):
        """The room whose row holds client y: rows fill from the top, or end at the bottom once End scrolled a long
        list there."""
        rows = self.visible_rooms()
        n = len(rows)
        centres = [484 - 72 * (n - 1 - i) if self.at_end and n > 7 else 36 + 72 * i for i in range(n)]
        return next((r for r, c in zip(rows, centres) if abs(y - c) < 30 and 0 <= c < 520), None)

    def message(self, h, msg, wp, lp):
        wnd = self.wins[h]
        if msg in (0x0200, 0x0201, 0x0202, 0x0204, 0x0205):  # a posted mouse message: logged only
            self.log.append(("mouse", h, msg, lp & 0xFFFF, lp >> 16))
            return 0
        if msg == 0x000C:  # WM_SETTEXT: KakaoTalk does not take it as typing, so a posted Enter does not send it
            wnd.text, wnd.typed = ctypes.wstring_at(lp), False
            return True
        if msg == 0x00C2 and wnd.cls == self.edit_class:  # EM_REPLACESEL into an empty input box: taken as typing
            wnd.text, wnd.typed = wnd.text + ctypes.wstring_at(lp), True
            return 0
        if msg == 0x00C2:  # into a dialog's box with everything selected: the dialog hears of it, unlike WM_SETTEXT
            wnd.text = wnd.heard = ctypes.wstring_at(lp)
            return 0
        if msg == 0x000E:  # WM_GETTEXTLENGTH
            return len(wnd.text)
        if msg == 0x000D:  # WM_GETTEXT
            src = ctypes.create_unicode_buffer(wnd.text[:wp - 1])
            ctypes.memmove(lp, src, ctypes.sizeof(src))
            return len(src.value)
        if msg == 0x0010:  # WM_CLOSE
            self.close(wnd)
            return 0
        if msg == 0x0111:  # WM_COMMAND
            if wnd.cls == "#32770" and wp == 2:
                self.close(wnd)
            elif wp >> 16 == 0x0300:
                self.query, self.at_end = self.wins[lp].text, False
            return 0
        if msg == 0x0203 and wnd is getattr(self, "list", None):  # a double-click on the chat list
            room = self.row_at(lp >> 16)
            if room:
                self.open(room)
            return 0
        if msg == 0x020A:  # mouse wheel up: older messages load
            room = self.window_of(h).room
            if room and room.older:
                room.lines[:0] = room.older[-30:]
                del room.older[-30:]
            return 0
        if msg == 0x00F5:  # BM_CLICK on the picker's open button, or the save dialog's save button
            dialog = self.window_of(h)
            (self.save_click if dialog.title == "다른 이름으로 저장" else self.picker_open)(dialog)
            return 0
        if msg == 0x0100:  # WM_KEYDOWN
            self.posted_key(wnd, wp)
        return 0

    def posted_key(self, wnd, key):
        ctrl = bool(self.kb[VK_CONTROL] & 0x80)
        self.log.append(("posted", wnd.h, key))
        if key == VK_RETURN and wnd.cls == self.edit_class and getattr(wnd, "typed", False) and wnd.text:
            text = wnd.text.replace("\r\n", "\n").replace("\r", "\n")
            room = self.window_of(wnd.h).room
            room.own.append(text)
            room.lines.append(f"[나] [오후 2:02] {text}")
            self.log.append(("sent", text))
            wnd.text, wnd.typed = "", False
        elif key == VK_END:
            self.log.append(("end", wnd.h))
            self.at_end = wnd is getattr(self, "list", None)
        elif ctrl and key == ord("A"):
            wnd.selected_all = True
        elif ctrl and key == ord("C") and wnd.selected_all:
            if wnd.cls == "EVA_ChildWindow_Dblclk":
                self.clip = self.window_of(wnd.h).full
            else:
                room = self.window_of(wnd.h).room
                self.clip = "\r\n".join(self.copy_lines if self.copy_lines is not None else room.lines) or None

    def key(self, vk, ctrl):
        """A real key press: it goes to the focused control of the foreground window."""
        self.log.append(("key", vk, ctrl))
        front = self.wins.get(self.fg)
        focus = self.wins.get(self.focus)
        if ctrl and vk == VK_TAB and front is getattr(self, "main", None):
            self.panel.visible = True
        elif ctrl and vk == ord("F") and front is getattr(self, "main", None) and self.panel.visible:
            self.search.visible = True
        elif ctrl and vk == ord("A") and focus and focus.cls == self.edit_class:
            focus.selected_all = True
        elif ctrl and vk == ord("V") and focus and focus.cls == self.edit_class and self.window_of(focus.h) is front:
            paste = (self.clip or "").replace("\n", "\r\n")
            focus.text = paste if focus.selected_all else focus.text + paste
            focus.selected_all = False
        elif ctrl and vk == ord("T") and focus and focus.cls == self.edit_class:
            self.open_picker(self.window_of(focus.h))
        elif ctrl and vk == ord("S") and focus and focus.cls == self.edit_class and not self.no_save_dialog:
            self.open_save(self.window_of(focus.h))
        elif not ctrl:
            self.tap(vk)

    def tap(self, vk):
        """A key with no Ctrl: Enter, Escape, or a menu shortcut."""
        self.log.append(("tap", vk))
        front, focus = self.wins.get(self.fg), self.wins.get(self.focus)
        if vk == VK_ESCAPE:
            if self.menu:
                self.menu = self.submenu = None
            elif self.selection:
                self.selection = None
            elif front and front.room and front.room.flags & {"editing"}:
                front.room.flags.discard("editing")
                front.find(self.edit_class).text = ""
            return
        if vk == ord("R") and self.menu and self.menu["kind"] == "list":
            self.menu["room"].unread = 0
            self.menu["room"].flags.add("read")
            self.menu = None
            return
        if vk != VK_RETURN:
            return
        if front and getattr(front, "sending", None):
            self.log.append(("file_sent", front.sending))
            self.close(front)
        elif self.pending_delete and front and front.room:
            front.room.own.pop()
            self.log.append(("deleted", self.pending_delete))
            self.pending_delete = self.selection = None
        elif focus and focus.cls == self.edit_class and focus.text and self.window_of(focus.h) is front:
            room, text = front.room, focus.text.replace("\r\n", "\n")
            if "editing" in room.flags:
                room.own[-1] = text
                room.flags.discard("editing")
                self.log.append(("edited", text))
            else:
                room.own.append(text)
                room.lines.append(f"[나] [오후 2:02] {text}")
                self.log.append(("sent", text))
            focus.text = ""
            if getattr(self, "after_enter", None):
                self.after_enter()

    # --- the file picker and KakaoTalk's send dialog ---
    def open_picker(self, chat):
        picker = Wnd(self, "#32770", "열기", owner=chat, rect=(300, 200, 900, 600))
        Wnd(self, "Edit", parent=picker, ctrl=1148 if not getattr(self, "odd_picker", False) else 9)
        Wnd(self, "Button", parent=picker, ctrl=1)
        self.fg = picker.h

    def picker_open(self, picker):
        if self.picker_error:
            Wnd(self, "#32770", "오류", owner=picker, rect=(400, 300, 700, 450))
            return
        path = picker.find("Edit").text
        self.close(picker)
        w_, h_ = self.dialog_size
        dialog = Wnd(self, CHAT_CLASS, "", owner=picker.owner, rect=(650, 200, 650 + w_, 200 + h_))
        dialog.sending, dialog.reject = path, self.reject_file
        self.fg = dialog.h

    # --- KakaoTalk's own save of a chat (Ctrl+S): a save dialog, then a progress window that stays open ---
    def open_save(self, chat):
        dialog = Wnd(self, "#32770", "다른 이름으로 저장", owner=chat, rect=(300, 200, 900, 600))
        Wnd(self, "Edit", parent=dialog, ctrl=9 if self.odd_save_dialog else 1001, text=f"KakaoTalk_{chat.title}")
        Wnd(self, "ToolbarWindow32", parent=dialog, ctrl=1001, text=f"주소: {self.save_folder}" if self.save_folder else "")
        Wnd(self, "Button", parent=dialog, ctrl=1)
        self.fg = dialog.h

    def save_click(self, dialog):
        path, chat = None if self.save_deaf else getattr(dialog.find("Edit"), "heard", None), dialog.owner
        path = path or str(pathlib.Path(self.save_folder) / f"KakaoTalk_{chat.title}.txt")
        self.close(dialog)
        Wnd(self, CHAT_CLASS, "", owner=chat, rect=(650, 300, 950, 527))  # 대화 내보내기 ... 완료되었습니다. [확인]
        if not self.export_stalls:
            room = chat.room
            text = "\r\n".join([f"{room.title} 님과 카카오톡 대화", "저장한 날짜 : 2026-11-29 10:00:00", ""]
                                + room.older + room.lines)
            pathlib.Path(path).write_bytes(text.encode(self.export_encoding))
        self.log.append(("saved", path))

    # --- the mouse ---
    def click(self, x, y, right=False):
        self.log.append(("click", x, y, right))
        if self.submenu and self.inside(self.submenu["rect"], x, y) and not right:
            item = self.item_at(self.submenu, y)
            self.menu = self.submenu = None
            if item:
                self.selection = item
            return
        if self.menu and self.inside(self.menu["rect"], x, y) and not right:
            self.menu_click(self.item_at(self.menu, y))
            return
        self.menu = self.submenu = None
        main = getattr(self, "main", None)
        if main and main.alive and self.inside(self.list.rect, x, y) and right:
            room = self.row_at(y - self.list.rect[1])
            if room and not self.no_menu:
                kind = "odd" if "odd" in room.flags else room.kind
                self.menu = self.draw_menu("list", x, y, LIST_ITEMS[kind], room=room)
            return
        if main and main.alive and self.inside((MAIN[0], 235, MAIN[2], 265), x, y):
            rel = x - MAIN[0]
            index = next((i for i, (a, b) in enumerate(self.chips()) if a <= rel < b), None)
            if index is not None:
                self.chip, self.at_end = index, False
            return
        for wnd in reversed(self.top):
            if not (wnd.alive and self.inside(wnd.rect, x, y)):
                continue
            if wnd.room:
                return self.chat_click(wnd, x, y, right)
            if wnd.owner is main and not wnd.title and getattr(wnd, "leave_for", None):
                if x < (wnd.rect[0] + wnd.rect[2]) // 2 and y > wnd.rect[3] - 40:
                    self.rooms.remove(wnd.leave_for)
                    self.log.append(("left", wnd.leave_for.title))
                    self.close(wnd)
                return
            return

    def chat_click(self, chat, x, y, right):
        room = chat.room
        own, other, photo = self.bubbles(room)
        if self.selection:
            if self.inside((880, 740, 960, 770), x, y):
                self.pending_delete = self.selection
            else:
                self.log.append(("ticked_other", x, y))
            return
        if right and own and self.inside(own, x, y):
            items = ([["reply", "copy", "edit", "delete>"], ["share", "keep"]] if room.edit_ok
                     else [["reply", "copy"], ["delete>"], ["share", "keep"]])
            self.menu = self.draw_menu("bubble", x, y, items, room=room)
            return
        bottom = own if room.bottom == "own" else other
        if not right and room.full is not None and bottom and self.inside(bottom, x, y) and y > bottom[3] - 20:
            if not self.no_viewer:
                viewer = Wnd(self, CHAT_CLASS, "", rect=(650, 150, 950, 700))
                viewer.full = room.full
                Wnd(self, "EVA_ChildWindow_Dblclk" if self.viewer_body else "Static", parent=viewer)
            return
        if not right and photo and self.inside(photo, x, y):
            self.photo_clicks += 1
            if self.photo_clicks == 2 and not self.no_viewer:
                Wnd(self, CHAT_CLASS, "", rect=(200, 100, 260, 140))
                self.photo_clicks = 0

    def hover(self, x, y):
        if not (self.menu and self.menu["kind"] == "bubble" and self.inside(self.menu["rect"], x, y)):
            return
        item = self.item_at(self.menu, y)
        if item != "delete>" or getattr(self, "no_submenu", False):
            return
        top, bottom = next((a, b) for name, a, b in self.menu["items"] if name == item)
        mid = (top + bottom) // 2
        items = [["delete_me", "delete_everyone"]] if self.menu["room"].everyone else [["delete_me"]]
        self.submenu = self.draw_menu("sub", self.menu["rect"][2], mid - 13, items, widths={"delete_me": 70,
                                      "delete_everyone": 120}, step=24, pad=6, width=180, room=self.menu["room"])

    def menu_click(self, item):
        menu = self.menu
        self.menu = None
        room = menu["room"]
        self.log.append(("menu", item, room.title))
        if menu["kind"] == "bubble":
            chat = room.window
            if item == "edit":
                room.flags.add("editing")
                chat.find(self.edit_class).text = room.own[-1]
            elif item == "copy":
                self.clip = room.own[-1]
            return
        if item == "rename":
            dialog = Wnd(self, CHAT_CLASS, "", owner=self.main, rect=getattr(self, "rename_rect", (150, 300, 450, 500)))
            if not getattr(self, "no_name_box", False):
                Wnd(self, "Edit", parent=dialog, text=room.name)
            self.fg = dialog.h
        elif item == "leave":
            if getattr(self, "no_leave_dialog", False):
                return
            w_, h_ = self.leave_dialog_size
            dialog = Wnd(self, CHAT_CLASS, "", owner=self.main, rect=(200, 300, 200 + w_, 300 + h_))
            dialog.leave_for = room
            self.fg = dialog.h
        else:
            room.flags.add(item)

    # --- the screen ---
    @staticmethod
    def inside(rect, x, y):
        return rect[0] <= x < rect[2] and rect[1] <= y < rect[3]

    def item_at(self, menu, y):
        return next((name for name, a, b in menu["items"] if a - 6 <= y < b + 6), None)

    def draw_menu(self, kind, x, y, groups, room=None, widths=None, step=24, pad=10, width=150):
        """A bordered white box whose inside starts 2px right of and 2px below (x, y), one 10px text band per item,
        24px apart, 35px across a separator. The delete item has a chevron at its right edge."""
        left, top = x + 2, y + 2
        items, rects, t = [], [], top + pad
        for g, names in enumerate(groups):
            if g:
                t += 35 - step
            for name in names:
                tw = (widths or {}).get(name, 60 if kind == "list" and name == "leave" and room.kind == "favourite" else 30)
                rects.append(((left + 12, t, left + 12 + tw, t + 10), INK))
                if name.endswith(">"):
                    rects.append(((left + width - 12, t + 2, left + width - 9, t + 8), INK))
                items.append((name, t, t + 10))
                t += step
        bottom = t - step + 10 + pad
        box = [((left - 1, top - 1, left + width + 1, bottom + 1), BORDER), ((left, top, left + width, bottom), WHITE)]
        return {"kind": kind, "rect": (left, top, left + width, bottom), "items": items, "paint": box + rects,
                "room": room}

    def chips(self):
        return CHIPS + getattr(self, "extra_chips", [])

    def bubbles(self, room):
        """(own, other, photo) bubble rectangles on screen for the room's window."""
        own = (850, 560, 980, 600) if room.bottom in ("own", "scrolled") and room.own else None
        other = (620, 560, 760, 600) if room.bottom == "other" else None
        photo = (620, 480, 800, 620) if room.bottom == "photo" else None
        return own, other, photo

    def scene(self):
        paint = []
        main = getattr(self, "main", None)
        if main and main.alive:
            paint.append((MAIN, WHITE))
            for i, (a, b) in enumerate(self.chips()):
                on = i == self.chip and not self.chip_scrolls
                paint.append(((MAIN[0] + a, 235, MAIN[0] + b, 265), CHIP_ON if on else CHIP))
                if i == 1 and any(r.unread for r in self.rooms) and not getattr(self, "no_badge", False):
                    paint.append(((MAIN[0] + a + 60, 245, MAIN[0] + a + 70, 255), BADGE))
        for wnd in self.top:
            if not (wnd.alive and wnd.visible):
                continue
            if wnd.room:
                own, other, photo = self.bubbles(wnd.room)
                chrome = WHITE if getattr(self, "white_chrome", False) else LINE  # around the list
                paint += [(wnd.rect, chrome), ((600, 160, 1000, 650), CHAT_BG)]
                if len(wnd.room.own) > 1:
                    paint.append(((850, 300, 980, 330), YELLOW))
                paint += [(r, c) for r, c in ((own, YELLOW), (other, WHITE), (photo, PHOTO)) if r]
                if wnd.room.bottom == "scrolled":
                    paint.append(((620, 615, 760, 640), WHITE))
                if self.selection and not getattr(self, "no_button", False):
                    paint.append(((880, 740, 960, 770), YELLOW))
            elif wnd.cls == CHAT_CLASS and wnd.owner:
                l, t, r, b = wnd.rect
                paint.append((wnd.rect, WHITE))
                if getattr(wnd, "leave_for", None) and not getattr(self, "one_button", False):
                    paint.append((((l + r) // 2, b - 45, (l + r) // 2 + 1, b - 5), LINE))
                if getattr(wnd, "reject", False):
                    paint.append(((l + 20, t + 20, l + 40, t + 40), RED))
        for menu in (self.menu, self.submenu):
            if menu:
                paint += menu["paint"]
        return paint

    def grab(self, left, top, right, bottom, scale=1):
        width, height = right - left, bottom - top
        img = bytearray(bytes(DESK) + b"\xff") * (width * height)
        for (x0, y0, x1, y1), color in self.scene():
            x0, x1, y0, y1 = max(x0, left), min(x1, right), max(y0, top), min(y1, bottom)
            if x0 >= x1 or y0 >= y1:
                continue
            row = (bytes(color) + b"\xff") * (x1 - x0)
            for y in range(y0, y1):
                i = ((y - top) * width + x0 - left) * 4
                img[i:i + len(row)] = row
        return width, height, bytes(img)

    def window_capture(self, h):
        return self.grab(*self.wins[h].rect)


class Screen:
    """ui.Screen over the world: grabs its picture, sends clicks and keys to it, remembers the cursor."""

    def __init__(self, world):
        self.world, self.pos = world, (5, 5)

    def grab(self, left, top, right, bottom, scale=1):
        return self.world.grab(left, top, right, bottom)

    def cursor(self):
        return self.pos

    def move(self, x, y):
        self.pos = (x, y)
        self.world.hover(x, y)

    def click(self, x, y, right=False):
        self.pos = (x, y)
        self.world.click(x, y, right)

    def press(self, key):
        self.world.tap(key)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


@contextlib.contextmanager
def fake_ctypes(**dlls):
    """Swap ctypes.WinDLL/WINFUNCTYPE/windll for fakes while code under test loads its DLLs."""
    saved = {name: getattr(ctypes, name, None) for name in ("WinDLL", "WINFUNCTYPE", "windll")}
    ctypes.WinDLL = lambda name, **kw: dlls[name]
    ctypes.WINFUNCTYPE = lambda *types_: (lambda f: f)
    ctypes.windll = types.SimpleNamespace(**dlls)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                delattr(ctypes, name)
            else:
                setattr(ctypes, name, value)


def make(rooms=(), **kw):
    """(Win32 backend over a fresh World, world, screen). windows.time and ui.window_capture point at the fakes."""
    world = World(rooms, **kw)
    dll = DLL(world)
    with fake_ctypes(user32=dll, kernel32=dll):
        win = windows.Win32()
    screen = Screen(world)
    win._ui, win._scr = ui, screen
    clock = Clock()
    windows.time = types.SimpleNamespace(sleep=clock.sleep, time=clock.time)
    ui.window_capture = world.window_capture
    return win, world, screen
