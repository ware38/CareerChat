"""접수 중인 고유 원본 포지션 기준 야간 수집. LLM, 임베딩 및 DB 쓰기 없음."""
import argparse
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from time import sleep
from urllib.error import HTTPError

from ingestion.crawl import checkpoint, links, process, queue
from ingestion.core.collection import awake, prepare, read, Busy, ScaleClient, blocked, counts, exclusive
from ingestion.jobkorea import KST
from ingestion.publish_backend import active_issue

KEYWORDS = ("회계 신입", "마케팅 인턴", "인사 신입", "물류 신입", "영업관리 신입", "경영기획 신입",
            "재무 인턴", "품질관리 신입", "구매 신입", "무역 신입", "인사 인턴", "경영지원 신입",
            "생산관리 신입", "디자인 인턴", "해외영업 신입", "세무회계 신입", "퍼포먼스 마케터",
            "경영지원 인턴", "물류관리 신입", "인사총무", "영업지원 신입", "재무회계 신입")


ROOT = Path("data")
FOLDER = ROOT / "raw/night01"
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


def keywords():
    previous = {key for path in FOLDER.parent.glob("*/searches.json") if path.parent != FOLDER
                for key in read(path)}
    terms = [*KEYWORDS, *(f"{role} {suffix}" for suffix in (
        "신입", "인턴", "대기업", "중견기업", "경력무관", "정규직", "채용", "서울",
        "경기", "부산", "대전", "울산", "대구", "인천", "세종") for role in ROLES)]
    terms.extend(f"{role} {suffix}".strip() for suffix in (
        "", "신입", "인턴", "경력무관", "중견기업", "대기업", "정규직",
        "서울", "경기", "부산", "대전", "울산") for role in EXTRA_ROLES)
    return (k for k in dict.fromkeys(terms) if k not in previous)


def add_positions(keys, folder, items):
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


def show(keys, items, target):
    print(datetime.now(KST).strftime("%m-%d %H:%M"), f"누적 접수 중 원본 {len(keys)}/{target}",
          "야간 공고", dict(counts(items)), flush=True)


def run(target):
    path = FOLDER / "searches.json"
    searches = read(path) if path.exists() else {}
    items = prepare(FOLDER, searches.values())
    keys = inventory(ROOT)
    day = datetime.now(KST).date()
    client = ScaleClient()
    todo = iter(k for k in keywords() if k not in searches)
    show(keys, items, target)
    while len(keys) < target:
        if blocked(items):
            raise SystemExit("접근 제한 기록으로 중단합니다.")
        if day != datetime.now(KST).date():
            day = datetime.now(KST).date()
            keys = inventory(ROOT)
            if len(keys) >= target:
                break
        pending = [r for r in items if r["status"] == "pending"]
        if not pending:
            for _ in range(6):
                word = next(todo, None)
                if word is None:
                    break
                try:
                    urls = list(links(client.search(word)))
                except (HTTPError, PermissionError):
                    raise
                except (OSError, HTTPException) as exc:
                    print(word, type(exc).__name__, flush=True)
                    sleep(30)
                    continue
                searches[word] = queue(urls) if urls else []
                checkpoint(path, searches)
                print("검색", word, len(searches[word]), flush=True)
            items = prepare(FOLDER, searches.values())
            if word is None and not counts(items)["pending"]:
                print("검색어 소진")
                break
            continue
        batch = pending[:min(12, target-len(keys))]
        process(client, FOLDER, items, len(batch))
        add_positions(keys, FOLDER, batch)
        show(keys, items, target)
        if any(i["status"] == "pending" for i in batch):
            raise SystemExit("수집 도중 중단되었습니다. 접근 권한을 확인하세요.")
        if len(batch) >= 5 and all(i["status"] == "failed" for i in batch):
            sleep(120)
    show(keys, items, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=4000)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    FOLDER.mkdir(parents=True, exist_ok=True)
    if args.status:
        try:
            with exclusive(FOLDER):
                print("중지 또는 완료")
        except Busy:
            print("실행 중")
        path = FOLDER / "queue.json"
        show(inventory(ROOT), read(path) if path.exists() else [], args.target)
    else:
        with awake(), exclusive(FOLDER, wait=True):
            run(args.target)
