"""C 담당. 자격증 이름을 찾고, 산업인력공단 MCP에서 공식 시험 일정을 조회한다.

AI에게 날짜를 고르게 하지 않는다. 공단이 돌려준 표를 코드가 직접 읽는다.
"""
import asyncio
import json
import re
from datetime import date
from pathlib import Path

HRDK_MCP = "https://openapi.hrdkorea.or.kr/mcp/qual"
PLAN_FILE = Path(__file__).with_name("exam_plan_2027.json")
QNET = "https://www.q-net.or.kr"
DATAQ = "https://www.dataq.or.kr"
KORCHAM = "https://license.korcham.net"
KACPTA = "https://license.kacpta.or.kr"

# 자격증 이름: 공식 사이트. Q-Net 시험만 산업인력공단 MCP로 일정을 조회한다.
SITES = {
    "정보처리산업기사": QNET, "정보처리기능사": QNET, "정보처리기사": QNET,
    "산업안전기사": QNET, "품질경영기사": QNET, "물류관리사": QNET, "공인노무사": QNET,
    "정보보안기사": "https://www.cq.or.kr",
    "빅데이터분석기사": DATAQ, "SQLD": DATAQ, "SQLP": DATAQ, "ADsP": DATAQ, "ADP": DATAQ,
    "컴퓨터활용능력": KORCHAM, "유통관리사": KORCHAM, "무역영어": KORCHAM,
    "전산회계": KACPTA, "전산세무": KACPTA,
}
PROFESSIONAL = {"물류관리사", "공인노무사"}  # 국가전문자격. 나머지 Q-Net 시험은 국가기술자격
# 부족한 기술을 공부할 때 참고할 자격증
RELATED = {"SQL": "SQLD", "데이터 분석": "ADsP", "엑셀": "컴퓨터활용능력", "Excel": "컴퓨터활용능력"}


def _contains(word, text):
    """영문 이름은 앞뒤에 다른 영문자가 붙지 않을 때만 찾는다. (SQL이 MySQL에 걸리지 않게)"""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text, re.I) is not None


def find_certificates(text):
    """문장에 이름이 나온 자격증."""
    return [name for name in SITES if _contains(name, text)]


def related_certificates(text):
    """기술 이름과 관련된 자격증."""
    return [cert for skill, cert in RELATED.items() if _contains(skill, text)]


async def _fetch(name, years):
    from mcp import Client
    category = "국가전문자격" if name in PROFESSIONAL else "국가기술자격"
    texts = []
    async with asyncio.timeout(40):
        async with Client(HRDK_MCP) as client:
            for year in years:
                result = await client.call_tool("get_exam_schedule", {
                    "qualificationName": name, "year": year, "category": category})
                if not result.is_error:
                    texts.append("\n".join(c.text for c in result.content if c.type == "text"))
    return texts


def fetch_schedule(name, years):
    """산업인력공단 MCP의 시험일정 도구를 연도마다 부른다. API 키와 요금이 필요 없다."""
    return asyncio.run(_fetch(name, years))


def parse_schedule(name, text):
    """공단이 준 표 → 필기 일정 목록. 제목의 종목명이 다르면 쓰지 않는다."""
    title = re.search(r"^#\s*(.+?)\s*\((?:종목코드\s*(\w+))?.*?(20\d\d)년", text, re.M)
    if not title or title[1] != name:
        return []
    # 종목 일정이 없으면 공단은 다른 등급(기술사 등)의 회차를 대신 보여준다. 섞이지 않게 버린다.
    if "개별 일정은 없고" in text:
        return []
    header, rows = None, []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = cells
            continue
        row = dict(zip(header, cells))
        apply_dates = re.findall(r"20\d\d-\d\d-\d\d", row.get("필기접수", ""))
        exam_dates = re.findall(r"20\d\d-\d\d-\d\d", row.get("필기시험", ""))
        # 시행 연도와 다른 날짜는 잘못된 자료로 본다
        if len(apply_dates) != 2 or not exam_dates or exam_dates[0][:4] != title[3]:
            continue
        rows.append(dict(round=(title[3], row.get("회차")), exam_code=title[2],
                         registration_start=apply_dates[0], registration_end=apply_dates[1],
                         exam_date=exam_dates[0]))
    return rows


def plan_rounds(name, path=PLAN_FILE):
    """사람이 공식 공고와 대조한 일정. 확인 표시(verified)가 없으면 쓰지 않는다."""
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan["verified"] is not True or name not in plan["certificates"]:
        return []
    item_plan = plan["certificates"][name]
    return [dict(item, round=(item["exam_date"][:4], str(i)), exam_code=item_plan["exam_code"],
                 source_url=plan["source_url"]) for i, item in enumerate(item_plan["rounds"], 1)]


def pick_rounds(rows, today):
    """시험이 남은 회차를 한 건씩 고른다. 정기접수를 쓰고, 끝났으면 남은 추가접수를 쓴다."""
    now, rounds = today.isoformat(), {}
    for row in sorted(rows, key=lambda r: r["registration_start"]):
        if row["exam_date"] < now:
            continue
        chosen = rounds.get(row["round"])
        if chosen is None or chosen["registration_end"] < now <= row["registration_end"]:
            rounds[row["round"]] = row
    return sorted(rounds.values(), key=lambda r: r["exam_date"])


def get_schedules(name, today=None, fetch=fetch_schedule, plan=plan_rounds):
    """자격증 하나의 다가오는 필기 일정. 확인하지 못하면 날짜가 null인 한 건을 준다."""
    today = today or date.today()
    rows = []
    if SITES[name] == QNET:
        try:
            for text in fetch(name, (today.year, today.year + 1)):
                rows += parse_schedule(name, text)
        except Exception as error:  # 일정 조회가 실패해도 준비 계획은 보여준다
            print(f"[일정 조회 실패] {name}: {type(error).__name__}")
    # MCP에 없는 연도만 공고에서 확인한 일정으로 채운다
    years = {r["exam_date"][:4] for r in rows}
    rows += [r for r in plan(name) if r["exam_date"][:4] not in years]
    keys = ("exam_code", "registration_start", "registration_end", "exam_date")
    found = [dict(name=name, **{k: r[k] for k in keys}, source_url=r.get("source_url", SITES[name]))
             for r in pick_rounds(rows, today)]
    return found or [dict(name=name, **dict.fromkeys(keys), source_url=SITES[name])]


if __name__ == "__main__":
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else "정보처리기사"
    if target not in SITES:
        sys.exit("지원하는 자격증: " + ", ".join(SITES))

    def fetch_and_show(name, years):
        texts = fetch_schedule(name, years)
        print("--- 공단이 보낸 원문 ---", *texts, "--- 읽은 결과 ---", sep="\n\n")
        return texts

    print(json.dumps(get_schedules(target, fetch=fetch_and_show), ensure_ascii=False, indent=2))
