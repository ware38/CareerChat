"""잡코리아 공개 공고 한 건 → 선택한 포지션의 B 파서 입력. DB 쓰기 없음."""
import argparse
from hashlib import sha256
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlencode
from time import monotonic, sleep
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


class JobKorea:
    def __init__(self):
        self.opener = build_opener(NoRedirect())
        self.rules = None
        self.last = None

    def _read(self, target):
        with self.opener.open(Request(target, headers={"User-Agent": AGENT}), timeout=20) as res:
            body = res.read(6000001)
            if len(body) > 6000000:
                raise ValueError("페이지 크기 제한 초과")
            return body.decode(res.headers.get_content_charset() or "utf-8")

    def _get(self, url):
        if self.rules is None:
            lines = self._read(ROOT + "/robots.txt").splitlines()
            self.rules = RobotFileParser()
            self.rules.parse(lines)
        if not self.rules.can_fetch(AGENT, url):
            raise PermissionError("robots.txt에서 수집을 허용하지 않습니다.")
        delay = max(3, self.rules.crawl_delay(AGENT) or 0)
        if self.last is not None:
            sleep(max(0, self.last + delay - monotonic()))
        try:
            return self._read(url)
        finally:
            self.last = monotonic()

    def search(self, keyword):
        return self._get(ROOT + "/Search/?" + urlencode({"stext": keyword}))

    def fetch(self, url):
        number, selected = identify(url)
        return self._get(f"{ROOT}/Recruit/GI_Read/{number}" + (f"?positionId={selected}" if selected else ""))


def fetch(url):
    return JobKorea().fetch(url)


def _stream(soup):
    # HTML에 포함된 JSON 문자열만 읽는다. 스크립트 실행은 하지 않는다.
    for script in soup.select("script"):
        if script.text.startswith("self.__next_f.push([1,"):
            yield json.JSONDecoder().raw_decode(script.text.split("push(", 1)[1])[0][1]


def _details(stream):
    # Next.js T 레코드는 바이트 길이 뒤에 개행 없이 다음 레코드가 올 수 있다.
    raw = stream.encode()
    refs = set(re.findall(rb'"htmlContent":"\$([a-f0-9]+)"', raw))
    header = re.compile(rb"([a-f0-9]+):T([0-9a-f]+),")
    pos = 0
    while pos < len(raw) and refs:
        match = header.match(raw,pos)
        if match:
            pos = match.end() + int(match[2],16)
            if match[1] in refs and pos <= len(raw):
                refs.remove(match[1])
                yield BeautifulSoup(raw[match.end():pos].decode(),"html.parser")
        else:
            end = raw.find(b"\n",pos)
            if end < 0:
                break
            pos = end+1


def table_rows(detail):
    for table in detail.select("table"):
        rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"], recursive=False)]
                for tr in table.select("tr") if tr.find_parent("table") is table]
        if not rows:
            continue
        headers = [re.sub(r"\s+", "", h) for h in rows[0]]
        def column(names):
            return next((i for i,h in enumerate(headers) if h in names), None)
        role = column(("모집부문","모집분야","모집직무","직무","채용분야","포지션","포지션명"))
        duties = column(("담당업무","주요업무","업무내용","직무내용"))
        area = column(("근무지역","근무지","근무장소"))
        required = column(("자격요건","지원자격","필수요건","자격요건및우대사항","지원자격및우대사항"))
        preferred = column(("우대사항","우대조건","우대요건"))
        if role is None or required is None:
            continue
        for row in rows[1:]:
            if len(row) != len(headers) or not row[role] or not row[required]:
                continue
            conditions = row[required]
            if preferred is not None and row[preferred]:
                conditions += "\n[우대사항] " + row[preferred]
            yield [row[role],row[duties] if duties is not None else "",conditions,
                   row[area] if area is not None else ""]


