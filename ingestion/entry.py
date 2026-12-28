"""신입 지원 가능 표시가 있는 공고를 별도 큐로 수집한다. DB·모델 호출 없음."""
import argparse
from datetime import datetime
from pathlib import Path
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup

from ingestion.night import add_positions, KST
from ingestion.jobkorea import ROOT
from ingestion.core.collection import Busy, ScaleClient, blocked, counts, exclusive, read
from ingestion.crawl import checkpoint, links, process, queue

FOLDER = Path("data/raw/entry03")
ROLES = (
    "전산회계", "웹프로그래머", "무역사무원", "정보시스템", "인사총무팀", "전산 유지보수",
    "경리사무원", "소프트웨어 테스트", "생산기술", "정보통신", "영업사무", "웹퍼블리셔",
    "사무관리", "IT 기술지원", "물류사무", "네트워크 관리", "세무사무실", "DB 운영",
    "구매자재", "서버 관리", "회계사무소", "솔루션 개발", "경영관리팀", "응용프로그래머",
    "온라인 마케터", "전산 담당자", "해외영업팀", "정보보안 관제", "품질검사", "데이터 관리",
    "영업지원팀", "시스템 관리", "온라인MD", "소프트웨어 엔지니어", "재무회계팀", "ERP 운영",
    "총무사무원", "IT 헬프데스크", "식품 품질관리", "Java 개발자", "홍보 마케팅", "앱 개발자",
    "기술영업", "인프라 엔지니어", "공공기관 사무보조", "IT 서비스 운영", "금융사무", "반도체 엔지니어",
)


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


def entry_urls(html):
    for card in BeautifulSoup(html, "html.parser").select('[data-sentry-component="CardJob"]'):
        text = card.get_text(" ", strip=True)
        if re.search(r"신입|경력\s*무관", text) and not re.search(r"신입\s*(?:지원\s*)?불가|경력자만", text):
            yield from links(str(card))


def extend(items, groups, prior):
    seen = prior | {i["number"] for i in items}
    for group in groups:
        for row in group:
            if row["number"] not in seen:
                items.append(dict(number=row["number"], requested=row["requested"], status="pending"))
                seen.add(row["number"])


def show(keys, items, target):
    print(datetime.now(KST).strftime("%m-%d %H:%M"), f"신규 접수 중 원본 {len(keys)}/{target}",
          "공고", dict(counts(items)), flush=True)


def run(target, status=False):
    path = FOLDER / "queue.json"
    items = read(path) if path.exists() else []
    keys = set()
    add_positions(keys, FOLDER, items)
    show(keys, items, target)
    if status or len(keys) >= target:
        return
    prior = {r["number"] for p in FOLDER.parent.glob("*/queue.json") if p != path for r in read(p)}
    prior.update(p.name.split("_")[0] for p in (FOLDER.parents[1] / "processed").glob("*.reviewed.json"))
    path_search = FOLDER / "searches.json"
    searches = read(path_search) if path_search.exists() else {}
    items = [i for i in items if i["status"] != "pending" or i["number"] not in prior]
    extend(items, searches.values(), prior)
    checkpoint(path, items)
    pages_file = FOLDER / "pages.json"
    pages = read(pages_file) if pages_file.exists() else {}

    def jobs():
        for suffix in ("신입", "경력무관", "신입사원", "대졸신입"):
            for i in range(0, len(ROLES), 2):
                pair = [f"{role} {suffix}" for role in ROLES[i:i+2]]
                for page in range(1, 6):
                    for word in pair:
                        key = word if page == 1 else f"{word} #{page}"
                        if key not in searches and (page == 1 or page in pages.get(word, [])):
                            yield word, page, key

    words = jobs()
    client = ScaleClient()
    day = datetime.now(KST).date()
    while len(keys) < target:
        if blocked(items):
            raise SystemExit("접근 제한으로 수집 중단")
        if day != datetime.now(KST).date():
            day = datetime.now(KST).date()
            keys.clear()
            add_positions(keys, FOLDER, items)
            if len(keys) >= target:
                break
        pending = [i for i in items if i["status"] == "pending"]
        if not pending:
            for _ in range(2):
                job = next(words, None)
                if job is None:
                    break
                word, page, key = job
                if page == 1:
                    html = client.search(word)
                    pages[word] = sorted(set(page_numbers(html, word)))
                    checkpoint(pages_file, pages)
                else:
                    html = client._get(ROOT + "/Search/?" + urlencode({"stext": word, "Page_No": page}))
                urls = list(entry_urls(html))
                searches[key] = queue(urls) if urls else []
                checkpoint(path_search, searches)
                before = len(items)
                extend(items, [searches[key]], prior)
                checkpoint(path, items)
                print(key, "신규 공고", len(items)-before, flush=True)
            if job is None and not counts(items)["pending"]:
                print("검색어 소진")
                break
            continue
        batch = pending[:min(6, target-len(keys))]
        process(client, FOLDER, items, len(batch))
        add_positions(keys, FOLDER, batch)
        show(keys, items, target)
        if any(r["status"] == "pending" for r in batch) or blocked(items):
            raise SystemExit("수집 중단 · 접근 상태 확인 필요")
        if len(batch) >= 3 and all(r["status"] == "failed" for r in batch):
            raise SystemExit("연속 실패로 중단")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=500)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if args.target < 1:
        parser.error("목표는 양수여야 합니다.")
    FOLDER.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive(FOLDER):
            if args.status:
                print("중지 또는 완료")
            run(args.target, args.status)
    except Busy:
        print("실행 중")
        if args.status:
            run(args.target, True)
