"""Pure helpers over saved message logs: ranking, promises and deadlines, stats, export. No KakaoTalk access."""
import datetime
import json
import math
import re

WORD_RE = re.compile(r"\w+", re.UNICODE)
HANGUL_RE = re.compile(r"[가-힣]")


def tokens(text):
    """Words, plus two-letter pieces of Korean words so 회의록 also matches 회의."""
    out = []
    for word in WORD_RE.findall(text.casefold()):
        out.append(word)
        if HANGUL_RE.search(word) and len(word) > 2:
            out += [word[i:i + 2] for i in range(len(word) - 1)]
    return out


def bm25(messages, query, k1=1.5, b=0.75):
    """Indexes of messages that match query, best first, with their scores."""
    docs = [tokens(m["sender"] + " " + m["text"]) for m in messages]
    terms = set(tokens(query))
    if not docs or not terms:
        return []
    avg = sum(map(len, docs)) / len(docs) or 1
    df = {t: sum(1 for d in docs if t in d) for t in terms}
    scored = []
    for i, d in enumerate(docs):
        score = 0.0
        for t in terms:
            f = d.count(t)
            if f:
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(d) / avg))
        if score > 0:
            scored.append((score, i))
    return sorted(scored, reverse=True)


# --- promises, deadlines and dates ---

CUES = {
    "deadline": ("까지", "마감", "제출", "기한", "데드라인"),
    "promise": ("하기로", "할게", "할께", "해줄게", "해 줄게", "드릴게", "보낼게", "약속", "잊지", "꼭 "),
    "request": ("해주세요", "해 주세요", "부탁", "주실 수", "해줘", "해 줘", "확인 부탁"),
    "event": ("회의", "미팅", "모임", "약속", "일정", "예정", "예약", "생일", "결혼식"),
}
WEEKDAYS = "월화수목금토일"
DAY_WORDS = {"내일모레": 2, "오늘": 0, "내일": 1, "모레": 2, "글피": 3}  # longer words first
DATE_MD = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일|(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)")
WEEKDAY_RE = re.compile(r"(다음\s*주|담주|이번\s*주)?\s*([월화수목금토일])요일")
HOUR_RE = re.compile(r"(새벽|오전|오후|아침|점심|저녁|밤)?\s*(\d{1,2})\s*시(?!간)(\s*(\d{1,2})\s*분|\s*반)?")


def due_date(text, sent):
    """The date and time a message points at, relative to when it was sent, or None."""
    day = None
    for word, offset in DAY_WORDS.items():
        if word in text:
            day = sent.date() + datetime.timedelta(days=offset)
            break
    if m := DATE_MD.search(text):
        month, d = int(m[1] or m[3]), int(m[2] or m[4])
        try:
            candidate = datetime.date(sent.year, month, d)
            if candidate < sent.date() - datetime.timedelta(days=180):
                candidate = candidate.replace(year=sent.year + 1)
            day = candidate
        except ValueError:
            pass  # 24/7 or 2/30 is not a date; keep what 내일/모레 found
    if m := WEEKDAY_RE.search(text):
        target = WEEKDAYS.index(m[2])
        week = m[1].replace(" ", "") if m[1] else ""
        if week in ("다음주", "담주"):
            ahead = 7 - sent.weekday() + target  # that weekday in the week after this one
        elif week == "이번주":
            ahead = target - sent.weekday()  # may be in the past
        else:
            ahead = (target - sent.weekday()) % 7  # the next one, today included
        day = sent.date() + datetime.timedelta(days=ahead)
    clock = HOUR_RE.search(text)
    if clock and int(clock[2]) > 24:
        clock = None  # 25시 is no time; keep what the day words found
    if day is None and clock is None:
        return None
    day = day or sent.date()
    if not clock:
        return day.isoformat()
    hour = int(clock[2]) % 24
    if clock[1] in ("오전", "새벽") and hour == 12:
        hour = 0
    elif clock[1] == "밤" and hour == 12:
        hour = 0
    elif clock[1] in ("오후", "저녁", "밤") and hour < 12:
        hour += 12
    elif clock[1] is None and 1 <= hour <= 7:
        hour += 12  # "3시" in a chat almost always means the afternoon
    minute = 30 if clock[3] and "반" in clock[3] else int(clock[4]) if clock[4] else 0
    if minute > 59:
        return day.isoformat()
    return datetime.datetime.combine(day, datetime.time(hour, minute)).isoformat(timespec="minutes")


def todos(messages, when, now=None):
    """Messages that look like promises, deadlines, requests or events, with the date they point at.
    A heuristic: the agent reading the result decides which ones are real."""
    now = now or datetime.datetime.now()
    found = []
    for m in messages:
        text = m["text"]
        kinds = [k for k, cues in CUES.items() if any(c in text for c in cues)]
        sent = when(m) or now
        due = due_date(text, sent)
        if kinds or (due and len(text) < 200):
            found.append({"message": m, "kinds": kinds or ["date"], "due": due})
    return found


EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
LAUGH_RE = re.compile(r"[ㅋㅎ]{2,}")


