"""잡코리아 공개 공고 한 건 → 선택한 포지션의 B 파서 입력. DB 쓰기 없음."""
import argparse
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

ROOT = "https://www.jobkorea.co.kr"
AGENT = "CareerChat/1.0"
KST = timezone(timedelta(hours=9))


def identify(url):
    u = urlsplit(url)
    match = re.fullmatch(r"/Recruit/GI_Read/([0-9]+)/?", u.path, re.I)
    if u.scheme != "https" or u.netloc.lower() != "www.jobkorea.co.kr" or not match:
        raise ValueError("잡코리아 HTTPS 공고 링크를 확인하세요.")
    ids = parse_qs(u.query).get("positionId", [])
    if ids and (len(ids) != 1 or not re.fullmatch("[A-Za-z0-9_-]+", ids[0])):
        raise ValueError("positionId 오류")
    return match[1], ids[0] if ids else None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    number, selected = identify(url)
    url = f"{ROOT}/Recruit/GI_Read/{number}" + (f"?positionId={selected}" if selected else "")
    opener = build_opener(NoRedirect())

    def read(target):
        with opener.open(Request(target, headers={"User-Agent": AGENT}), timeout=20) as res:
            body = res.read(6000001)
            if len(body) > 6000000:
                raise ValueError("페이지 크기 제한 초과")
            return body.decode(res.headers.get_content_charset() or "utf-8")

    rules = RobotFileParser()
    rules.parse(read(ROOT + "/robots.txt").splitlines())
    if not rules.can_fetch(AGENT, url):
        raise PermissionError("robots.txt에서 수집을 허용하지 않습니다.")
    return read(url)


def _stream(soup):
    # HTML에 포함된 JSON 문자열만 읽는다. 스크립트 실행은 하지 않는다.
    for script in soup.select("script"):
        if script.text.startswith("self.__next_f.push([1,"):
            yield json.JSONDecoder().raw_decode(script.text.split("push(", 1)[1])[0][1]


def _rows(stream):
    for ref in set(re.findall(r'"htmlContent":"\$([a-f0-9]+)"', stream)):
        match = re.search(r"(?:^|\n)" + ref + r":T([0-9a-f]+),", stream)
        if not match:
            continue
        html = stream[match.end():].encode()[:int(match[1], 16)].decode()
        for table in BeautifulSoup(html, "html.parser").select("table"):
            rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"], recursive=False)]
                    for tr in table.select("tr")]
            if rows and rows[0] == ["모집부문", "담당업무", "자격요건", "근무지역"]:
                yield from (r for r in rows[1:] if len(r) == 4)


def inspect_page(html, url):
    number, selected = identify(url)
    soup = BeautifulSoup(html, "html.parser")
    stream = "".join(_stream(soup))
    start = stream.find('{"metadata":{"jobId":' + number + ',')
    if start < 0:
        raise ValueError("공고 ID 불일치 또는 페이지 형식 변경")
    data = json.JSONDecoder().raw_decode(stream[start:])[0]
    meta = data["metadata"]
    period = data["reception"]["applicationPeriod"]
    company = None
    for script in soup.select('script[type="application/ld+json"]'):
        item = json.loads(script.text)
        if isinstance(item, dict) and item.get("@type") == "JobPosting":
            company = item.get("hiringOrganization", {}).get("name")
            break
    positions = {}
    for match in re.finditer(r'\{"positionId":"[^"]+","positionTitle":', stream):
        obj = json.JSONDecoder().raw_decode(stream[match.start():])[0]
        positions[obj["positionId"]] = obj
    titles = []
    for match in re.finditer(r'"workFields":\[', stream):
        names = json.JSONDecoder().raw_decode(stream[match.end()-1:])[0]
        if len(names) == meta["positionCount"] and all(p["positionTitle"] in names for p in positions.values()):
            titles = names
            break
    return dict(number=number, selected=selected, company=company, title=meta["postingTitle"], titles=titles,
                count=meta["positionCount"], status=meta["statusType"], period=period,
                positions=positions, rows=list(_rows(stream)))


