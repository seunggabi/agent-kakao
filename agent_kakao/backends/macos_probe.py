"""Print the accessibility STRUCTURE of KakaoTalk for Mac, never its content, so a maintainer can paste the output.

Run with KakaoTalk open: python -m agent_kakao.backends.macos_probe [--depth N] [--rows N] [--menus]

Every string goes through redact(): it prints as a shape (class, length, line count) unless it is a generic UI word
from ALLOW on a control, a safe developer identifier, or a menu title with --menus. Read-only: it never performs an
action, sets a value, posts an event or touches the clipboard."""
import argparse
import math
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
# ALLOW words print raw only in these fields of these roles. Never AXValue, and never on any other role: a static
# text, text area, cell, row or group carries what people wrote, and a one-word message ("확인", "OK", "사진") is an
# ALLOW word too. Controls carry labels the app's developers wrote. AXRoleDescription is the exception: the system
# writes it from the role (스크롤 영역, 그룹, 이미지), so ALLOW words print there on every role.
ALLOW_FIELDS = frozenset({"AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXRoleDescription"})
CONTROL_ROLES = frozenset({"AXButton", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXRadioGroup",
                           "AXTabGroup", "AXMenuBar", "AXMenuBarItem", "AXMenu", "AXMenuItem", "AXToolbar",
                           "AXDisclosureTriangle", "AXSlider", "AXIncrementor", "AXScrollBar", "AXValueIndicator",
                           "AXSplitter", "AXColorWell"})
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

# Developer identifiers (AXIdentifier, AXRole, AXSubrole) print raw only in one of these forms, digit runs as "#":
# (a) one all-lowercase ASCII word: friends, chatrooms, more, help;
# (b) a framework shape: _NS:<digits>; NS or AX plus a capitalised name (NSAlternateQuitMenuItem, AXButton);
#     underscores plus a camelCase name (_NSMenuItemAutoFillIdentifier, _zoomFill:); App_ plus capitalised words
#     joined by "_" (App_Menu_Edit); a camelCase selector ending in ":" (makeKeyAndOrderFront:); or CamelCase of two
#     or more capitalised humps with letters and digits only (AutomaticTableColumnIdentifier); the NS/AX and CamelCase
#     forms may end in .<digits> segments;
# (c) the explicit list ID_KNOWN.
# Everything else is a shape: lowercase words joined by "_", "-", ":" or "." (seung_gabi, kim-minsu, user:alice,
# alice.kim), Name-Name and Name_Name pairs, anything with "@", "/", "+" or spaces. Residual limit, accepted: a name
# that happens to be a single lowercase word ("alice"), a run of capitalised humps ("HongGilDong") or a camelCase
# selector ("aliceKim:") still prints.
ID_FORMS = re.compile(r"""_NS:\d+
    | (?:NS|AX)[A-Z][A-Za-z0-9]*(?:\.\d+)*
    | _+[A-Za-z][a-z0-9]*[A-Z][A-Za-z0-9]*:?
    | App(?:_[A-Z][A-Za-z0-9]*)+
    | [a-z][a-z0-9]*(?:[A-Z][A-Za-z0-9]*)+:
    | (?:[A-Z][a-z0-9]+){2,}(?:\.\d+)*
    | [a-z]+""", re.X | re.A)
ID_KNOWN = frozenset({"Main Window", "Logo"})
# Menu titles with --menus: a quoted or bracketed span is usually the current selection or a document name (Finder:
# "‘Desktop’의 경로 이름을 복사"), so it becomes a shape. A quote or bracket left over after the pairs are taken out
# (an apostrophe inside a span, an unclosed opener) means the pairing cannot be trusted: the whole title is a shape.
QUOTED = re.compile(r"‘[^’]*’|“[^”]*”|'[^']*'|\"[^\"]*\"|＂[^＂]*＂|「[^」]*」|『[^』]*』|«[^»]*»|‹[^›]*›"
                    r"|\([^()]*\)|\[[^\[\]]*\]|<[^<>]*>")
