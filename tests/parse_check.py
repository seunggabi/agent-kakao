"""Run: python tests/parse_check.py. Edge cases of the pure text code: parsing KakaoTalk's copy, dates and times,
merging transcripts, comparing sent text, and the log helpers (ranking, due dates, stats, export, iCalendar)."""
import datetime

import fakes  # noqa: F401 - isolates HOME before agent_kakao is imported
from fakes import run_all

from agent_kakao import logs
from agent_kakao.messages import (clock_fits, export_tail, export_title, new_since, overview, parse, same_message,
                                  same_text, search_messages, truncated, when)


def M(text, sender="갑", date="2026년 11월 27일", time="오후 2:00"):
    return {"date": date, "time": time, "sender": sender, "text": text}


# --- parse ---

def test_parse_empty_copy_is_no_messages():
    assert parse("") == [] and parse("\n\n") == []


def test_parse_handles_cr_and_crlf_line_ends():
    msgs = parse("[갑] [09:00] 첫\r\n둘째\r[을] [09:01] 셋")
    assert [m["text"] for m in msgs] == ["첫\n둘째", "셋"]


def test_parse_reads_dashed_and_bare_date_lines():
    msgs = parse("--------------- 2026년 1월 2일 금요일 ---------------\n[갑] [AM 9:05] a\n2026년 1월 3일\n[을] [PM 1:00] b")
    assert [(m["date"], m["time"]) for m in msgs] == [("2026년 1월 2일", "AM 9:05"), ("2026년 1월 3일", "PM 1:00")]


def test_parse_drops_text_before_the_first_header():
    assert parse("머리말\n[갑] [09:00] 본문") == [{"date": "", "time": "09:00", "sender": "갑", "text": "본문"}]


def test_parse_keeps_blank_header_text_and_skips_blank_lines():
    msgs = parse("[갑] [09:00]\n\n   \n이어짐")
    assert msgs[0]["text"] == "\n이어짐"


def test_parse_takes_the_first_bracket_as_the_sender():
    assert parse("[갑] [09:00] [공지] 내용")[0] == {"date": "", "time": "09:00", "sender": "갑", "text": "[공지] 내용"}


def test_a_date_line_inside_a_message_starts_a_new_day():
    """KakaoTalk's copy cannot tell them apart; this pins the behavior the macOS word-joiner works around."""
    msgs = parse("[갑] [09:00] 첫 줄\n2026년 5월 5일\n[을] [09:01] 다음")
    assert msgs[0]["text"] == "첫 줄" and msgs[1]["date"] == "2026년 5월 5일"


# --- when ---

def test_when_twelve_oclock_rules():
    assert when(M("", time="오전 12:00")).hour == 0 and when(M("", time="오후 12:00")).hour == 12
    assert when(M("", time="AM 12:30")).hour == 0 and when(M("", time="PM 12:30")).hour == 12
    assert when(M("", time="PM 1:05")).hour == 13 and when(M("", time="0:05")).hour == 0


def test_when_without_a_time_is_unknown():
    assert when({"date": "2026년 11월 27일", "time": ""}) is None and when({}) is None


def test_when_an_impossible_date_or_time_is_unknown():
    for date, time in (("2026년 13월 40일", "14:00"), ("2026년 2월 30일", "10:00"), ("2026년 11월 29일", "25:99"),
                       ("2026년 11월 29일", "10:60")):
        assert when({"date": date, "time": time}) is None, (date, time)


def test_when_leap_day():
    assert when(M("", date="2028년 2월 29일", time="10:00")) == datetime.datetime(2028, 2, 29, 10, 0)


# --- new_since ---

def test_new_since_with_nothing_saved_returns_everything():
    cur = [M("a"), M("b")]
    assert new_since([], cur) == cur


def test_new_since_with_an_empty_copy_returns_nothing():
    assert new_since([M("a")], []) == []


def test_new_since_a_copy_unrelated_to_the_log_is_all_new():
    assert new_since([M("x"), M("y")], [M("a"), M("b")]) == [M("a"), M("b")]


def test_new_since_anchors_on_the_last_repeat_of_a_short_tail():
    saved = [M("a"), M("네")]
    cur = [M("네"), M("b"), M("a"), M("네"), M("c")]
    assert new_since(saved, cur) == [M("c")], "the latest match of the tail wins"


