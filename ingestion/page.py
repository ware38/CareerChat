"""저장한 HTML의 단일 JobPosting을 읽는다. 여러 포지션은 ID 매핑 후 별도 적재."""
import json
from datetime import date
from urllib.parse import urlsplit

from bs4 import BeautifulSoup


def _postings(value):
    if isinstance(value, list):
        for item in value:
            yield from _postings(item)
    elif isinstance(value, dict):
        types = value.get("@type", [])
        if types == "JobPosting" or isinstance(types, list) and "JobPosting" in types:
            yield value
        for key in ("@graph", "mainEntity"):
            if key in value:
                yield from _postings(value[key])


def from_html(html, url, parse_posting, *, is_closed=None):
    """parse_posting에는 B의 파서를 전달한다. 상태를 확인하지 못하면 추천에서 제외한다."""
    source = urlsplit(url)
    if source.scheme not in ("https", "http") or not source.hostname:
        raise ValueError("원문 URL을 확인하세요.")
    postings = []
    for script in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            postings.extend(_postings(json.loads(script.get_text())))
        except json.JSONDecodeError:
            continue
    if len(postings) != 1:
        raise ValueError("JobPosting이 한 건인 페이지가 필요합니다.")
    item = postings[0]
    identifier = item.get("identifier")
    if isinstance(identifier, dict):
        identifier = identifier.get("value")
    if identifier is None or not str(identifier).strip():
        raise ValueError("외부 공고 ID가 없습니다.")
    company = (item.get("hiringOrganization") or {}).get("name")
    description = BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ", strip=True)
    title = item.get("title")
    if not title or not description:
        raise ValueError("공고 제목이나 본문이 없습니다.")
    raw = "\n".join(filter(None, [company, title, description]))
    result = parse_posting(raw)
    if len(result["jobs"]) != 1:
        raise ValueError("포지션별 외부 ID를 확인해야 합니다.")
    job = dict(result["jobs"][0], position_title=title, source_position_id=str(identifier), source_url=url)
    deadline = item.get("validThrough")
    # 날짜만 명시한 경우에만 사용. 시각·시차가 있으면 수집처의 기준일을 따로 확인한다.
    deadline = date.fromisoformat(deadline).isoformat() if deadline and len(deadline) == 10 else None
    return dict(company=company or result["company"], title=title, raw_text=raw, jobs=[job],
                source_site=source.hostname, source_posting_id=str(identifier), source_url=url,
                deadline=deadline, is_closed=is_closed)
