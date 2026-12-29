"""C 담당. 활동을 마쳤다고 가정하고 직무 적합도를 다시 계산해 목표까지의 계획을 세운다.

점수를 따로 정하지 않는다. 활동을 이력에 더한 뒤 B의 assess_fit을 다시 부르므로 기준이 바뀌어도 함께 바뀐다.
"""
import re
import time
from datetime import date
from functools import lru_cache

from agent.certificates import find_certificates
from agent.programs import PROGRAMS, _is_open, _line
from agent.fit import assess_fit
from agent.materials import _mentions
from agent.resume import apply, rows_from
from rag.skill_match import requirement

GOAL = 80
MAX_STEPS = 6
LONG = ("부트캠프", "인턴")  # 몇 달씩 걸리므로 한 계획에 하나씩만 넣는다
PROJECT_SIZE = 2  # 프로젝트 하나에 함께 담을 역량 수
# 같은 폭으로 오르면 부담이 적은 활동부터 권한다
EASY = {"자격증": 0, "부트캠프": 1, "인턴": 2, "교육": 3, "프로젝트": 4}
# 신입이 바로 준비할 수 있는 자격증만 권한다. 경력이 있어야 응시하는 SQLP·ADP·CISSP 등은 뺀다.
# 역량과 점수는 A의 certification_scores 표를 쓴다.
ENTRY = {"SQLD", "ADsP", "DAsP", "빅데이터분석기사", "리눅스마스터 2급", "네트워크관리사 2급", "정보처리기사", "정보처리산업기사",
         "AWS Certified Cloud Practitioner", "AWS Certified Solutions Architect - Associate", "Azure Fundamentals",
         "GCP Cloud Digital Leader", "KCNA", "HashiCorp Terraform Associate", "CCNA", "AICE Associate"}
# 활동 하나로 증명하기 어려운 태도 요건. 활동을 지어내지 않고 남은 요건으로만 보여준다.
ATTITUDE = re.compile(r"의사\s*소통|소통|커뮤니케이션|성실|책임감|협업|협력|원만|태도|열정|적극|긍정|꼼꼼|마인드|관심|인성|임팩트|의지|의욕|자세")


@lru_cache(maxsize=1)
def _load_certificates(period):
    from database.connection import connect

    try:
        with connect() as db:
            return tuple((r["cert_name"], r["skill_id"], r["score"]) for r in db.execute(
                "SELECT cert_name, skill_id, score FROM certification_scores WHERE status='active' ORDER BY cert_id"))
    except Exception as error:
        print(f"[자격증 점수표 조회 실패] {type(error).__name__}")
        return ()