def test_new_since_does_not_guess_between_repeated_anchors():
    saved = [M("x"), M("y"), M("edited")]
    cur = [M("x"), M("y"), M("q"), M("x"), M("y"), M("new")]
    assert new_since(saved, cur) == cur, "two places fit the edited tail: keep everything rather than drop messages"


def test_new_since_anchors_an_edited_tail_on_a_unique_run():
    saved = [M("x"), M("y"), M("edited")]
    cur = [M("q"), M("x"), M("y"), M("fixed"), M("new")]
    assert new_since(saved, cur) == [M("fixed"), M("new")]



# --- #53: a time read inexactly (a hovered row) ---

def test_clock_fits_uses_each_reading_as_exact_or_a_bound():
    assert clock_fits("10:00", "own", "10:00", "own") and not clock_fits("10:00", "own", "10:01", "own")
    assert clock_fits("오전 7:29", "previous", "오전 7:30", "own"), "previous: sent no earlier"
    assert not clock_fits("오전 7:31", "previous", "오전 7:30", "own")
    assert clock_fits("10:05", "next", "10:00", "own") and not clock_fits("09:55", "next", "10:00", "own")
    assert clock_fits("오후 1:00", "previous", "13:30", None), "오후 and a 24-hour clock compare"
    assert clock_fits("10:00", "previous", "10:05", "next") and not clock_fits("10:06", "previous", "10:05", "next")
    assert not clock_fits("?", "previous", "10:00", "own")


def test_same_message_loosens_only_an_inexact_time():
    a, b = M("사진", time="10:00"), M("사진", time="10:05")
    assert same_message(a, "previous", b, "own") and same_message(b, "own", a, "previous")
    assert not same_message(a, "own", b, "own") and not same_message(a, None, b, None)
    assert not same_message(a, "previous", M("글", time="10:05"), "own"), "the text must still match"


def test_new_since_matches_a_hovered_tail_and_keeps_a_real_repeat():
    saved = [M("글", time="09:00"), M("사진", time="10:00"), M("사진", time="10:00")]
    cur = [M("글", time="09:00"), M("사진", time="10:00"), M("사진", time="10:05")]
    assert new_since(saved, cur) == [cur[-1]], "without sources the old behaviour: the hovered photo looks new"
    assert new_since(saved, cur, ["own", "own", "previous"], ["own", "own", "own"]) == []
    more = cur[:2] + [M("사진", time="10:05"), M("사진", time="10:05")]
    assert new_since(saved, more, ["own", "own", "previous"], ["own", "own", "next", "own"]) == [more[-1]]
    same = [M("네", time="10:00")]
    assert new_since(same, same + [M("네", time="10:02")], ["own"], ["own", "own"]) == [M("네", time="10:02")]



def test_new_since_a_loose_match_never_swallows_a_new_repeat():
    """Review of #58: the log ends with A read inexactly (previous); M is edited, and A is sent again much later.
    A loose size-1 match on the newest A would drop it."""
    x, m, a = M("x", time="09:00"), M("M", time="09:59"), M("A", time="09:59")
    cur = [x, M("M2", time="09:59"), M("A", time="10:00"), M("A", time="10:30")]
    fresh = new_since([x, m, a], cur, ["own", "own", "previous"], ["own", "own", "own", "own"])
    assert M("A", time="10:30") in fresh, fresh
    assert new_since([a], cur[2:], ["previous"], ["own", "own"]) == cur[2:], "keep_messages=1: no loose run of one"
    assert not clock_fits("09:59", "previous", "10:30", "own", 15)
    assert clock_fits("09:59", "previous", "10:12", "own", 15)
    # Unsent (a placeholder takes its place) and the same text sent again within 15 minutes: the resend is new.
    gone = M("삭제된 메시지입니다.", time="10:00")
    saved, cur = [x, M("A", time="10:00")], [x, gone, M("A", time="10:05")]
    assert new_since(saved, cur, ["own", "previous"], ["own", "own", "own"]) == [gone, cur[-1]]
    two = [M("A", time="10:00"), M("A", time="10:01")]
    assert new_since([a], two, ["previous"], ["own", "own"]) == two, "two loose places: keep both rather than drop one"