def _location(work):
    """근무지 주소에서 시도와 시군구만 남긴다. 여러 지역이면 임의로 고르지 않는다."""
    locations = set()
    aliases = {"경기도":"경기", "충청남도":"충남", "충청북도":"충북",
               "경상남도":"경남", "경상북도":"경북", "전라남도":"전남",
               "전라북도":"전북", "전북특별자치도":"전북", "제주특별자치도":"제주",
               "강원도":"강원", "강원특별자치도":"강원", "세종특별자치시":"세종"}
    work = work or {}
    for entry in (work.get("workplace") or work).get("locationAttributes") or []:
        address = (entry.get("address") or entry.get("fullAddress") or "").strip()
        parts = address.removeprefix("대한민국").split()
        if not parts:
            continue
        region = aliases.get(parts[0], re.sub(r"(특별시|광역시)$","",parts[0]))
        if region not in "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주".split():
            continue
        result = [region]
        for part in parts[1:3]:
            if not re.fullmatch(r"[가-힣]+[시군구]",part):
                break
            result.append(part)
        locations.add(" ".join(result))
    return next(iter(locations)) if len(locations)==1 else None


def _split_rows(page, rows):
    if len(rows)<2:
        return page
    parent, = page["positions"]
    positions = {}
    for label,duties,conditions,place in rows:
        role = re.sub(r"\s*\(\s*(?:경력|신입)[^()]*\)\s*$","",label).strip()
        if not role or role not in page["titles"][0]:
            raise ValueError("직무 표와 모집 직무명이 일치하지 않아 검토 필요")
        # 표 순서가 달라져도 같은 직무에 동일한 내부 식별자를 사용한다.
        pid = parent+"_"+sha256(role.encode()).hexdigest()[:16]
        if pid in positions:
            raise ValueError("중복 직무명으로 분리 불가")
        positions[pid] = dict(page["positions"][parent], positionTitle=role,
                              section=[label,"[담당업무]",duties,"[자격요건 및 우대사항]",conditions],
                              place=place)
    return dict(page,positions=positions,count=len(positions),selected=None,rows=rows,
                legacy_text="",titles=[p["positionTitle"] for p in positions.values()])


def _legacy(stream, number, read_frame):
    """별도 포지션 번호가 없는 단일 직무는 공고의 jobHubId로 구별한다."""
    start = stream.find('{"base":{"jobHubId":')
    if start < 0 or read_frame is None:
        raise ValueError("공고 ID 불일치 또는 페이지 형식 변경")
    data = json.JSONDecoder().raw_decode(stream[start:])[0]
    common, base = data["extension"]["common"], data["base"]
    if str(common["jobId"]) != number or common.get("crawlBlocked") or base["deleted"]:
        raise ValueError("공고 ID 불일치 또는 수집 제한")
    overview = base["overview"]
    recruitment = overview["recruitment"]
    fields = recruitment["workFields"]
    if len(fields) != 1 or not fields[0].strip():
        raise ValueError("단일 모집 직무 확인 필요")
    frame = re.search(r'"src":"(/Recruit/GI_Read_Comt_Ifrm\?Gno=' + number +
                      r'&isHiringCenter=(?:true|false)&hideMapView=(?:true|false))"', stream)
    if not frame:
        raise ValueError("공고 번호와 일치하는 상세 페이지 없음")
    body = BeautifulSoup(read_frame(ROOT + frame[1]), "html.parser")
    text = body.get_text("\n", strip=True)
    images = [i["src"] for i in body.select("img[src]")]
    if len(text) < 100 and not images:
        raise ValueError("상세 본문 부족")
    pid = base["jobHubId"]
    types = [e["employmentType"] for e in overview["employments"]]
    pos = dict(positionTitle=fields[0], overview={"employmentTypes":types},workCondition=base.get("workCondition"))
    page = dict(number=number, selected=pid, company=base["post"]["postingCompanyName"],
                always=recruitment.get("alwaysHire"), close_on_hire=recruitment.get("closeOnHire"),
                posted_until=base["post"].get("postingEndAt"),
                title=base["title"], titles=fields, count=1, status=base["statusType"],
                period={"from":recruitment.get("applicationStartAt"),"to":recruitment.get("applicationEndAt")},
                positions={pid:pos}, rows=[], legacy_text=text if len(text)>=100 else "",
                image_urls=images, images=len(images), legacy=True)
    return _split_rows(page,list(table_rows(body)))


def company_type(stream):
    values = set(re.findall(r'"companyTypeName"\s*:\s*"([^"\\]{1,40})"', stream))
    return values.pop() if len(values) == 1 else None


