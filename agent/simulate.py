"""C 담당. 활동을 마쳤다고 가정하고 직무 적합도를 다시 계산해 목표까지의 계획을 세운다.

점수를 따로 정하지 않는다. 활동을 이력에 더한 뒤 B의 analyze_skills를 다시 부른다. 요건의 충족 여부까지
새로 판정하므로, 활동을 실제 이력에 추가하고 다시 분석한 점수와 같다.
"""
import re
import time
from datetime import date
from functools import lru_cache

from agent.certificates import find_certificates
from agent.conditions import DURATION
from agent.programs import PROGRAMS, _is_open, _is_recent, _line, covered_topics, today_kst
from agent.resume import apply, rows_from, with_level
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


def assessor(job):
    """같은 공고를 다른 이력으로 다시 분석하는 함수. 공고는 처음 분석한 것을 쓰고 DB를 다시 읽지 않는다."""
    from agent.analysis import analyze_skills
    from agent.fit import Competency

    def assess(checks, profile):
        names = profile.get("certificates") or []
        track = profile.get("career") if profile.get("career") in ("신입", "경력") else "공통"
        # checks는 이미 지원 전형에 맞는 요건만 남긴 것이라 모두 그 전형의 요건으로 다시 넣는다
        needs = [dict(kind=c["kind"], name=c["name"], evidence=c["evidence"], applies_to=track) for c in checks]
        source = dict(dict(posting_job_id=0, company="", role=""), **(job or {}), requirements=needs)
        reply = analyze_skills(source["posting_job_id"], include_fit=True, job=source, profile=dict(
            profile, _cert_scores=certificate_points(names, certificate_table() if names else ())))
        return [Competency(i["name"], i["score"], i["reason"], i["check_index"], i["evidence"])
                for i in (reply.get("fit") or {}).get("items", [])]

    return assess


def score(checks, profile, assess=None):
    """[(역량, 점수)]와 평균(%). 증명할 이력이 없는 역량은 0점이다."""
    items = [(" ".join(getattr(i, "evidence", i.name).split()).lstrip("·•▪◦ㆍ*- "), i.points or 0)
             for i in (assess or assessor(None))(checks, profile)]
    return items, round(sum(p for _, p in items) / len(items), 1) if items else None


def _row(kind, name, skills, output=False, months=None):
    return dict(type=kind, name=name, skills=skills, months=months, output=output)


def _length(period):
    """모집 자료에 적힌 활동 기간(개월). 시작이나 끝을 모르면 None."""
    start, end = period
    return round((date.fromisoformat(end) - date.fromisoformat(start)).days / 30, 1) if start and end else None


def add(profile, activities):
    """활동을 모두 마친 가상의 프로필. 실제 프로필은 바꾸지 않는다."""
    return apply(profile, rows_from(profile) + [row for a in activities for row in a["rows"]])


def after(checks, profile, activities, assess=None):
    """활동을 마친 뒤의 [(역량, 점수)]와 평균. 실제 이력에 같은 내용을 추가했을 때의 점수다."""
    return score(checks, add(profile, activities), assess)


# 배우기만 한 활동에 요건의 '직접 구축' 같은 말을 옮기면 해 본 것처럼 읽히므로 뺀다
DID = re.compile(r"직접|본인|담당|결과물|구현|구축|제작|배포|작성|완성|출시|제출|납품|수상")


def _texts(names, learning=False):
    """이력의 '배우거나 쓴 기술' 칸에 적을 말. 쉼표는 칸을 나누므로 쓰지 않는다.

    '또는', '및'이 있으면 B의 계산이 작업을 나누거나 보류하므로 풀어 쓴 문장을 먼저 쓴다.
    """
    def tidy(pattern, text):
        text = re.sub(DID, " ", text) if learning else text
        return " ".join(re.sub(pattern, " ", text).split())

    loose = [tidy(r"또는|혹은|및|[;\n·ㆍ•*/,()]|(?<=[가-힣])(?:하고|했고|하며)\s", n) for n in names]
    plain = [tidy(r"[;\n·ㆍ•*,]", n) for n in names]
    return [[t for t in texts if t] for texts in ([loose] if loose == plain else [loose, plain])]


def _rows(kind, name, names, output=False, months=None):
    """활동 하나를 이력 한 줄로 적는 방법들. 화면에 보여주고 실제로 추가할 때도 이 한 줄을 쓴다."""
    return [[_row(kind, name, texts, output, months)] for texts in _texts(names, not output)]


def _can_plan(name):
    # 실제 경력 기간과 학력은 가상의 활동으로 채우지 않는다. 원래 평가 항목과 분모는 유지한다.
    if DURATION.search(name) or re.search(r"학사|석사|박사|학위|학력|대졸|졸업", name):
        return False
    return not ATTITUDE.search(name) or bool(re.search(r"[A-Za-z]{2}", name))  # 'Git을 활용한 협업'은 기술이다


