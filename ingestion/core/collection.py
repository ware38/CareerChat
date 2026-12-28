"""공통 수집 큐, 모드별 검색어와 진행 상태 관리."""
import json
import os
import re
import time
from collections import Counter
from contextlib import contextmanager
from http.client import IncompleteRead, RemoteDisconnected
from itertools import zip_longest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from ingestion.jobkorea import JobKorea


def checkpoint(path, items):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def counts(items):
    return Counter(i["status"] for i in items)


def blocked(items):
    return any(i.get("reason") in ("HTTP 401", "HTTP 403", "HTTP 429")
               or "robots.txt" in i.get("reason", "") for i in items)


class Busy(Exception):
    pass


@contextmanager
def exclusive(folder, wait=False):
    with (folder / "scale.lock").open("a+b") as lock:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (PermissionError, BlockingIOError) as exc:
                if not wait:
                    raise Busy from exc
                items = read(folder / "queue.json") if (folder / "queue.json").exists() else []
                print("다른 수집 작업 실행 중 · 종료 시 이어받기", dict(counts(items)), flush=True)
                time.sleep(60)
        yield


class ScaleClient(JobKorea):
    def _get(self, url):
        try:
            return super()._get(url)
        except (IncompleteRead, RemoteDisconnected, TimeoutError, ConnectionResetError):
            # 절단된 응답은 버리고 기존 요청 간격을 지킨 뒤 한 번만 다시 읽는다.
            time.sleep(5)
            return super()._get(url)


@contextmanager
def awake():
    if os.name != "nt":
        yield
        return
    from ctypes import windll
    set_state = windll.kernel32.SetThreadExecutionState
    if not set_state(0x80000001):
        raise OSError("자동 절전 방지 설정 실패")
    try:
        yield
    finally:
        set_state(0x80000000)


def prepare(folder, groups=(), *, entry=False):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "queue.json"
    previous = [r for p in sorted(folder.parent.glob("*/queue.json"))
                if p != path for r in read(p)]
    seen = {r["number"] for r in previous if r["status"] in ("done", "review")}
    if entry:
        # 신입 큐는 기존 큐의 미처리 건도 제외하고 검수한 공고도 다시 받지 않는다.
        seen = {r["number"] for r in previous}
        seen.update(p.name.split("_")[0] for p in (folder.parents[1] / "processed").glob("*.reviewed.json"))
    items = [r for r in (read(path) if path.exists() else [])
             if r["status"] != "pending" or r["number"] not in seen]
    seen.update(r["number"] for r in items)
    backlog = [r for r in previous if r["status"] == "pending"]
    batches = groups if entry else zip_longest(*groups, backlog)
    for row in batches:
        for r in row:
            if not r or r["number"] in seen:
                continue
            number = r["number"]
            if not number.isascii() or not number.isdigit():
                raise ValueError("공고 번호 오류")
            items.append(dict(number=number, requested=r["requested"], status="pending"))
            seen.add(number)
    checkpoint(path, items)
    return items


KEYWORDS = ("회계 신입", "마케팅 인턴", "인사 신입", "물류 신입", "영업관리 신입", "경영기획 신입",
            "재무 인턴", "품질관리 신입", "구매 신입", "무역 신입", "인사 인턴", "경영지원 신입",
            "생산관리 신입", "디자인 인턴", "해외영업 신입", "세무회계 신입", "퍼포먼스 마케터",
            "경영지원 인턴", "물류관리 신입", "인사총무", "영업지원 신입", "재무회계 신입")


ROLES = (
    "전산직", "세무회계", "백엔드 개발자", "영업지원", "데이터 분석", "인사총무",
    "정보보호", "물류관리", "클라우드", "마케팅", "공공기관 전산", "경영지원",
    "DBA", "구매관리", "프론트엔드", "해외영업", "공기업 전산", "경영기획",
    "데이터 엔지니어", "재무회계", "시스템 엔지니어", "콘텐츠 마케터", "소프트웨어 개발",
    "품질관리", "데이터베이스", "생산관리", "AI 개발자", "HR", "서비스 기획", "무역사무",
    "웹 개발", "디자이너", "IT 운영", "SCM", "모바일 개발", "회계", "네트워크",
    "퍼포먼스 마케팅", "공공기관", "인사", "IT 인프라", "일반행정", "보안관제", "영업관리",
    "풀스택", "재무", "전산관리", "물류", "개발자", "브랜드 마케팅", "데이터 사이언티스트",
    "경리", "시스템 운영", "자재관리", "QA 테스트", "수출입", "반도체 SW", "시각디자인",
    "임베디드", "사무행정", "DevOps", "전략기획", "IT 컨설팅", "채용담당", "서버 엔지니어",
    "회계감사", "자바 개발", "구매", "빅데이터", "품질보증", "금융 IT", "세무", "ERP 개발",
)