def inspect_page(html, url, read_frame=None):
    number, selected = identify(url)
    soup = BeautifulSoup(html, "html.parser")
    stream = "".join(_stream(soup))
    start = stream.find('{"metadata":{"jobId":' + number + ',')
    if start < 0:
        return dict(_legacy(stream, number, read_frame), company_size=company_type(stream))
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
    details = list(_details(stream))
    options = data["reception"].get("applicationOption") or {}
    home = (options.get("homepageApplicationOption") or {}).get("url")
    text = "\n".join(d.get_text("\n",strip=True) for d in details)
    return dict(number=number, selected=selected, company=company, title=meta["postingTitle"], titles=titles,
                always=data["reception"].get("alwaysHire"),close_on_hire=data["reception"].get("closeOnHire"),
                homepage=home, description=text, company_size=company_type(stream),
                image_urls=[i["src"] for d in details for i in d.select("img[src]")],
                count=meta["positionCount"], status=meta["statusType"], period=period,
                positions=positions, images=sum(len(d.select("img")) for d in details),
                rows=[row for d in details for row in table_rows(d)])


def prepare(page, row=None, now=None):
    selected = page["selected"]
    if selected not in page["positions"]:
        raise ValueError("선택한 포지션 ID가 없습니다.")
    pos = page["positions"][selected]
    if re.fullmatch(r"(?:홈페이지|온라인|이메일|즉시|자사양식)지원(?:하기)?",
                    re.sub(r"\s+", "", pos.get("positionTitle") or "")):
        raise ValueError("지원 방식이 직무명으로 표시됨. 상세 모집분야 확인 필요")
    if pos.get("section"):
        return _draft(page,pos["positionTitle"],pos["place"],pos["section"],now)
    if page.get("single_text") and page["count"] == 1:
        draft = _draft(page,page["positions"][selected]["positionTitle"],None,
                       [page["title"],page["single_text"]],now)
        if page.get("detail_url"):
            draft["position"]["source_url"] = page["detail_url"]
        return draft
    if page.get("legacy_text"):
        title = page["positions"][selected]["positionTitle"]
        return _draft(page, title, None, [page["title"],page["legacy_text"]],now)
    if row is None:
        if not page["rows"] and page.get("images"):
            raise ValueError("인식 가능한 상세표 없음. 이미지 및 OCR 검토 필요")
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
    return _draft(page, role, area, [label,"[담당업무]", duties, "[자격요건 및 우대사항]", conditions],now)


def _draft(page, role, area, lines, now):
    selected = page["selected"]
    p = page["positions"][selected]
    title = p["positionTitle"]
    start, end = [datetime.fromisoformat(page["period"][k]).astimezone(KST)
                  if page["period"].get(k) else None for k in ("from", "to")]
    now = now or datetime.now(KST)
    if end and end.date().isoformat()=="2070-01-01":
        end = None
    posted_until = page.get("posted_until")
    expired = posted_until and datetime.fromisoformat(posted_until).astimezone(KST) <= now
    ongoing = page.get("always") is True or page.get("close_on_hire") is True
    closed = None
    if expired or (end and end <= now) or page["status"] in ("CLOSED","EXPIRED"):
        closed = True
    elif page["status"] == "POSTING" and start and start <= now and (end or ongoing):
        closed = False
    types = p["overview"]["employmentTypes"]
    employment = {"PERMANENT": "정규직", "CONTRACT": "계약직", "INTERN": "인턴"}.get(
        types[0]) if len(types) == 1 else None
    base = ROOT + "/Recruit/GI_Read/" + page["number"]
    raw = "\n".join(filter(None, [page["company"], title, employment, *lines]))
    return dict(source_site="jobkorea", source_posting_id=page["number"], source_url=base,
                company=page["company"], title=page["title"], selected_source_position_id=selected,
                company_size=page.get("company_size"),
                application_start=start.date().isoformat() if start else None,
                deadline=end.date().isoformat() if end else None, is_closed=closed, raw_text=raw,
                position=dict(source_position_id=selected, position_title=title, role=role.strip(),
                              location=area or _location(p.get("workCondition")), employment_type=employment,
                              source_url=base if page.get("legacy") else base+"?positionId="+selected))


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