def _learning(items, today, career=None):
    """아직 0점인 역량을 배우는 활동. 과정이 다루는 주제가 요건에 나오면 관련 교육으로 본다."""
    low = [name for name, points in items if points == 0]
    skills = [name for name in low if "자격증" not in name]
    for p in PROGRAMS:
        if career == "경력" and p["kind"] == "인턴" or not (_is_open(p, today) or _is_recent(p, today)):
            continue
        # SQL 과정에 'SQL 및 Oracle RAC 운영 경험' 전체를 이력으로 옮기지 않는다.
        covers = covered_topics(p, skills)
        if covers:
            details = _line(p, [], today).split("\n")
            yield dict(kind=p["kind"], title=p["name"], open=_is_open(p, today), url=p["url"],
                       ways=[[_row(p["kind"], p["name"], covers, months=_length(p["period"]))]],
                       info=details[0].split(") · ", 1)[-1] + "  \n" + details[-1].strip("- "))
    # 자격증은 50점인 역량을 100점으로 올리기도 한다
    lacking = [name for name, points in items if points < 100]
    table = certificate_table() if lacking else ()
    for name in lacking:
        codes = requirement(name.casefold()).skills
        certs = [with_level(c, name) for c in find_certificates(name)] + [_short_name(c) for c, code, _ in table if code in codes and _short_name(c) in ENTRY]
        for cert in dict.fromkeys(certs):
            yield dict(kind="자격증", title=f"{cert} 취득", ways=[[_row("자격증", cert, [])]], open=False,
                       info="시험 일정과 응시 자격은 공식 사이트에서 확인하세요.", url=None)
        if name in low and "자격증" not in name:
            yield dict(kind="교육", title=f"관련 교육 수료: {_short(name)}", open=False, url=None,
                       ways=_rows("강의", "관련 교육", [name]),
                       info="수료증이 나오는 온라인 교육이나 전공 수업이면 돼요. 위의 참고 자료로 먼저 시작해 보세요.")


def _short(name):
    return name if len(name) <= 25 else name[:25] + "…"


def _project(names):
    return dict(kind="프로젝트", title=" + ".join(map(_short, names)), open=False, url=None,
                ways=_rows("프로젝트", "직접 완성한 팀 과제", names, True),
                info="위 역량을 직접 써서 결과물을 완성하세요. 수업, 부트캠프, 공모전에서 한 것만 인정해요.")


def _candidates(checks, profile, steps, items, today, assess):
    """지금 상태에서 할 수 있는 활동과 오르는 폭. 오르지 않는 활동은 뺀다."""
    before = sum(p for _, p in items)

    def best(activity):
        """이력에 적는 방법 중 점수가 가장 잘 나오는 것을 고른다."""
        done = [dict(activity, rows=rows) for rows in activity["ways"]]
        gains = [sum(p for _, p in after(checks, profile, steps + [a], assess)[0]) - before for a in done]
        return max(gains), done[gains.index(max(gains))]

    targets = [(name, points) for name, points in items if _can_plan(name)]
    found = [best(activity) for activity in _learning(targets, today, profile.get("career"))]
    # 배운 적이 있는 역량(50점)만 프로젝트로 완성한다. 0점에서 바로 프로젝트를 권하지 않는다.
    ready = dict.fromkeys(name for name, points in targets if 0 < points < 100)
    ready = [name for name in ready if best(_project([name]))[0] > 0]
    if ready:
        found.append(best(_project(ready[:PROJECT_SIZE])))
    found = [r for r in found if r[0] > 0]
    found.sort(key=lambda r: (-r[0], not r[1]["open"], EASY[r[1]["kind"]]))
    return [activity for _, activity in found]


def make_plan(checks, profile, goal=GOAL, *, job=None, today=None, assess=None):
    """목표에 닿을 때까지 가장 많이 오르는 활동을 차례로 고른다. 평가할 역량이 없으면 None."""
    today, assess = (today or today_kst()).isoformat(), assess or assessor(job)
    items, rate = score(checks, profile, assess)
    if rate is None:
        return None
    steps, others, now, current = [], [], items, rate
    while current < goal and len(steps) < MAX_STEPS:
        found = _candidates(checks, profile, steps, now, today, assess)
        if not steps:
            others = [a for a in found if a["kind"] not in ("프로젝트", "교육")]
        used = {s["kind"] for s in steps if s["kind"] in LONG}
        # 모집이 끝난 과정은 계획에 넣지 않고 '다른 활동'에서 다음 기수로만 안내한다
        found = [a for a in found if a["kind"] not in used and (a["open"] or a["kind"] not in LONG)]
        if not found:
            break
        steps.append(found[0])
        now, reached = after(checks, profile, steps, assess)
        steps[-1] = dict(found[0], after=reached, gain=round(reached - current, 1))
        current = reached
    chosen = {s["title"] for s in steps}
    others = [dict(a, gain=round(after(checks, profile, [a], assess)[1] - rate, 1))
              for a in sorted(others, key=lambda a: a["kind"] in LONG and not a["open"]) if a["title"] not in chosen][:3]
    return dict(goal=goal, before=rate, after=current, items=items, steps=steps, others=others,
                left=[name for name, points in now if points < 100])
