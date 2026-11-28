"""Print the accessibility STRUCTURE of KakaoTalk for Mac, never its content, so a maintainer can paste the output.

Run with KakaoTalk open: python -m agent_kakao.backends.macos_probe [--depth N] [--rows N] [--menus]

Every string goes through redact(): it prints as a shape (class, length, line count) unless it is a generic UI word
from ALLOW, a safe developer identifier, or a menu title with --menus. Read-only: it never performs an action, sets a
value, posts an event or touches the clipboard."""
import argparse
import platform
import re
import sys
import os
import time
from . import ax
from ..errors import KakaoError

BUNDLE = "com.kakao.KakaoTalkMac"
TEXT_ATTRS = (("AXTitle", "title"), ("AXValue", "value"), ("AXDescription", "desc"), ("AXHelp", "help"),
              ("AXPlaceholderValue", "placeholder"))
MENU_ROLES = frozenset({"AXMenuBarItem", "AXMenuItem"})
ID_FIELDS = frozenset({"AXIdentifier", "AXRole", "AXSubrole"})
MAX_NODES, MAX_SECONDS = 3000, 60.0

# Generic KakaoTalk and macOS UI words, Korean and English. Printed as-is; any other string prints as a shape.
ALLOW = frozenset("""
전체 안읽음 채널 친구 채팅 더보기 검색 전송 닫기 확인 취소 수정 삭제 답장 복사 공감 나가기 알림 끄기 켜기 상단 고정
읽음 처리 숨김 전체보기 파일 사진 동영상 이모티콘 설정 메뉴 보내기 저장 열기 오늘 어제 새 메시지 입력 프로필 쇼핑
오픈채팅 지갑 캡처 첨부 공유 전달 선택 편집 다음 이전 뒤로 앞으로 예 아니요 최소화 확대/축소 전체 화면 창 도움말 보기
버튼 그룹 텍스트 텍스트 영역 텍스트 필드 정적 텍스트 윈도우 창 표준 윈도우 대화상자 시트 스크롤 영역 스크롤 막대 테이블 행
셀 열 목록 이미지 메뉴 막대 메뉴 막대 항목 메뉴 항목 팝업 버튼 체크상자 라디오 버튼 탭 그룹 분할 그룹 분할기 도구 막대
웹 영역 링크 개요 슬라이더 진행 표시기 응용 프로그램 애플리케이션 닫기 버튼 최소화 버튼 확대/축소 버튼 전체 화면 버튼
검색 필드 콤보 상자 디스클로저 삼각형 값 표시기 증감기 색상 웰 브라우저 레이아웃 영역 레이아웃 항목 시스템 대화상자
All Unread Channel Channels Friends Chats Chat More Search Send Close OK Cancel Edit Delete Reply Copy React Like Leave
Mute Unmute Pin Unpin Hide Read File Files Photo Photos Video Emoticon Settings Menu Save Open Today Yesterday New Message
Profile Share Forward Select Next Previous Back Yes No Minimize Zoom Window Help View
button group text field window dialog sheet table row cell column list image menu toolbar link outline slider
application splitter browser incrementor
""".split()) | frozenset({
    "알림 끄기", "알림 켜기", "상단 고정", "고정 해제", "읽음 처리", "모두 읽음", "채팅방 나가기", "메시지 입력", "텍스트 영역",
    "텍스트 필드", "정적 텍스트", "표준 윈도우", "스크롤 영역", "스크롤 막대", "메뉴 막대", "메뉴 막대 항목", "메뉴 항목",
    "팝업 버튼", "라디오 버튼", "탭 그룹", "분할 그룹", "도구 막대", "웹 영역", "진행 표시기", "응용 프로그램", "닫기 버튼",
    "최소화 버튼", "확대/축소 버튼", "전체 화면 버튼", "전체 화면", "검색 필드", "콤보 상자", "디스클로저 삼각형", "값 표시기",
    "색상 웰", "레이아웃 영역", "레이아웃 항목", "시스템 대화상자", "새 채팅", "새 메시지", "Mark as Read", "Mark All as Read",
    "Pin to Top", "Turn Off Notifications", "Turn On Notifications", "Leave Chat", "View All", "Open Chat",
    "text area", "text field", "static text", "standard window", "scroll area", "scroll bar", "menu bar",
    "menu bar item", "menu item", "pop up button", "check box", "radio button", "tab group", "split group",
    "HTML content", "progress indicator", "close button", "minimize button", "zoom button", "full screen button",
    "search text field", "combo box", "disclosure triangle", "value indicator", "color well", "layout area",
    "layout item", "system dialog", "toggle button", "Enter a message"})