QUOTE_CHARS = frozenset("‘’“”'\"＂「」『』«»‹›()[]<>")
# Then every Hangul or Latin word left must be generic menu vocabulary, optionally with a Korean particle, or the
# title prints as a shape: "홍길동님과 채팅" has no quotes, but 홍길동님 is not a menu word.
MENU_WORDS = frozenset("""
카카오톡 KakaoTalk 정보 업데이트 확인 환경설정 설정 숨기기 가리기 다른 기타 앱 모두 보여주기 보기 잠금모드 잠금 모드 로그아웃 종료
및 윈도우 유지 실행 취소 복귀 오려두기 복사하기 복사 붙여넣기 삭제 전체 선택 해제 찾기 검색 글쓰기 도구 받아쓰기 시작 이모지 기호
최소화 확대 축소 채우기 중앙 정렬 화면 창 닫기 채팅창 친구 채팅 채팅방 더보기 캘린더 앞으로 뒤로 가져오기 차례대로 세트에서 세트
제거 도움말 이동 크기 조절 타일 자동 완성 파일 편집 새 새로운 열기 저장 보내기 나가기 알림 끄기 켜기 상단 고정 읽음 처리 모두읽음
전송 공유 전달 첨부 사진 동영상 이모티콘 프로필 메뉴 최근 사용 순환 진행 서비스 관하여 휴지통 비우기 폴더 탭 이름 변경
경로 링크 압축 복제 프린트 인쇄 아이콘 목록 계층 갤러리 다음 이전 상위 표시 옵션 사용자화 막대 사이드바 미리보기 상태 문서 다운로드
홈 라이브러리 컴퓨터 네트워크 응용 프로그램 유틸리티 서버 연결 항목 여기 똑같이 클립보드 즉시 원본 추가
Spelling and Grammar Speech Services About Settings Preferences Hide Others Show All Quit Undo Redo Cut Copy Paste Delete
Select Find Edit File View Window Help Minimize Zoom Close Bring to Front Open New Save Print Share Rename Duplicate
Move Trash Go Back Forward Enter Exit Full Screen Start Stop Dictation Emoji Symbols Writing Tools Tab Tabs Bar
Toolbar Sidebar Show Customize Options Fill Center Tile Remove from Set Cycle Through Windows Chat Chats Friends More
Calendar Lock Mode Log Out Check for Updates Update Keep Finder Mac Dock AirDrop iCloud Drive Recent Items
""".split()) | {w for a in ALLOW for w in a.split()}
PARTICLES = ("에서", "으로", "을", "를", "이", "가", "의", "에", "로", "와", "과", "은", "는", "도", "만")
TIME = re.compile(r"(?:오전|오후|AM|PM)?\s?\d{1,2}:\d{2}(?:\s?(?:AM|PM))?", re.I)
DATE = re.compile(r"(?:\d{4}년\s?)?\d{1,2}월\s?\d{1,2}일.*|\d{4}[./-]\s?\d{1,2}[./-]\s?\d{1,2}\.?.*", re.S)
NUMBER = re.compile(r"[+-]?[\d,.]+\+?")


def safe_id(value):
    """True when an identifier, role or subrole may print (digits folded); see ID_FORMS above."""
    return value in ID_KNOWN or (len(value) <= 80 and bool(ID_FORMS.fullmatch(value)))


def menu_words_ok(text):
    """True when every Hangul or Latin word of text is menu vocabulary, alone or with a Korean particle."""
    for word in re.findall(r"[가-힣]+|[A-Za-z]+", text):
        if word in MENU_WORDS or word in PARTICLES:
            continue
        if not any(word.endswith(p) and word[:-len(p)] in MENU_WORDS for p in PARTICLES):
            return False
    return True


def text_shape(value):
    s = value.strip()
    kind = ("empty" if not s else "time" if TIME.fullmatch(s) else "date" if DATE.fullmatch(s)
            else "number" if NUMBER.fullmatch(s) else "text")
    return f"[{kind} len={len(value)} lines={len(value.splitlines()) or 1}]"


