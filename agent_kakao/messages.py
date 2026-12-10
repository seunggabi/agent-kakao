"""Pure text logic: parse KakaoTalk's copied chat text, compare and merge transcripts, summarize. No Win32."""
import re


URL_RE = re.compile(r"https?://\S+")


MSG_RE = re.compile(r"^\[(.+?)\]\s*\[((?:오전|오후|AM|PM)?\s*\d{1,2}:\d{2})\]\s?(.*)$")
DATE_RE = re.compile(r"^-*\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)(?:\s*\S+요일)?\s*-*$")


# --- parsing and merge are pure so check.py can cover them ---

def parse(raw):
    """Parse the Ctrl+A/Ctrl+C text. A multi-line message can spoof a header line, so treat all text as untrusted."""
    messages, date, current = [], "", None
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if m := DATE_RE.match(stripped):
            date, current = m[1], None
        elif m := MSG_RE.match(stripped):
            current = {"date": date, "time": m[2].strip(), "sender": m[1], "text": m[3]}
            messages.append(current)
        elif current is not None and stripped:
            current["text"] += "\n" + stripped
    return messages


DAY_RE = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일")
CLOCK_RE = re.compile(r"(오전|오후|AM|PM)?\s*(\d{1,2}):(\d{2})")
AD_MARK = "(광고)"
# Words that mark marketing in channel messages; the copied text drops the (광고) label the list shows.
PROMO_WORDS = ("(광고)", "수신거부", "수신 거부", "혜택", "쿠폰", "이벤트", "할인", "리워드", "특가", "프로모션", "무료")  # Korean law makes advertising messages start with this mark


def when(message):
    """The message's local datetime, or None when the copy did not include its date line."""
    import datetime
    day, clock = DAY_RE.search(message.get("date", "")), CLOCK_RE.search(message.get("time", ""))
    if not day or not clock:
        return None
    hour = int(clock[2]) % 12 + (12 if clock[1] in ("오후", "PM") else 0) if clock[1] else int(clock[2])
    try:
        return datetime.datetime(int(day[1]), int(day[2]), int(day[3]), hour, int(clock[3]))
    except ValueError:  # 13월 40일 or 25:99, from a message line that only looks like a date or a header
        return None


def search_messages(messages, query, context=2):
    """Messages containing query (case-insensitive), each with a few messages around it."""
    q = query.casefold()
    hits = []
    for i, m in enumerate(messages):
        if q in m["text"].casefold() or q in m["sender"].casefold():
            hits.append({"index": i, "message": m, "before": messages[max(0, i - context):i],
                         "after": messages[i + 1:i + 1 + context]})
    return hits


def overview(messages, keywords=()):
    """Counts an agent needs before it summarizes a room: who wrote, links, keyword hits, advertising."""
    senders = {}
    for m in messages:
        senders[m["sender"]] = senders.get(m["sender"], 0) + 1
    links = [u for m in messages for u in URL_RE.findall(m["text"])]
    ads = sum(1 for m in messages if AD_MARK in m["text"][:40])  # channels often put a header line before it
    hits = {k: sum(1 for m in messages if k.casefold() in m["text"].casefold()) for k in keywords}
    return {"messages": len(messages), "senders": dict(sorted(senders.items(), key=lambda kv: -kv[1])[:10]),
            "links": links[-20:], "keyword_hits": {k: n for k, n in hits.items() if n},
            "advertising": bool(messages) and ads / len(messages) >= 0.5, "ad_messages": ads,
            "last": messages[-1] if messages else None}


def truncated(text):
    """KakaoTalk copies about 500 characters of a long message and ends it with "..."."""
    return len(text) >= 490 and text.endswith("...")


