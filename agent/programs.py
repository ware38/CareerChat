"""C 담당. 부족한 요건에 맞는 부트캠프와 인턴을 추천한다.

AI가 과정을 지어내지 않도록, 직접 정리한 목록(programs.json)에서 코드가 고른다.
  확인:  python -m agent.programs "데이터 분석" "SQL" "Python"      (직무, 부족한 요건들)
"""
import json
from datetime import date
from pathlib import Path

from agent.materials import _mentions

PROGRAMS = json.loads(Path(__file__).with_name("programs.json").read_text(encoding="utf-8"))["programs"]
MAX_EACH = 2
HEADER = "\n\n**부트캠프 · 인턴**\n"


def _is_open(program, today):
    """접수 마감 전이고 아직 시작하지 않은 과정."""
    end, start = program["recruit"][1], program["period"][0]
    return bool(end) and end >= today and (start is None or start > today)


def recommend(steps, role="", *, career=None, today=None):
    """[(과정, 도움이 되는 요건 이름들)]. 부족한 요건을 많이 채우는 과정, 모집 중인 과정 순서."""
    today = (today or date.today()).isoformat()

    def rank(kind, score):
        rows = [(p, [s["name"] for s in steps if _mentions(p, s["name"])]) for p in PROGRAMS if p["kind"] == kind]
        rows = [(score(p, covers), p, covers) for p, covers in rows]
        rows = [r for r in rows if r[0]]
        rows.sort(key=lambda r: (r[0], _is_open(r[1], today), r[1]["recruit"][1] or ""), reverse=True)
        return [(p, covers) for _, p, covers in rows[:MAX_EACH]]

    # 요건을 채우는 과정이 없으면 희망 직무와 관련된 과정을 찾는다
    camps = (rank("부트캠프", lambda p, covers: len(covers))
             or rank("부트캠프", lambda p, covers: _mentions(p, role)))
    if career == "경력" or not steps:
        return camps
    # 인턴은 희망 직무와 맞는지를 먼저 본다. 맞는 곳이 없으면 분야를 가리지 않는 일경험을 안내한다.
    interns = rank("인턴", lambda p, covers: len(covers) + 2 * _mentions(p, role))
    return camps + (interns or [(p, []) for p in PROGRAMS if p.get("general")])


def _day(text):
    return text.replace("-", ".")


def _line(program, covers, today):
    start, end = program["recruit"]
    if _is_open(program, today):
        when = f"**모집 중** (~{_day(end)})"
    elif end and end >= today:
        when = f"이미 시작한 과정, 접수 ~{_day(end)}"
    elif end:
        when = f"지난 모집 {_day(start) if start else ''}~{_day(end)}"
    else:
        when = "지난 모집 일정은 공식 안내에서 확인"
    helps = "도움 되는 요건: " + ", ".join(covers) if covers else "희망 직무와 관련된 과정"
    if program.get("general"):
        helps = "분야를 가리지 않고 지원 가능"
    return (f"- **{program['kind']}** [{program['name']}]({program['url']}) · {when}\n"
            f"    - {helps}\n    - 내용: {program['learn']} / 대상: {program['who']}")


def describe(rows, today=None):
    """추천 결과를 답변 끝에 붙일 문장으로 바꾼다."""
    if not rows:
        return ""
    today = (today or date.today()).isoformat()
    return (HEADER + "\n".join(_line(p, covers, today) for p, covers in rows)
            + "\n\n지난 모집을 참고한 추천이에요. 다음 모집 시기와 지원 자격은 공식 안내에서 꼭 확인하세요.")


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        sys.exit('사용법: python -m agent.programs "직무" "부족한 요건" ...')
    print(describe(recommend([dict(name=n) for n in sys.argv[2:]], sys.argv[1])).strip() or "맞는 과정이 없어요.")