def redact(value, role="", field="", menus=False, hide=()):
    """The only way any attribute value reaches the output. Strings become a shape unless they are ALLOW words in a
    label field of a control role; identifiers, roles and subroles print raw only when safe_id() (digit runs as #);
    menu titles print with menus=True after quoted spans become shapes, and only when no name in hide (window titles,
    the user's own names) occurs in what is left. Non-strings print their type, never their value."""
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
        return re.sub(r"\d+", "#", value) if safe_id(value) else f"[id len={len(value)}]"
    if field == "action":
        return value if re.fullmatch(r"AX[A-Za-z]+", value) else f"[custom-action len={len(value)}]"
    if menus and role in MENU_ROLES and field != "AXValue" and value.isprintable():
        left = QUOTED.sub(lambda m: m.group()[0] + text_shape(m.group()[1:-1]) + m.group()[-1], value)
        bare = QUOTED.sub(" ", value)
        if not QUOTE_CHARS & set(bare) and menu_words_ok(bare) and not any(t in left for t in hide):
            return f'"{left}"'
    if value in ALLOW and field in ALLOW_FIELDS and (role in CONTROL_ROLES or field == "AXRoleDescription"):
        return f'"{value}"'
    return text_shape(value)


class Failed:
    """An attribute read that failed; prints its AXError name, never a value."""

    def __init__(self, code):
        self.code = code

    def __str__(self):
        return f"<err:{ax.ERRORS.get(self.code, self.code)}>"


class Halt(Exception):
    """Stops the whole walk: the time budget is spent or the app stopped answering. Probe.truncated says which."""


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

    def call(self, fn, *args):
        """fn(*args) for one AX read. Each read checks the deadline, since one hung node can cost many timeouts, and
        the first kAXErrorCannotComplete stops the walk: the app is busy or hung and every further read would wait
        for the timeout too. Other AXFailures propagate."""
        if not self.truncated and time.monotonic() > self.deadline:
            self.truncated = "time budget spent"
        if self.truncated:
            raise Halt()
        try:
            return fn(*args)
        except ax.AXFailure as e:
            if e.code == ax.CANNOT_COMPLETE:
                self.truncated = "the app stopped answering (kAXErrorCannotComplete)"
                raise Halt() from None
            raise

    def read(self, fn, *args):
        """call(fn, *args), or Failed when that one read fails, so one bad attribute does not hide a node."""
        try:
            return self.call(fn, *args)
        except ax.AXFailure as e:
            return Failed(e.code)

    def shallow(self, el):
        """Row signature: role, subrole and identifier with digit runs folded, so row_1 and row_2 collapse. Lenient
        reads: an attribute the app always fails to answer must not make every row look stale."""
        return tuple(re.sub(r"\d+", "#", redact(self.call(el.attr, n, None, True), field=n))  # [id len=#] too
                     for n in ("AXRole", "AXSubrole", "AXIdentifier"))

    def shape(self, el):
        """Signature for counting distinct shapes: the row signature of the element and of each direct child."""
        try:
            return self.shallow(el), tuple(self.shallow(c) for c in self.call(el.children))
        except ax.AXFailure:
            return ("stale",)

    def field(self, label, value, role="", name="", menus=False):
        if isinstance(value, Failed):
            return f"{label}={value}"
        return f"{label}=" + redact(value, role, name or label, menus, self.hide)

    def describe(self, el, origin, menu_level=0):
        raw = self.call(el.attr, "AXRole", None, True)  # only InvalidUIElement here drops the node
        role = raw if isinstance(raw, str) else ""  # an Opaque or other non-string role prints as its type
        label = redact(raw, field="AXRole")
        self.roles[label] = self.roles.get(label, 0) + 1
        parts = [label]
        sub = self.read(el.attr, "AXSubrole")
        if sub:
            parts[0] += "/" + (str(sub) if isinstance(sub, Failed) else redact(sub, field="AXSubrole"))
        ident = self.read(el.attr, "AXIdentifier")
        if ident is not None:
            parts.append(self.field("id", ident, name="AXIdentifier"))
        rd = self.read(el.attr, "AXRoleDescription")
        if rd is not None:
            parts.append(self.field("rd", rd, role, "AXRoleDescription"))
        menus = self.menus and self.in_bar and menu_level <= 1  # submenu items (recent items, services) stay shapes
        for name, label in TEXT_ATTRS:
            v = self.read(el.attr, name)
            if v is not None:
                parts.append(self.field(label, v, role, name, menus))
        acts = self.read(el.actions)
        if isinstance(acts, Failed):
            parts.append(f"act={acts}")
        elif isinstance(acts, list) and acts:
            parts.append("act=" + ",".join(redact(a, field="action") for a in acts))
        sets = [label for name, label in (("AXValue", "value"), ("AXFocused", "focused"))
                if self.read(el.settable, name) is True]
        if sets:
            parts.append("settable=" + ",".join(sets))
        frame = self.read(lambda: el.frame)
        if isinstance(frame, Failed):
            parts.append(f"frame={frame}")
        elif frame and not finite(frame):
            parts.append("frame=nonfinite")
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
        kids = self.read(el.children) if depth < self.depth else None
        n = self.read(el.count) if kids is None else kids if isinstance(kids, Failed) else len(kids)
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
            v = self.read(win.attr, "AX" + name.title())
            flags.append(f"{name}={v if isinstance(v, Failed) else 'yes' if v else 'no'}")
        frame = self.read(lambda: win.frame)
        origin = (round(frame[0]), round(frame[1])) if isinstance(frame, tuple) and finite(frame) else None
        title = self.field("title", self.read(win.attr, "AXTitle"), "AXWindow", "AXTitle")
        self.out(f"window #{index} {title} " + " ".join(flags))
        try:
            self.walk(win, 0, origin, 1)
        finally:  # a Halt still reports what this window showed so far
            counts = {r: c - before.get(r, 0) for r, c in self.roles.items() if c - before.get(r, 0)}
            self.out(f"window #{index} role counts: " + " ".join(f"{r}={c}" for r, c in sorted(counts.items())))
        inputs = counts.get("AXTextArea", 0)
        guess = (f"chat window (has {inputs} AXTextArea, likely the message input)" if inputs
                 else "main window or a dialog (no AXTextArea)")
        self.out(f"window #{index} looks like: {guess}")