def _lines(text):
    """The text as KakaoTalk's copy gives it back: stripped lines, blank ones dropped. U+2060 (word joiner) goes:
    the macOS backend puts it before a body line that would otherwise read as a header or a date line."""
    lines = (line.replace("\u2060", "").strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def same_text(shown, full):
    """Whether a copied message is this text, allowing for KakaoTalk's cut of long messages and for blank lines,
    which the copy drops."""
    shown, full = _lines(shown), _lines(full)
    return shown == full or (truncated(shown) and full.startswith(shown[:-3].rstrip()))


# KakaoTalk's own save (Ctrl+S in a chat window, Windows) starts "<room title> 님과 카카오톡 대화".
EXPORT_HEADER = " 님과 카카오톡 대화"
# How many messages may arrive between the save and the read of the window that checks it.
EXPORT_TAIL_SLACK = 3


def export_title(raw):
    """The room title in a saved chat's header line, or None when the text does not start with that header."""
    line = next((x.strip() for x in raw.lstrip("﻿").splitlines() if x.strip()), "")
    return line.removesuffix(EXPORT_HEADER) if line.endswith(EXPORT_HEADER) else None


def export_tail(exported, window, slack=EXPORT_TAIL_SLACK):
    """exported with its newest messages swapped for the window's copies of them, or None when the window does not
    continue the save's end (the save stopped short, or is of something else). The end takes the window's copies so
    the next read lines up exactly with the log (new_since); older messages keep the save's whole text, which a copy
    cuts at about 500 characters. Up to slack messages may follow the save, sent while it was being checked. A copy
    that starts below its day's date line has no date on its first messages; they match on the rest."""
    def same(saved, shown):
        return ((saved["time"], saved["sender"]) == (shown["time"], shown["sender"])
                and (not shown["date"] or saved["date"] == shown["date"]) and same_text(shown["text"], saved["text"]))

    if not window:
        return list(exported)
    for k in range(min(len(window), len(exported)), max(len(window) - slack, 1) - 1, -1):
        if all(same(e, w) for e, w in zip(exported[-k:], window[:k])):
            return exported[:-k] + list(window)
    return None


def _minutes(clock):
    m = CLOCK_RE.fullmatch(clock.strip()) if isinstance(clock, str) else None
    if not m:
        return None
    return (int(m[2]) % 12 + (12 if m[1] in ("오후", "PM") else 0) if m[1] else int(m[2])) * 60 + int(m[3])


def minutes_apart(a, b):
    """How many minutes lie between two clock readings of one day, or None when either is not a clock."""
    x, y = _minutes(a), _minutes(b)
    return None if x is None or y is None else abs(x - y)


# sync: how far apart two readings of one message's time may be when one was inexact (#53). Live, a hovered photo
# took a time 13 minutes before its own (7:04 for 7:17), so a few minutes would not cover it; uniqueness of the
# loose match (new_since_at) is the main guard, this cap keeps an open bound from fitting a much later message.
LOOSE_GAP_MIN = 15


def clock_fits(a, a_from, b, b_from, max_gap=None):
    """Whether two readings of one message's time can be the same moment, given where each came from (see the macOS
    build_transcript): own is exact, next an upper bound (sent no later), previous a lower bound (sent no earlier).
    None counts as exact. max_gap, when given, also caps how many minutes apart the two readings may be: a hovered
    row inherits a neighbour's time, which is close, while an open bound alone would fit any later message."""
    if a == b:
        return True
    lo_a = hi_a = _minutes(a)
    lo_b = hi_b = _minutes(b)
    if lo_a is None or lo_b is None:
        return False
    if max_gap is not None and abs(lo_a - lo_b) > max_gap:
        return False
    if a_from == "next":
        lo_a = -1
    elif a_from == "previous":
        hi_a = 24 * 60
    if b_from == "next":
        lo_b = -1
    elif b_from == "previous":
        hi_b = 24 * 60
    return lo_a <= hi_b and lo_b <= hi_a


def same_message(a, a_from, b, b_from, max_gap=LOOSE_GAP_MIN):
    """a and b are one message read twice: equal except for a time whose reading was not exact (a hovered row hides
    its time label, #53), fits the other reading and is at most max_gap minutes from it."""
    if a == b:
        return True
    if (a_from in (None, "own") and b_from in (None, "own")) or set(a) != set(b):
        return False
    return (all(a[k] == b[k] for k in a if k != "time")
            and clock_fits(a.get("time"), a_from, b.get("time"), b_from, max_gap))


def new_since(saved, current, saved_from=None, current_from=None):
    """Return messages after the saved tail. A copy can start earlier or later than saved, and short messages repeat.
    saved_from and current_from, when given, say where each message's time came from (own, next, previous, or None
    for exact; lined up with the lists): a message whose time was not exact then also matches the same message read
    with another time it fits. See new_since_at."""
    return new_since_at(saved, current, saved_from, current_from)[0]


def new_since_at(saved, current, saved_from=None, current_from=None):
    """(fresh, aligned): new_since's result, and whether the messages before fresh in current end with the saved
    tail (False when nothing matched or the anchor is an older run, after the tail was edited or deleted).
    An exact match is always tried first at each length, so a real repeat stays new. A loose match (an inexact time)
    needs a run of two or more and counts only where it is the one place the tail fits loosely; two places mean a
    repeat may be new, and then the unique-run fallback decides."""
    loose = None
    if saved_from is not None or current_from is not None:
        def at(src, i):
            return src[i] if src is not None and 0 <= i < len(src) else None

        def loose(i, j):  # saved[i] and current[j]
            return same_message(saved[i], at(saved_from, i), current[j], at(current_from, j))
    if current[:len(saved)] == saved:
        return current[len(saved):], True
    for size in range(min(5, len(saved)), 0, -1):
        tail = saved[-size:]
        for i in range(len(current) - size, -1, -1):
            if current[i:i + size] == tail:
                return current[i + size:], True
        if loose and size >= 2:  # a loose match always has a neighbour that matches with it
            base = len(saved) - size
            spots = [i for i in range(len(current) - size, -1, -1)
                     if all(loose(base + k, i + k) for k in range(size))]
            if len(spots) == 1:
                return current[spots[0] + size:], True
            if spots:
                break  # ambiguous: shorter tails would only be more so
    # The tail was edited or deleted since the last read. Anchor on the longest run of older saved messages that
    # appears exactly once in the copy; never guess between repeats, because a wrong anchor drops messages.
    for size in range(min(5, len(saved) - 1), 0, -1):
        for k in range(len(saved) - 2, max(size - 2, len(saved) - 50), -1):
            run = saved[k - size + 1:k + 1]
            spots = [p for p in range(len(current) - size + 1) if current[p:p + size] == run]
            if len(spots) == 1:
                return current[spots[0] + size:], False
    return current, False