EXTRA_ROLES = (
    "재무팀", "경영기획팀", "무역관리", "생산계획", "공기업 신입", "자금관리",
    "전략기획", "수출입관리", "공정관리", "인사팀", "공공기관 사무", "재무관리",
    "예산관리", "해외무역", "생산관리팀", "품질보증팀", "공공기관 행정", "재무기획",
    "사업기획", "수출관리", "생산운영", "인사관리", "공공기관 연구원", "자금팀",
    "사업전략", "수입관리", "공정기술", "인사기획", "공기업 인턴", "재무분석",
    "경영관리", "통관", "생산기획", "구매팀", "공공기관 체험형", "재경팀",
    "경영전략", "무역영어", "자재구매", "품질경영", "공공기관 전산직", "FP&A",
    "관리회계", "무역사무원", "SCM 기획", "총무팀", "연구행정", "자금운용",
    "재무회계팀", "경영분석", "포워딩", "구매기획", "인사운영", "품질검사",
)


ENTRY_ROLES = (
    "전산회계", "웹프로그래머", "무역사무원", "정보시스템", "인사총무팀", "전산 유지보수",
    "경리사무원", "소프트웨어 테스트", "생산기술", "정보통신", "영업사무", "웹퍼블리셔",
    "사무관리", "IT 기술지원", "물류사무", "네트워크 관리", "세무사무실", "DB 운영",
    "구매자재", "서버 관리", "회계사무소", "솔루션 개발", "경영관리팀", "응용프로그래머",
    "온라인 마케터", "전산 담당자", "해외영업팀", "정보보안 관제", "품질검사", "데이터 관리",
    "영업지원팀", "시스템 관리", "온라인MD", "소프트웨어 엔지니어", "재무회계팀", "ERP 운영",
    "총무사무원", "IT 헬프데스크", "식품 품질관리", "Java 개발자", "홍보 마케팅", "앱 개발자",
    "기술영업", "인프라 엔지니어", "공공기관 사무보조", "IT 서비스 운영", "금융사무", "반도체 엔지니어",
)


def keywords(folder):
    previous = {key for path in folder.parent.glob("*/searches.json") if path.parent != folder
                for key in read(path)}
    terms = [*KEYWORDS, *(f"{role} {suffix}" for suffix in (
        "신입", "인턴", "대기업", "중견기업", "경력무관", "정규직", "채용", "서울",
        "경기", "부산", "대전", "울산", "대구", "인천", "세종") for role in ROLES)]
    terms.extend(f"{role} {suffix}".strip() for suffix in (
        "", "신입", "인턴", "경력무관", "중견기업", "대기업", "정규직",
        "서울", "경기", "부산", "대전", "울산") for role in EXTRA_ROLES)
    return (k for k in dict.fromkeys(terms) if k not in previous)


def page_numbers(html, keyword):
    """현재 검색어에 대해 실제로 노출된 2~5페이지 링크만 사용한다."""
    for a in BeautifulSoup(html, "html.parser").select('[data-sentry-component="Pagination"] a[href]'):
        url = urlsplit(a["href"])
        query = parse_qs(url.query)
        page = query.get("Page_No", [])
        if (not url.scheme and not url.netloc and url.path in ("", "/Search/")
                and query.get("stext") == [keyword] and len(page) == 1 and page[0] in "2345"
                and len(page[0]) == 1):
            yield int(page[0])


def search_tasks(folder, searches, pages, entry):
    """검색 이력에 없는 검색어와 실제로 노출된 신입 검색 페이지만 반환한다."""
    if not entry:
        for word in keywords(folder):
            if word not in searches:
                yield word, 1, word
        return
    for suffix in ("신입", "경력무관", "신입사원", "대졸신입"):
        for i in range(0, len(ENTRY_ROLES), 2):
            pair = [f"{role} {suffix}" for role in ENTRY_ROLES[i:i+2]]
            for page in range(1, 6):
                for word in pair:
                    key = word if page == 1 else f"{word} #{page}"
                    if key not in searches and (page == 1 or page in pages.get(word, [])):
                        yield word, page, key


def add_positions(keys, folder, items):
    from ingestion.publish_backend import active_issue
    for row in items:
        if row["status"] != "done":
            continue
        for filename in row.get("files", []):
            if Path(filename).name != filename:
                raise ValueError("잘못된 원본 이름")
            draft = read(folder / filename)
            if not active_issue(draft):
                keys.add((draft["source_site"], draft["source_posting_id"], draft["selected_source_position_id"]))


def inventory(root):
    from ingestion.publish_backend import active_issue
    keys = set()
    for path in (root / "processed").glob("*.reviewed.json"):
        data = read(path)
        if not active_issue(data):
            for job in data["jobs"]:
                keys.add((data["source_site"], data["source_posting_id"], job["source_position_id"]))
    for path in (root / "raw").glob("*/queue.json"):
        if path.parent.name not in {"it_priority", "business_priority", "reuse01"}:
            add_positions(keys, path.parent, read(path))
    return keys