def finite(nums):
    return all(isinstance(n, (int, float)) and math.isfinite(n) for n in nums)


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
    p = Probe(depth, rows, menus, max_nodes, seconds)
    try:
        _probe(p, app, depth, rows, menus)
    except Halt:
        pass
    if p.truncated:
        p.out(f"truncated: {p.truncated} after {p.nodes} nodes")
    return p.lines


def _probe(p, app, depth, rows, menus):
    windows = p.read(app.attr, "AXWindows", [])
    failed = windows if isinstance(windows, Failed) else None
    windows = [w for w in windows if hasattr(w, "attr")] if isinstance(windows, list) else []
    titles = {t for t in (p.read(w.attr, "AXTitle") for w in windows) if isinstance(t, str) and t}
    p.hide = frozenset(titles | _own_names())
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
    if not menus:
        p.out("menu bar skipped (add --menus to include app menu titles)")
        return
    bar = p.read(app.attr, "AXMenuBar")
    items = p.read(bar.children) if bar is not None and not isinstance(bar, Failed) else bar
    if not isinstance(items, list):
        p.out(f"menu bar not readable: {items if items is not None else 'none'}")
        return
    p.out("menu bar (titles printed as-is, quoted parts and window titles hidden; check before sharing):")
    p.in_bar = True
    try:
        for i, item in enumerate(items):
            if i == 0:  # the system Apple menu: its Recent Items list documents and servers
                p.out("  Apple menu skipped")
                continue
            p.walk(item, 1, None, 1)
    finally:
        p.in_bar = False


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