def prepare(page, row=None, now=None):
    selected = page["selected"]
    if row is None:
        matches = []
        for index in range(1, len(page["rows"]) + 1):
            try:
                matches.append(prepare(page, index, now))
            except RowMismatch:
                continue
        if len(matches) != 1:
            raise ValueError("상세표 일치 행이 없거나 여러 개입니다. 표와 --row를 확인하세요.")
        return matches[0]
    if selected not in page["positions"] or not 1 <= row <= len(page["rows"]):
        raise ValueError("선택한 positionId와 상세표 행 번호를 확인하세요.")
    p = page["positions"][selected]
    title = p["positionTitle"]
    role, _, area = title.partition("(")
    area = area.rstrip(")")
    label, duties, conditions, places = page["rows"][row-1]
    tokens = re.findall(r"[가-힣A-Za-z0-9]+", role)
    provinces = {"전남": "전라남도", "전북": "전북특별자치도", "경남": "경상남도", "경북": "경상북도",
                 "충남": "충청남도", "충북": "충청북도"}
    if not tokens or not all(t in label for t in tokens) or (
            area and area not in places and provinces.get(area, area) not in places):
        raise RowMismatch("포지션과 상세표의 직무 또는 지역이 일치하지 않습니다.")
    start, end = [datetime.fromisoformat(page["period"][k]).astimezone(KST)
                  if page["period"].get(k) else None for k in ("from", "to")]
    now = now or datetime.now(KST)
    closed = None
    if end and end < now:
        closed = True
    elif page["status"] == "POSTING" and start and start <= now and end:
        closed = False
    types = p["overview"]["employmentTypes"]
    employment = {"PERMANENT": "정규직", "CONTRACT": "계약직", "INTERN": "인턴"}.get(
        types[0]) if len(types) == 1 else None
    base = ROOT + "/Recruit/GI_Read/" + page["number"]
    raw = "\n".join(filter(None, [page["company"], title, employment, label,
                                  "[담당업무]", duties, "[자격요건 및 우대사항]", conditions]))
    return dict(source_site="jobkorea", source_posting_id=page["number"], source_url=base,
                company=page["company"], title=page["title"], selected_source_position_id=selected,
                application_start=start.date().isoformat() if start else None,
                deadline=end.date().isoformat() if end else None, is_closed=closed, raw_text=raw,
                position=dict(source_position_id=selected, position_title=title, role=role.strip(),
                              location=area or None, employment_type=employment,
                              source_url=base+"?positionId="+selected))


class RowMismatch(ValueError):
    pass


def to_posting(draft, parse_posting):
    data = draft.copy()
    pos = data.pop("position")
    result = parse_posting(data["raw_text"])
    if len(result["jobs"]) != 1:
        raise ValueError("한 포지션씩 추출해야 합니다.")
    job = result["jobs"][0]
    if not job.get("requirements") or any(not r.get("evidence") or r["evidence"] not in data["raw_text"]
                                         for r in job["requirements"]):
        raise ValueError("원문 근거 재검토 필요")
    data["company"] = data["company"] or result["company"]
    data["jobs"] = [{**job, **{k: v for k, v in pos.items() if v is not None}}]
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--html", type=Path)
    parser.add_argument("--row", type=int)
    args = parser.parse_args()
    page = inspect_page(args.html.read_text(encoding="utf-8") if args.html else fetch(args.url), args.url)
    print(page["company"], page["title"], "확인된 ID", len(page["positions"]), "/", page["count"])
    for pid, item in page["positions"].items():
        print(pid, item["positionTitle"])
    for n, info in enumerate(page["rows"], 1):
        print(n, info[0], info[-1])
    if page["selected"] or args.row is not None:
        draft = prepare(page, args.row)
        dest = Path("data/raw") / (page["number"] + "_" + page["selected"] + ".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        print("파서 입력 저장", dest)