def style(messages, me):
    """How I write in a room, from my own messages: length, endings, laughs, emoji, and a few examples.
    An agent drafting a reply can follow it."""
    mine = [m["text"] for m in messages if m["sender"] == me and m["text"] not in ("사진", "동영상", "이모티콘")
            and not m["text"].startswith("파일: ")]
    if not mine:
        return {"messages": 0}
    lengths = sorted(len(t) for t in mine)
    endings = {}
    for t in mine:
        tail = LAUGH_RE.sub("", t.rstrip(" .!?~")).rstrip()[-2:]
        if tail:
            endings[tail] = endings.get(tail, 0) + 1

    def share(pred):
        return round(sum(1 for t in mine if pred(t)) / len(mine), 2)
    return {"messages": len(mine), "median_length": lengths[len(lengths) // 2], "max_length": lengths[-1],
            "endings": dict(sorted(endings.items(), key=lambda kv: -kv[1])[:8]),
            "laugh": share(lambda t: bool(LAUGH_RE.search(t))), "emoji": share(lambda t: bool(EMOJI_RE.search(t))),
            "question": share(lambda t: "?" in t), "exclaim": share(lambda t: "!" in t), "tilde": share(lambda t: "~" in t),
            "polite": share(lambda t: t.rstrip(" .!?~ㅋㅎ").endswith(("요", "니다", "세요", "까요"))),
            "examples": mine[-8:]}


def _ics_text(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def to_ics(items, now=None):
    """iCalendar text for todo items that have a due date. Timed items last an hour; date-only ones are all-day.
    Times are floating (the calendar's own time zone), as the chat meant them."""
    import hashlib
    now = now or datetime.datetime.now(datetime.timezone.utc)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//agent-kakao//todos//KO", "CALSCALE:GREGORIAN"]
    for n, item in enumerate(items):
        due, m = item.get("due"), item["message"]
        if not due:
            continue
        key = f"{item.get('room')}|{m.get('date')}|{m.get('time')}|{m['text']}|{n}"
        uid = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()
        if "T" in due:
            start = datetime.datetime.fromisoformat(due)
            span = [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{start + datetime.timedelta(hours=1):%Y%m%dT%H%M%S}"]
        else:
            day = datetime.date.fromisoformat(due)
            span = [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + datetime.timedelta(days=1):%Y%m%d}"]
        summary = m["text"].replace("\n", " ")[:60]
        lines += ["BEGIN:VEVENT", f"UID:{uid}@agent-kakao", f"DTSTAMP:{now:%Y%m%dT%H%M%SZ}", *span,
                  f"SUMMARY:{_ics_text(summary)}",
                  "DESCRIPTION:" + _ics_text(f"{item.get('room')} / {m['sender']}: {m['text']}"),
                  f"CATEGORIES:{','.join(item.get('kinds', []))}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def _fold(line, limit=75):
    """RFC 5545 folding: at most 75 octets per line, split on UTF-8 character boundaries, continued with a space."""
    out, current = [], b""
    for ch in line:
        piece = ch.encode("utf-8", "replace")  # a lone surrogate has no UTF-8 form
        if len(current) + len(piece) > (limit if not out else limit - 1):
            out.append(current.decode("utf-8"))
            current = b""
        current += piece
    out.append(current.decode("utf-8"))
    return "\r\n ".join(out)


def stats(messages, when):
    by_sender, by_date, by_hour, undated = {}, {}, {h: 0 for h in range(24)}, 0
    for m in messages:
        by_sender[m["sender"]] = by_sender.get(m["sender"], 0) + 1
        t = when(m)
        if t is None:
            undated += 1
            continue
        key = t.date().isoformat()
        by_date[key] = by_date.get(key, 0) + 1
        by_hour[t.hour] += 1
    busiest = max(by_hour, key=by_hour.get) if any(by_hour.values()) else None
    return {"messages": len(messages), "undated": undated,
            "by_sender": dict(sorted(by_sender.items(), key=lambda kv: -kv[1])),
            "by_date": dict(sorted(by_date.items())), "by_hour": by_hour, "busiest_hour": busiest}


def in_range(messages, when, start=None, end=None):
    """Messages dated within [start, end] (date objects); undated ones are left out when a range is given."""
    if not start and not end:
        return list(messages)
    out = []
    for m in messages:
        t = when(m)
        if t is None:
            continue
        if (start and t.date() < start) or (end and t.date() > end):
            continue
        out.append(m)
    return out


def to_markdown(room, messages, when):
    lines, day = [f"# {room}", ""], None
    for m in messages:
        t = when(m)
        d = t.date().isoformat() if t else m.get("date") or "(no date)"
        if d != day:
            lines += ["", f"## {d}", ""]
            day = d
        clock = t.strftime("%H:%M") if t else m.get("time", "")
        text = m["text"].replace("\n", "\n  ")
        lines.append(f"- {clock} **{m['sender']}**: {text}")
    return "\n".join(lines).strip() + "\n"


def to_jsonl(messages):
    return "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