def certificate_table():
    """A의 자격증 점수표. 10분에 한 번만 DB에서 읽고, 읽지 못하면 자격증 점수 없이 계속한다."""
    return _load_certificates(int(time.time() // 600))


def _key(name):
    return "".join(name.casefold().split())


def _short_name(cert):
    return cert.partition(" (")[0]


def certificate_points(names, table):
    """자격증 이름들 → {역량 코드: (점수, 자격증)}. 같은 역량은 최고점 하나만 쓴다. (A의 certificate_scores와 같은 규칙)"""
    held, found = {_key(n) for n in names}, {}
    for cert, code, points in table:
        if held & {_key(cert), _key(_short_name(cert)), _key(cert.partition(" (")[2].rstrip(")"))} - {""}:
            if points > found.get(code, (0, ""))[0]:
                found[code] = (points, cert)
    return found


def _assess(checks, profile):
    """가상의 자격증까지 반영해 B의 계산을 부른다."""
    table = certificate_table() if profile.get("certificates") else ()
    return assess_fit(checks, dict(profile, _cert_scores=certificate_points(profile.get("certificates") or [], table))).items


def score(checks, profile, assess=None):
    """[(역량, 점수)]와 평균(%). 증명할 이력이 없는 역량은 0점이다."""
    items = [(" ".join(getattr(i, "evidence", i.name).split()).lstrip("·•▪◦ㆍ*- "), i.points or 0)
             for i in (assess or _assess)(checks, profile)]
    return items, round(sum(p for _, p in items) / len(items), 1) if items else None


def _row(kind, name, skills, output=False, months=None):
    return dict(type=kind, name=name, skills=skills, months=months, output=output)


def _length(period):
    """모집 자료에 적힌 활동 기간(개월). 시작이나 끝을 모르면 None."""
    start, end = period
    return round((date.fromisoformat(end) - date.fromisoformat(start)).days / 30, 1) if start and end else None


def _proves(activity):
    """팀 기준에서 100점까지 줄 수 있는 활동인지. 인턴은 3개월 이상일 때만 그렇다."""
    row = activity["rows"][0]
    return row["output"] or activity["kind"] == "자격증" or activity["kind"] == "인턴" and (row["months"] or 0) >= 3


def add(profile, activities):
    """활동을 모두 마친 가상의 프로필. 실제 프로필은 바꾸지 않는다."""
    return apply(profile, rows_from(profile) + [row for a in activities for row in a["rows"]])


def after(checks, profile, activities, assess=None):
    """활동을 마친 뒤의 [(역량, 점수)]와 평균. 배우기만 한 활동으로는 50점을 넘지 않는다.

    요건 문장에 '직접', '학습해 본'이 있으면 수료 기록도 직접 한 것처럼 읽힐 수 있어 상한을 둔다.
    """
    def points(chosen):
        return [p for _, p in score(checks, add(profile, chosen), assess)[0]]

    items, rate = score(checks, profile, assess)
    if rate is None:
        return items, rate
    proof = points([a for a in activities if _proves(a)])
    done = [(name, max(p, q, min(50, r))) for (name, p), q, r in zip(items, proof, points(activities))]
    return done, round(sum(p for _, p in done) / len(done), 1)


def _texts(names):
    """활동 문장에 넣을 요건. 선택·나열 표현이 있으면 B의 계산이 여러 작업으로 나누므로 풀어 쓴 문장도 만든다."""
    plain = [" ".join(re.sub(r"[;\n·ㆍ•*]", " ", n).split()) for n in names]
    loose = [" ".join(re.sub(r"또는|혹은|및|[/,()]|(?<=[가-힣])(?:하고|했고|하며)\s", " ", n).split()) for n in plain]
    return [plain] if plain == loose else [plain, loose]


def _rows(kind, name, names, output=False, months=None):
    return [_row(kind, name, texts, output, months) for texts in _texts(names)]


def _is_attitude(name):
    return bool(ATTITUDE.search(name)) and not re.search(r"[A-Za-z]{2}", name)  # 'Git을 활용한 협업'은 기술이다


def _learning(items, today):
    """아직 0점인 역량을 배우는 활동. 과정이 다루는 주제가 요건에 나오면 관련 교육으로 본다."""
    low = [name for name, points in items if points == 0 and not _is_attitude(name)]
    for p in PROGRAMS:
        covers = [name for name in low if "자격증" not in name and _mentions(p, name)]
        if covers:
            details = _line(p, [], today).split("\n")
            yield dict(kind=p["kind"], title=p["name"], open=_is_open(p, today), url=p["url"],
                       rows=_rows(p["kind"], p["name"], covers, months=_length(p["period"])),
                       info=details[0].split(") · ", 1)[-1] + "  \n" + details[-1].strip("- "))
    table = certificate_table() if low else ()
    for name in low:
        codes = requirement(name.casefold()).skills
        certs = find_certificates(name) + [_short_name(c) for c, code, _ in table if code in codes and _short_name(c) in ENTRY]
        for cert in dict.fromkeys(certs):
            yield dict(kind="자격증", title=f"{cert} 취득", rows=[_row("자격증", cert, [])], open=False,
                       info="시험 일정과 응시 자격은 공식 사이트에서 확인하세요.", url=None)
        if "자격증" not in name:
            yield dict(kind="교육", title=f"관련 교육 수료: {_short(name)}", open=False, url=None,
                       rows=_rows("강의", "관련 교육", [name]),
                       info="수료증이 나오는 온라인 교육이나 전공 수업이면 돼요. 위의 참고 자료로 먼저 시작해 보세요.")


def _short(name):
    return name if len(name) <= 25 else name[:25] + "…"


def _project(names):
    return dict(kind="프로젝트", title=" + ".join(map(_short, names)), open=False, url=None,
                rows=_rows("프로젝트", "직접 완성한 팀 과제", names, True),
                info="위 역량을 직접 써서 결과물을 완성하세요. 수업, 부트캠프, 공모전에서 한 것만 인정해요.")


def _candidates(checks, profile, steps, items, today, assess):
    """지금 상태에서 할 수 있는 활동과 오르는 폭. 오르지 않는 활동은 뺀다."""
    before = sum(p for _, p in items)

    def gain(activity):
        return sum(p for _, p in after(checks, profile, steps + [activity], assess)[0]) - before

    found = []
    for activity in _learning(items, today):
        found.append((gain(activity), activity))
    # 배운 적이 있는 역량(50점)만 프로젝트로 완성한다. 0점에서 바로 프로젝트를 권하지 않는다.
    ready = dict.fromkeys(name for name, points in items if 0 < points < 100)
    ready = [name for name in ready if gain(_project([name])) > 0]
    if ready:
        activity = _project(ready[:PROJECT_SIZE])
        found.append((gain(activity), activity))
    found = [r for r in found if r[0] > 0]
    found.sort(key=lambda r: (-r[0], not r[1]["open"], EASY[r[1]["kind"]]))
    return [activity for _, activity in found]


def make_plan(checks, profile, goal=GOAL, *, today=None, assess=None):
    """목표에 닿을 때까지 가장 많이 오르는 활동을 차례로 고른다. 평가할 역량이 없으면 None."""
    today = (today or date.today()).isoformat()
    items, rate = score(checks, profile, assess)
    if rate is None:
        return None
    steps, others, now, current = [], [], items, rate
    while current < goal and len(steps) < MAX_STEPS:
        found = _candidates(checks, profile, steps, now, today, assess)
        if not steps:
            others = [a for a in found if a["kind"] not in ("프로젝트", "교육")]
        used = {s["kind"] for s in steps if s["kind"] in LONG}
        found = [a for a in found if a["kind"] not in used]
        if not found:
            break
        steps.append(found[0])
        now, reached = after(checks, profile, steps, assess)
        steps[-1] = dict(found[0], after=reached, gain=round(reached - current, 1))
        current = reached
    chosen = {s["title"] for s in steps}
    others = [dict(a, gain=round(after(checks, profile, [a], assess)[1] - rate, 1))
              for a in others if a["title"] not in chosen][:3]
    return dict(goal=goal, before=rate, after=current, items=items, steps=steps, others=others,
                left=[name for name, points in now if points < 100])