# --- same_text, truncated ---

def test_truncated_needs_490_characters_and_dots():
    assert truncated("가" * 487 + "...") and not truncated("가" * 486 + "...") and not truncated("가" * 600)


def test_same_text_ignores_word_joiners_and_outer_space():
    assert same_text("⁠[갑] [09:00] 인용\n 끝 ", "[갑] [09:00] 인용\n끝")


def test_same_text_cut_text_must_be_a_prefix():
    long = "가" * 600
    assert same_text(long[:500] + "...", long) and not same_text("나" * 500 + "...", long)
    assert not same_text("가" * 10 + "...", "가" * 20), "a short message ending in dots is not a cut"


# --- search and overview ---

def test_search_matches_sender_names_too():
    hits = search_messages([M("hi", sender="Kim"), M("x", sender="Lee")], "kim")
    assert [h["index"] for h in hits] == [0]


def test_search_context_zero_has_no_neighbors():
    hits = search_messages([M("a"), M("회의"), M("b")], "회의", context=0)
    assert hits[0]["before"] == [] and hits[0]["after"] == []


def test_overview_of_nothing():
    o = overview([])
    assert o["messages"] == 0 and o["advertising"] is False and o["last"] is None


def test_overview_ad_mark_only_counts_near_the_start():
    o = overview([M("(광고) 할인"), M("x" * 50 + "(광고)")])
    assert o["ad_messages"] == 1 and o["advertising"] is True, "half or more is advertising"


def test_overview_keeps_the_last_20_links_and_top_10_senders():
    msgs = [M(f"https://e.com/{i}", sender=f"s{i}") for i in range(30)]
    o = overview(msgs)
    assert len(o["links"]) == 20 and o["links"][-1] == "https://e.com/29" and len(o["senders"]) == 10


# --- logs helpers ---

def test_bm25_with_no_messages_or_no_terms():
    assert logs.bm25([], "회의") == [] and logs.bm25([M("회의")], "!!!") == []


def test_tokens_split_korean_into_pairs():
    assert logs.tokens("회의록 ok") == ["회의록", "회의", "의록", "ok"]


def test_due_date_impossible_minute_keeps_only_the_day():
    sent = datetime.datetime(2026, 11, 27, 14, 0)
    assert logs.due_date("내일 3시 75분", sent) == "2026-11-28"


def test_due_date_impossible_month_day_falls_back():
    sent = datetime.datetime(2026, 11, 27, 14, 0)
    assert logs.due_date("2월 30일 오후 2시", sent) == "2026-11-27T14:00", "the bad date is ignored, the time kept"


def test_due_date_explicit_minutes_and_evening():
    sent = datetime.datetime(2026, 11, 27, 9, 0)
    assert logs.due_date("저녁 7시 15분", sent) == "2026-11-27T19:15"
    assert logs.due_date("8시", sent) == "2026-11-27T08:00", "8 and later stay in the morning"


def test_todos_without_a_date_line_uses_now():
    now = datetime.datetime(2026, 11, 27, 9, 0)
    found = logs.todos([{"date": "", "time": "", "sender": "갑", "text": "내일 마감"}], when, now=now)
    assert found[0]["due"] == "2026-11-28" and found[0]["kinds"] == ["deadline"]


def test_todos_skip_long_dated_chatter_without_cues():
    long = "내일 " + "가" * 300
    assert logs.todos([M(long)], when) == []


def test_style_with_no_own_messages():
    assert logs.style([M("사진", sender="나"), M("안녕", sender="남")], "나") == {"messages": 0}


def test_style_ignores_media_and_files():
    st = logs.style([M("파일: a.pdf", sender="나"), M("동영상", sender="나"), M("좋아요!", sender="나")], "나")
    assert st["messages"] == 1 and st["exclaim"] == 1.0 and st["polite"] == 1.0


def test_stats_of_nothing_has_no_busiest_hour():
    st = logs.stats([], when)
    assert st["messages"] == 0 and st["busiest_hour"] is None


