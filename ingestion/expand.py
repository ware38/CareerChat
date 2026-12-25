"""기존 미수집 공고와 신규 IT 검색 결과를 합쳐 공고 번호별로 한 번씩 수집한다."""
import argparse
import json
import os
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from itertools import zip_longest
from pathlib import Path

from ingestion.crawl import JobKorea, checkpoint, links, process, queue


KEYWORDS = (
    "데이터 엔지니어", "백엔드 신입", "데이터 분석가", "개발 인턴", "SQL 개발자",
    "DBA", "데이터 사이언티스트", "AI 인턴", "서버 개발자", "풀스택 신입",
    "웹 개발자 신입", "머신러닝 엔지니어", "Spring Boot", "Python 개발자",
    "데이터 분석 신입", "소프트웨어 QA", "DevOps", "클라우드 엔지니어",
    "프론트엔드 개발자", "보안관제 신입", "시스템 엔지니어 신입", "빅데이터 개발자",
    "서비스 기획 인턴", "LLM 개발자", "컴퓨터 비전", "DB 엔지니어",
    "데이터 인턴", "데이터 분석가 인턴", "BI 엔지니어", "데이터 플랫폼", "데이터 모델링",
    "Oracle DBA", "MySQL DBA", "PostgreSQL", "데이터베이스 관리자", "ETL 개발",
    "Java 신입", "백엔드 인턴", "프론트엔드 인턴", "React 개발자", "Vue 개발자",
    "Node.js 개발자", "TypeScript", "풀스택 개발자", "웹개발 인턴", "프로그래머 신입",
    "AI 엔지니어 신입", "딥러닝 연구원", "자연어처리", "생성형 AI", "AI 서비스 개발",
    "AI 에이전트", "MLOps", "데이터 라벨링 관리", "추천 시스템", "시계열 분석",
    "클라우드 인턴", "AWS 엔지니어", "리눅스 서버", "인프라 운영", "Kubernetes",
    "네트워크 엔지니어", "정보보안 신입", "전산직 신입", "사내 전산", "IT 기술지원",
    "앱 개발 신입", "안드로이드 개발", "iOS 개발", "Flutter 개발자", "모바일 앱 개발",
    "게임 QA", "테스트 자동화", "소프트웨어 테스트", "QA 엔지니어", "게임 클라이언트",
    "임베디드 SW", "펌웨어 개발", "C++ 개발자", "로봇 소프트웨어", "스마트팩토리 개발",
    "ERP 개발자", "MES 개발자", "금융 IT", "솔루션 개발 신입", "IT 컨설팅 인턴",
    "프로덕트 매니저 인턴", "데이터 기획", "서비스 운영 인턴", "UX 리서치", "IT 기획 신입",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def progress(folder):
    path = folder / "queue.json"
    counts = Counter(r["status"] for r in read(path)) if path.exists() else Counter()
    total = sum(counts.values())
    done = total - counts["pending"]
    print(datetime.now().strftime("%m-%d %H:%M"), f"처리 {done}/{total}", dict(counts), flush=True)
    return done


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


def overnight(folder, target, after=0, ocr=False):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "overnight.lock").open("a+b") as lock, awake():
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        path = folder / "queue.json"
        print(f"야간 수집 목표 {target}건, 기존 작업 {after}건 처리까지 대기", flush=True)
        while progress(folder) < after:
            if not path.exists() or time.time() - path.stat().st_mtime > 900:
                raise SystemExit("기존 작업의 진행 기록이 없습니다. 실행 창을 확인하세요.")
            time.sleep(30)
        time.sleep(3)
        if path.exists() and any(r.get("reason") in ("HTTP 401", "HTTP 403", "HTTP 429")
                                 or "robots.txt" in r.get("reason", "") for r in read(path)):
            raise SystemExit("접근 제한이 기록되어 수집을 중단합니다.")
        expand(folder, target, ocr=ocr)
        progress(folder)


def prepare(folder, groups=()):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "queue.json"
    previous = [r for p in sorted(folder.parent.glob("*/queue.json"))
                if p != path for r in read(p)]
    seen = {r["number"] for r in previous if r["status"] in ("done", "review")}
    items = [r for r in (read(path) if path.exists() else [])
             if r["status"] != "pending" or r["number"] not in seen]
    seen.update(r["number"] for r in items)
    backlog = [r for r in previous if r["status"] == "pending"]
    for row in zip_longest(*groups, backlog):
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


def expand(folder, target, offline=False, ocr=False):
    items = prepare(folder)
    print("기존 목록에서 이어받을 공고", sum(r["status"] == "pending" for r in items), flush=True)
    if offline:
        return
    client = JobKorea()
    remaining = target - sum(r["status"] != "pending" for r in items)
    if remaining <= 0:
        print("목표 처리 건수에 도달했습니다.")
        return
    if remaining > sum(r["status"] == "pending" for r in items):
        saved = folder / "searches.json"
        groups = read(saved) if saved.exists() else {}
        for keyword in KEYWORDS:
            if keyword not in groups:
                urls = list(links(client.search(keyword)))
                groups[keyword] = queue(urls) if urls else []
                checkpoint(saved, groups)
                print(keyword, len(groups[keyword]), flush=True)
        items = prepare(folder, groups.values())
    if any(not r["number"].isascii() or not r["number"].isdigit() for r in items):
        raise ValueError("공고 번호 오류")
    process(client, folder, items, remaining, ocr=ocr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=350, help="이미 처리한 건을 포함한 누적 공고 수")
    parser.add_argument("--prepare", action="store_true", help="로컬 목록만 정리")
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--overnight", action="store_true", help="Windows 자동 절전 방지")
    parser.add_argument("--after", type=int, default=0, help="기존 작업이 지정 건수를 처리하면 시작")
    parser.add_argument("--status", action="store_true", help="현재 처리 건수만 확인")
    args = parser.parse_args()
    if args.target < 1:
        parser.error("target은 1 이상이어야 합니다.")
    if args.after < 0 or args.after >= args.target or (args.after and not args.overnight):
        parser.error("--after는 야간 모드에서 목표보다 작게 지정하세요.")
    folder = Path("data/raw/it04")
    try:
        if args.status:
            progress(folder)
        elif args.overnight and not args.prepare:
            overnight(folder, args.target, args.after, args.ocr)
        else:
            expand(folder, args.target, args.prepare, args.ocr)
    except OSError as exc:
        raise SystemExit(f"수집 중단. 같은 명령으로 재개 가능 ({exc})") from None
