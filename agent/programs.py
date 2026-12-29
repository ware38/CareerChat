"""C 담당. 부족한 요건에 맞는 부트캠프와 인턴을 추천한다.

AI가 과정을 지어내지 않도록, 직접 정리한 목록(programs.json)에서 코드가 고른다.
  확인:  python -m agent.programs "데이터 분석" "SQL" "Python"      (직무, 부족한 요건들)
"""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from agent.materials import _mentions

PROGRAMS = json.loads(Path(__file__).with_name("programs.json").read_text(encoding="utf-8"))["programs"]
MAX_EACH = 2
HEADER = "\n\n**부트캠프 · 인턴**\n"


def today_kst():
    return datetime.now(timezone(timedelta(hours=9))).date()


def _is_open(program, today):
    """접수 시작일과 마감일은 포함하되, 이미 개강한 과정은 제외한다."""
    begin, end = program["recruit"]
    start = program["period"][0]
    if (begin and today < begin) or (start and start <= today):
        return False
    return end >= today if end else bool(start)


def _is_recent(program, today):
    """마감 후 365일까지 안내한다. 마감일이 없으면 개강일부터 지난 과정으로 본다."""
    begin, end = program["recruit"]
    if (begin and today < begin) or (end and today <= end):
        return False
    last = end or program["period"][0]
    return bool(last) and 0 <= (date.fromisoformat(today) - date.fromisoformat(last)).days <= 365


def recommend(steps, role="", *, career=None, today=None):
    """[(과정, 도움이 되는 요건 이름들)]. 지금 지원할 수 있는 과정만 고르고, 하나도 없을 때만 최근에 끝난 과정 하나를 안내한다."""
    today = (today or today_kst()).isoformat()

    def rank(kind, score):
        rows = [(p, [s["name"] for s in steps if _mentions(p, s["name"])]) for p in PROGRAMS if p["kind"] == kind]
        rows = sorted(((score(p, covers), p["recruit"][1] or "", p, covers) for p, covers in rows if score(p, covers)),
                      key=lambda r: r[:2], reverse=True)
        found = [(p, covers) for _, _, p, covers in rows]
        return ([r for r in found if _is_open(r[0], today)][:MAX_EACH]
                or [r for r in found if _is_recent(r[0], today)][:1])

    # 요건을 채우는 과정이 없으면 희망 직무와 관련된 과정을 찾는다
    camps = (rank("부트캠프", lambda p, covers: len(covers))
             or rank("부트캠프", lambda p, covers: _mentions(p, role)))
    if career == "경력" or not steps:
        return camps
    # 인턴은 희망 직무와 맞는지를 먼저 본다. 맞는 곳이 없으면 분야를 가리지 않는 일경험을 안내한다.
    interns = rank("인턴", lambda p, covers: len(covers) + 2 * _mentions(p, role))
    return camps + (interns or [(p, []) for p in PROGRAMS if p.get("general")
                                and (_is_open(p, today) or _is_recent(p, today))])


def _day(text):
    return text.replace("-", ".")


def covered_topics(program, requirements):
    """공고 요건 중 과정에 실제 등록된 주제만 이력 예시와 로드맵에서 공유한다."""
    return [topic for topic in program["topics"]
            if any(_mentions({"topics": [topic]}, text) for text in requirements)]


def _line(program, covers, today):
    begin, end = program["recruit"]
    if begin and today < begin:
        when = f"{_day(begin)} 접수 예정"
    elif _is_open(program, today):
        when = f"**모집 중** (~{_day(end)})" if end else f"**{_day(program['period'][0])} 개강** (접수 마감은 공식 안내에서 확인)"
    elif end and end >= today:
        when = f"이미 시작한 과정, 접수 ~{_day(end)}"
    elif end:
        when = f"모집 종료 (~{_day(end)}), 다음 기수 확인"
    else:
        when = "모집 종료, 다음 기수 확인"
    topics = covered_topics(program, covers)
    helps = "공고와 겹치는 주제 · " + ", ".join(topics) if topics else "희망 직무와 관련된 과정"
    if program.get("general"):
        helps = "분야를 가리지 않고 지원 가능"
    return (f"- **{program['kind']}** [{program['name']}]({program['url']}) · {when}\n"
            f"    - {helps}\n    - 내용: {program['learn']} / 대상: {program['who']}")


def describe(rows, today=None):
    """추천 결과를 답변 끝에 붙일 문장으로 바꾼다."""
    if not rows:
        return ""
    today = (today or today_kst()).isoformat()
    return (HEADER + "\n".join(_line(p, covers, today) for p, covers in rows)
            + "\n\n모집 일정은 바뀔 수 있어요. 접수 기간과 지원 자격은 공식 안내에서 꼭 확인하세요.")


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        sys.exit('사용법: python -m agent.programs "직무" "부족한 요건" ...')
    print(describe(recommend([dict(name=n) for n in sys.argv[2:]], sys.argv[1])).strip() or "맞는 과정이 없어요.")
