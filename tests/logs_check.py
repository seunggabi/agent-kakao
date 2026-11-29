"""Run: python tests/logs_check.py. Ranking, promises and dates, stats and export; no KakaoTalk."""
import datetime
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agent_kakao import logs  # noqa: E402
from agent_kakao.core import Bridge, KakaoError, when  # noqa: E402


class NoBackend:
    """Stands in for the platform backend, so no test here can reach KakaoTalk (win=None would make Bridge create
    the real backend on first use). Every call raises the error a backend gives when KakaoTalk is not running, which
    is what these checks rely on, and is recorded so the test can see which calls were made."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls.append(name)
            raise KakaoError("kakao_not_running", "stand-in backend")
        return call


M = lambda s, t, d="2026년 11월 27일", c="오후 2:00": {"date": d, "time": c, "sender": s, "text": t}  # noqa: E731

msgs = [M("갑", "점심 뭐 먹지"), M("을", "회의록 공유드립니다"), M("갑", "회의 시간 정해요"), M("을", "회의 회의 회의")]
ranked = logs.bm25(msgs, "회의")
assert [i for _, i in ranked][0] == 3 and 0 not in [i for _, i in ranked], ranked
assert 1 in [i for _, i in ranked], "회의록 matches 회의 through two-letter pieces"

sent = datetime.datetime(2026, 11, 27, 14, 0)  # a Friday
assert logs.due_date("내일 3시에 봐요", sent) == "2026-11-28T15:00"
assert logs.due_date("오전 10시 반 회의", sent) == "2026-11-27T10:30"
assert logs.due_date("12월 3일까지 제출", sent) == "2026-12-03"
assert logs.due_date("다음 주 월요일", sent) == "2026-11-30", "Friday: next week's Monday is in 3 days"
assert logs.due_date("다음주 금요일", sent) == "2026-12-04"
assert logs.due_date("이번 주 수요일", sent) == "2026-11-25", "this week's Wednesday already passed"
assert logs.due_date("월요일에 보자", sent) == "2026-11-30"
assert logs.due_date("1/5 오후 7시", sent) == "2027-01-05T19:00", "January after November rolls to next year"
assert logs.due_date("그냥 잡담", sent) is None
assert logs.due_date("새벽 3시 출발", sent) == "2026-11-27T03:00"
assert logs.due_date("밤 12시", sent) == "2026-11-27T00:00" and logs.due_date("오전 12시", sent) == "2026-11-27T00:00"
assert logs.due_date("3시간 걸려요", sent) is None, "a duration is not a time"
assert logs.due_date("내일모레 보자", sent) == "2026-11-29"
assert logs.due_date("내일 24/7 열어요", sent) == "2026-11-28", "24/7 is not a date"

found = logs.todos([M("갑", "금요일까지 보고서 보낼게요"), M("을", "ㅋㅋㅋ"), M("을", "내일 7시 저녁 약속 잊지마")], when)
assert [f["message"]["text"][:3] for f in found] == ["금요일", "내일 "], found
assert "deadline" in found[0]["kinds"] and "promise" in found[0]["kinds"] and found[1]["due"] == "2026-11-28T19:00"

st = logs.stats([M("갑", "a"), M("을", "b", c="오전 9:05"), {"date": "", "time": "", "sender": "갑", "text": "c"}], when)
assert st["by_sender"] == {"갑": 2, "을": 1} and st["undated"] == 1 and st["by_hour"][14] == 1 and st["by_hour"][9] == 1

md = logs.to_markdown("방", [M("갑", "줄1\n줄2")], when)
assert "## 2026-11-27" in md and "- 14:00 **갑**: 줄1\n  줄2" in md

with tempfile.TemporaryDirectory() as tmp:
    data = pathlib.Path(tmp)
    (data / "a.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in
                                          [M("나", "보냄"), M("갑", "답장 1"), M("갑", "답장 2", d="2026년 11월 28일")]), "utf-8")
    (data / "state.json").write_text(json.dumps({"sends": [], "rooms": {"a": {"me": "나"}}}), "utf-8")
    stand_in = NoBackend()
    b = Bridge(win=stand_in, data=data, config=data / "config.json")
    b._aliases = lambda aliases=None, open_only=True: []
    r = b.missed()
    assert [m["text"] for m in r["rooms"]["a"]["messages"]] == ["답장 1", "답장 2"]
    assert b.missed()["rooms"] == {}, "the catch-up point moved"
    (data / "big.jsonl").write_text("".join(json.dumps(M("갑", f"m{i}"), ensure_ascii=False) + "\n" for i in range(150)), "utf-8")
    short = b.missed("big", peek=True)
    assert short["rooms"]["big"]["omitted"] == 50 and "note" in short, "the cut must be visible"
    full = b.missed("big", peek=True, everything=True)["rooms"]["big"]
    assert full["omitted"] == 0 and len(full["messages"]) == 150 and full["messages"][0]["text"] == "m0"
    out = b.export("a", "2026-11-28", "2026-11-28")
    assert out["messages"] == 1 and pathlib.Path(out["path"]).read_text("utf-8").count("답장 2") == 1
    assert b.search("답장", rank=True)["hits"][0]["room"] == "a"
    assert b.stats()["rooms"]["a"]["messages"] == 3
    assert set(stand_in.calls) <= {"chat_windows", "open_room", "read_raw"}, stand_in.calls
print("agent-kakao logs check ok")

ics = logs.to_ics([{"room": "방", "kinds": ["deadline"], "due": "2026-11-28T15:00", "message": M("갑", "내일 3시, 보고서; 제출")},
                   {"room": "방", "kinds": ["event"], "due": "2026-12-03", "message": M("을", "12월 3일 회식")},
                   {"room": "방", "kinds": ["request"], "due": None, "message": M("을", "부탁해요")}])
assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.count("BEGIN:VEVENT") == 2, "undated items are left out"
assert "DTSTART:20261128T150000" in ics and "DTEND:20261128T160000" in ics
assert "DTSTART;VALUE=DATE:20261203" in ics and "DTEND;VALUE=DATE:20261204" in ics
assert r"SUMMARY:내일 3시\, 보고서\; 제출" in ics, "commas and semicolons are escaped"
print("agent-kakao ics check ok")

long_item = {"room": "방", "kinds": ["event"], "due": "2026-12-03", "message": M("을", "가" * 120)}
for line in logs.to_ics([long_item]).split("\r\n"):
    assert len(line.encode("utf-8")) <= 75, (len(line.encode("utf-8")), line[:20])
unfolded = logs.to_ics([long_item]).replace("\r\n ", "")
assert "가" * 60 in unfolded, "folding keeps the text whole"
print("agent-kakao ics folding check ok")