TIME = re.compile(r"(?:오전|오후|AM|PM)?\s?\d{1,2}:\d{2}(?:\s?(?:AM|PM))?", re.I)
DATE = re.compile(r"(?:\d{4}년\s?)?\d{1,2}월\s?\d{1,2}일.*|\d{4}[./-]\s?\d{1,2}[./-]\s?\d{1,2}\.?.*", re.S)
NUMBER = re.compile(r"[+-]?[\d,.]+\+?")


def redact(value, role="", field="", menus=False, hide=()):
    """The only way any attribute value reaches the output. Strings become a shape unless allowlisted; identifiers,
    roles and subroles print raw only when ASCII without 5+ digit runs; menu titles print raw only with menus=True
    and only when no window title in hide occurs in them. Non-strings print their type, never their value."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, ax.Opaque):
        return repr(value)
    if not isinstance(value, str):
        return type(value).__name__.lower()
    if field in ID_FIELDS:
        if value.isascii() and value.isprintable() and len(value) <= 80 and not re.search(r"\d{5}", value):
            return value
        return f"[id len={len(value)}]"
    if field == "action":
        return value if re.fullmatch(r"AX[A-Za-z]+", value) else f"[custom-action len={len(value)}]"
    if menus and role in MENU_ROLES and value.isprintable() and not any(t in value for t in hide):
        return f'"{value}"'
    if value in ALLOW:
        return f'"{value}"'
    s = value.strip()
    kind = ("empty" if not s else "time" if TIME.fullmatch(s) else "date" if DATE.fullmatch(s)
            else "number" if NUMBER.fullmatch(s) else "text")
    return f"[{kind} len={len(value)} lines={len(value.splitlines()) or 1}]"


class Failed:
    """An attribute read that failed; prints its AXError name, never a value."""

    def __init__(self, code):
        self.code = code

    def __str__(self):
        return f"<err:{ax.ERRORS.get(self.code, self.code)}>"


def read(fn, *args):
    """fn(*args), or Failed when that one read fails, so one bad attribute does not hide a node."""
    try:
        return fn(*args)
    except ax.AXFailure as e:
        return Failed(e.code)


class Probe:
    """Walks any root that quacks like ax.Element: attr(), actions(), settable(), children(), count(), frame."""

    def __init__(self, depth=14, rows=3, menus=False, max_nodes=MAX_NODES, seconds=MAX_SECONDS, hide=()):
        self.depth, self.rows, self.menus, self.hide = depth, rows, menus, frozenset(hide)
        self.max_nodes, self.deadline = max_nodes, time.monotonic() + seconds
        self.nodes, self.truncated, self.lines, self.roles = 0, "", [], {}
        self.in_bar = False  # menu titles print raw only while walking the app's menu bar, never inside windows

    def out(self, text):
        self.lines.append(text)

    def spent(self):
        if not self.truncated:
            if self.nodes >= self.max_nodes:
                self.truncated = f"node cap {self.max_nodes} reached"
            elif time.monotonic() > self.deadline:
                self.truncated = "time budget spent"
        return bool(self.truncated)

    def shallow(self, el):
        """Row signature: role, subrole and identifier with digit runs folded, so row_1 and row_2 collapse."""
        return tuple(re.sub(r"\d+", "#", redact(el.attr(n), field=n)) for n in ("AXRole", "AXSubrole", "AXIdentifier"))

    def shape(self, el):
        """Signature for counting distinct shapes: the row signature of the element and of each direct child."""
        try:
            return self.shallow(el), tuple(self.shallow(c) for c in el.children())
        except ax.AXFailure:
            return ("stale",)

    def field(self, label, value, role="", name="", menus=False):
        if isinstance(value, Failed):
            return f"{label}={value}"
        return f"{label}=" + redact(value, role, name or label, menus, self.hide)

    def describe(self, el, origin, menu_level=0):
        role = el.attr("AXRole") or ""  # only a failure here drops the node
        self.roles[role] = self.roles.get(role, 0) + 1
        parts = [redact(role, field="AXRole")]
        sub = read(el.attr, "AXSubrole")
        if sub:
            parts[0] += "/" + (str(sub) if isinstance(sub, Failed) else redact(sub, field="AXSubrole"))
        ident = read(el.attr, "AXIdentifier")
        if ident is not None:
            parts.append(self.field("id", ident, name="AXIdentifier"))
        rd = read(el.attr, "AXRoleDescription")
        if rd is not None:
            parts.append(self.field("rd", rd, role, "AXRoleDescription"))
        menus = self.menus and self.in_bar and menu_level <= 1  # submenu items (recent items, services) stay shapes
        for name, label in TEXT_ATTRS:
            v = read(el.attr, name)
            if v is not None:
                parts.append(self.field(label, v, role, name, menus))
        acts = read(el.actions)
        if isinstance(acts, Failed):
            parts.append(f"act={acts}")
        elif acts:
            parts.append("act=" + ",".join(redact(a, field="action") for a in acts))
        sets = [label for name, label in (("AXValue", "value"), ("AXFocused", "focused")) if read(el.settable, name) is True]
        if sets:
            parts.append("settable=" + ",".join(sets))
        frame = read(lambda: el.frame)
        if isinstance(frame, Failed):
            parts.append(f"frame={frame}")
        elif frame:
            x, y, w, h = (round(n) for n in frame)
            parts.append(f"size={w}x{h}")
            if origin is not None:
                parts.append(f"at={x - origin[0]},{y - origin[1]}")
        return parts

    def walk(self, el, depth, origin, indent, menu_level=0):
        if self.spent():
            return
        self.nodes += 1
        pad = "  " * indent
        try:
            parts = self.describe(el, origin, menu_level)
        except ax.AXFailure as e:
            self.out(f"{pad}<stale: kAXError{ax.ERRORS.get(e.code, e.code)}>")
            return
        kids = read(el.children) if depth < self.depth else None
        n = read(el.count) if kids is None else kids if isinstance(kids, Failed) else len(kids)
        parts.append(f"kids={n}")
        self.out(pad + " ".join(parts))
        if kids is None:
            if n and not isinstance(n, Failed):
                self.out(f"{pad}  … depth limit {self.depth}")
            return
        if isinstance(kids, Failed):
            return
        level = menu_level + (parts[0].split("/")[0] == "AXMenu")
        limit = len(kids) if level == 1 and level > menu_level else self.rows  # a top menu's items all print
        seen, skipped = {}, []
        for kid in kids:
            if self.spent():
                break
            try:
                sig = self.shallow(kid)
            except ax.AXFailure:
                sig = ("stale",)
            seen[sig] = seen.get(sig, 0) + 1
            if seen[sig] <= limit:
                self.walk(kid, depth + 1, origin, indent + 1, level)
            else:
                skipped.append((sig, kid))
        if skipped:
            groups = {}
            for sig, _ in skipped:
                groups[sig[0]] = groups.get(sig[0], 0) + 1
            shapes = set()
            for _, kid in skipped:
                if self.spent():
                    shapes = None
                    break
                shapes.add(self.shape(kid))
            mix = ", ".join(f"{r}×{c}" for r, c in groups.items())
            count = "?" if shapes is None else len(shapes)
            self.out(f"{pad}  … +{len(skipped)} more of same shape ({mix}; {count} distinct child-shape signatures)")

    def window(self, win, index):
        before = dict(self.roles)
        flags = []
        for name in ("main", "focused", "minimized", "modal"):
            v = read(win.attr, "AX" + name.title())
            flags.append(f"{name}={v if isinstance(v, Failed) else 'yes' if v else 'no'}")
        frame = read(lambda: win.frame)
        origin = (round(frame[0]), round(frame[1])) if isinstance(frame, tuple) else None
        self.out(f"window #{index} " + self.field("title", read(win.attr, "AXTitle"), "AXWindow", "AXTitle") + " " + " ".join(flags))
        self.walk(win, 0, origin, 1)
        counts = {r: c - before.get(r, 0) for r, c in self.roles.items() if c - before.get(r, 0)}
        self.out(f"window #{index} role counts: " + " ".join(f"{redact(r, field='AXRole')}={c}" for r, c in sorted(counts.items())))
        inputs = counts.get("AXTextArea", 0)
        guess = (f"chat window (has {inputs} AXTextArea, likely the message input)" if inputs
                 else "main window or a dialog (no AXTextArea)")
        self.out(f"window #{index} looks like: {guess}")


def _own_names():
    """This user's login, full name and home folder name: hidden from menu titles too (Finder's Go menu shows them)."""
    try:
        import pwd  # POSIX only; this function runs on macOS
        entry = pwd.getpwuid(os.getuid())
    except (ImportError, KeyError, OSError):
        return set()
    names = {entry.pw_name, os.path.basename(entry.pw_dir)} | set(entry.pw_gecos.split(","))
    return {n.strip() for n in names if len(n.strip()) >= 2}


def probe(app, depth=14, rows=3, menus=False, max_nodes=MAX_NODES, seconds=MAX_SECONDS):
    """Lines describing every window of app (an ax.Element application), plus the menu bar with menus=True."""
    windows = read(app.attr, "AXWindows", [])
    failed = windows if isinstance(windows, Failed) else None
    windows = [] if failed else windows
    titles = {t for t in (read(w.attr, "AXTitle") for w in windows) if isinstance(t, str) and t}
    p = Probe(depth, rows, menus, max_nodes, seconds, hide=titles | _own_names())
    p.out(f"agent-kakao macos probe: macOS {platform.mac_ver()[0]}, Python {platform.python_version()}, "
          f"depth {depth}, rows {rows}, {len(windows)} window(s)")
    p.out("strings print as [class len lines] unless they are generic UI words; nothing was clicked or changed")
    if failed:
        p.out(f"windows could not be listed: {failed}")
    for i, win in enumerate(windows, 1):
        try:
            p.window(win, i)
        except ax.AXFailure as e:
            p.out(f"window #{i} <stale: kAXError{ax.ERRORS.get(e.code, e.code)}>")
    if menus:
        bar = read(app.attr, "AXMenuBar")
        items = read(bar.children) if bar is not None and not isinstance(bar, Failed) else bar
        if isinstance(items, list):
            p.out("menu bar (titles printed as-is, window titles hidden; check before sharing):")
            p.in_bar = True
            for i, item in enumerate(items):
                if i == 0:  # the system Apple menu: its Recent Items list documents and servers
                    p.out("  Apple menu skipped")
                    continue
                p.walk(item, 1, None, 1)
            p.in_bar = False
        else:
            p.out(f"menu bar not readable: {items if items is not None else 'none'}")
    else:
        p.out("menu bar skipped (add --menus to include app menu titles)")
    if p.truncated:
        p.out(f"truncated: {p.truncated} after {p.nodes} nodes")
    return p.lines


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agent_kakao.backends.macos_probe", description=__doc__.split("\n")[0])
    ap.add_argument("--depth", type=int, default=14, help="how deep to walk each window (default 14)")
    ap.add_argument("--rows", type=int, default=3, help="similar children shown in full before collapsing (default 3)")
    ap.add_argument("--menus", action="store_true", help="include the app's menu bar; menu titles print as-is")
    ap.add_argument("--bundle", default=BUNDLE, help=argparse.SUPPRESS)
    ap.add_argument("--max-nodes", type=int, default=MAX_NODES, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform != "darwin":
        print("macos_probe: this probe runs on macOS only")
        return 2
    if not ax.trusted():
        print(f"macos_probe: not trusted for Accessibility; {ax.NO_ACCESS}")
        return 2
    pid = ax.pid_of(args.bundle)
    if pid is None:
        print(f"macos_probe: {args.bundle} is not running; open it and run again")
        return 3
    try:
        with ax.Element.app(pid) as app:
            lines = probe(app, max(args.depth, 0), max(args.rows, 1), args.menus, args.max_nodes)
    except KakaoError as e:
        print(f"macos_probe: {e}")
        return 2
    except ax.AXFailure as e:
        print(f"macos_probe: the app stopped answering ({e}); try again")
        return 4
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