def test_in_range_open_ended():
    msgs = [M("a", date="2026년 11월 1일"), M("b", date="2026년 11월 20일"), {"date": "", "time": "", "sender": "x",
                                                                          "text": "c"}]
    assert [m["text"] for m in logs.in_range(msgs, when, start=datetime.date(2026, 11, 10))] == ["b"]
    assert [m["text"] for m in logs.in_range(msgs, when, end=datetime.date(2026, 11, 10))] == ["a"]
    assert len(logs.in_range(msgs, when)) == 3, "no range keeps undated ones too"


def test_markdown_for_undated_messages():
    md = logs.to_markdown("방", [{"date": "", "time": "09:00", "sender": "갑", "text": "a"}], when)
    assert "## (no date)" in md and "- 09:00 **갑**: a" in md


def test_jsonl_keeps_korean_readable():
    assert logs.to_jsonl([M("안녕")]).count("안녕") == 1


def test_ics_escapes_backslashes_and_newlines():
    ics = logs.to_ics([{"room": "방", "kinds": ["event"], "due": "2026-12-03",
                        "message": M("a\\b\n둘째")}], now=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc))
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:a\\\\b 둘째" in unfolded and "\\n둘째" in unfolded and "DTSTAMP:20260101T000000Z" in unfolded


def test_ics_fold_is_exactly_75_octets():
    line = "X" * 75
    assert logs._fold(line) == line and logs._fold(line + "Y") == line + "\r\n Y"


# --- KakaoTalk's own save (history_export): its header, and lining its end up with the window's copy ---

def _at(time, text, **kw):
    return M(text, **{"sender": "가나", "date": "2026년 11월 29일", "time": time, **kw})


def test_export_title_reads_the_header_line():
    raw = ("\ufeff독서모임(서울) 님과 카카오톡 대화\r\n저장한 날짜 : 2026-11-29 10:00:00\r\n\r\n"
           "--------------- 2026년 11월 29일 일요일 ---------------\r\n[가나] [오후 2:01] 안녕\r\n")
    assert export_title(raw) == "독서모임(서울)"
    assert parse(raw) == [_at("오후 2:01", "안녕")], "the header lines join no message"


def test_export_title_is_none_without_the_header():
    for raw in ("", "\r\n\r\n", "[가나] [오후 2:01] 안녕", "Talk with 가나\r\n", "독서모임 님과 대화\r\n"):
        assert export_title(raw) is None


def test_export_tail_swaps_in_the_window_copies():
    old_full, new_full = "나" * 600, "가" * 600
    new_cut = new_full[:500] + "..."
    exported = [_at("오후 1:00", old_full), _at("오후 1:01", "사진"), _at("오후 1:02", new_full)]
    window = [_at("오후 1:01", "사진"), _at("오후 1:02", new_cut)]
    assert export_tail(exported, window) == [exported[0], window[0], window[1]]


def test_export_tail_takes_messages_that_arrived_after_the_save():
    ms = [_at(f"오후 1:0{i}", f"글{i}") for i in range(7)]
    assert export_tail(ms[:5], ms[2:6]) == ms[:6]
    assert export_tail(ms[:4], ms[1:7]) == ms[:7], "three new ones still fit"


def test_export_tail_refuses_a_save_that_stops_short():
    ms = [_at(f"오후 1:0{i}", f"글{i}") for i in range(9)]
    assert export_tail(ms[:3], ms[2:9]) is None, "more than three past the save: it stopped short"
    assert export_tail([], ms[:1]) is None
    assert export_tail(ms[:3], [_at("오후 1:02", "글2", sender="다른")]) is None
    assert export_tail(ms[:3], [_at("오후 1:02", "글2", date="2026년 11월 30일")]) is None


def test_export_tail_lines_up_a_window_copy_without_its_date_line():
    ms = [_at(f"오후 1:0{i}", f"글{i}") for i in range(3)]
    window = [{**m, "date": ""} for m in ms[1:]]  # the copy started below the day's date line
    assert export_tail(ms, window) == ms[:1] + window
    assert export_tail(ms, [{**ms[2], "date": "", "sender": "다른"}]) is None


def test_export_tail_of_an_empty_window_keeps_the_export():
    ms = [_at("오후 1:00", "글")]
    assert export_tail(ms, []) == ms and export_tail([], []) == []


run_all(globals(), "parse")
