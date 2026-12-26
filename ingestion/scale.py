"""기존 공고를 제외한 추가 수집. DB 쓰기와 유료 모델 호출 없이 중단 지점부터 재개한다."""
import argparse
import os
import re
import time
from collections import Counter
from contextlib import contextmanager
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path

from ingestion.expand import JobKorea, awake, checkpoint, links, prepare, process, queue, read

FOLDER = Path("data/raw/it06")
PRIORITY = (
    "대기업 IT", "공공기관 전산", "중견기업 개발자", "데이터 엔지니어 신입", "대기업 개발자",
    "공기업 전산", "데이터베이스 엔지니어", "IT 채용연계형 인턴", "DBA 신입", "공공기관 IT",
    "금융권 IT", "전산 인턴", "데이터 분석 인턴", "공공기관 정보보안", "IT 대졸 신입",
    "금융 데이터 분석", "은행 IT", "공기업 IT", "대기업 계열사 IT", "중견기업 전산",
    "연구원 전산", "공공기관 데이터", "전산직", "전산운영", "정보화 인턴", "공공기관 인턴",
    "클라우드 DBA", "DB 운영", "SQL 튜닝", "Oracle 엔지니어", "DBMS", "데이터 아키텍트",
    "데이터 품질", "데이터 거버넌스", "데이터 웨어하우스", "빅데이터 분석가", "데이터 직무 신입",
    "Data Analyst", "Data Engineer", "Data Scientist", "Business Intelligence", "DW 개발", "데이터 처리",
    "공공 SI", "IT 서비스 신입", "정보시스템 운영", "보안 인턴", "정보보호 인턴", "인공지능 인턴",
    "IT 인턴", "체험형 인턴 전산", "소프트웨어 인턴", "연구개발 인턴", "개발자 채용연계형",
    "IT 신입 공채", "금융 개발자", "증권 IT", "카드사 IT", "보험 IT", "핀테크 개발", "전산개발",
    "IT 기획", "웹 기획 신입", "IT 운영 신입", "IT 인프라 신입", "시스템 운영 신입", "전산관리 신입",
    "보안관제", "정보보호", "네트워크 보안", "보안 솔루션", "클라우드 보안", "보안 컨설턴트",
    "백엔드 주니어", "서버개발 신입", "자바 개발자 신입", "Spring 신입", "웹 프로그래머 신입",
    "프론트엔드 주니어", "React 신입", "웹 퍼블리셔 신입", "풀스택 인턴", "서비스 개발 인턴",
)
EXTRA = tuple(f"{term} {role}" for role in ("개발", "엔지니어", "신입") for term in (
    "클라우드", "소프트웨어", "서버", "플랫폼", "데이터", "AI", "머신러닝", "컴퓨터비전", "자동화",
    "인공지능", "로봇", "자율주행", "스마트팩토리", "반도체 SW", "사물인터넷", "임베디드", "C언어",
    "C#", ".NET", "Python", "파이썬", "리눅스", "모바일", "게임", "솔루션", "네트워크",
    "전산", "보안", "정보통신", "ERP", "SAP", "MES", "시스템", "웹서비스", "앱", "QA", "SW 테스트",
))


def counts(items):
    return Counter(i["status"] for i in items)


def priority_role(role):
    """우선 검토용 제목 필터. 제외된 원본도 그대로 보존한다."""
    if re.search(r"마케팅|마케터|세일즈|영업|사업개발|기계설계|기구 설계|부동산|콘텐츠 제작|sales", role, re.I):
        return False
    if re.search(r"상품/제품 기획|개발품질관리|의료기기 연구개발|정보통신공사 설계|제품 H/W 연구개발", role):
        return False
    return bool(re.search(
        r"프로그래머|개발|소프트웨어|데이터|백엔드|프론트엔드|풀스택|서버|네트워[크킹]|"
        r"정보보호|임베디드|펌웨어|데브옵스|그룹웨어|가상화 엔지니어|비즈니스 인텔리전스|"
        r"(?:시스템|플랫폼|솔루션|웹 애플리케이션)\s*엔지니어|솔루션 기술지원|웹\s*서비스 기획|"
        r"자율주행\s*(?:Control|Planning)|Java(?:Spring|운영)|Forward Deployed Engineer|"
        r"(?<![a-z])(?:DBMS|Oracle|MySQL|PostgreSQL|Snowflake|NetApp|NLP|Embedded|Firmware|IoT|Vision Engineer)(?![a-z])|"
        r"보안|전산|리눅스|인프라|클라우드|컴퓨터 비전|시스템.{0,6}(?:구축|운영)|"
        r"(?<![a-z])(?:AI|ML|MLE|IT|DBA|SQL|API|SAP|ERP|MES|S/?W|QA|AWS|Linux|Data|DevOps|"
        r"Backend|Frontend|Full[- ]?Stack|Developer|Software|Web|Cloud|Android|iOS)(?![a-z])",
        role, re.I))


def shortlist(root):
    dest = root / "raw" / "it_priority"
    dest.mkdir(parents=True, exist_ok=True)
    selected = {}
    for batch in ("reuse01", FOLDER.name, "night01"):
        folder = root / "raw" / batch
        if not (folder / "queue.json").exists():
            continue
        from ingestion.publish_backend import active_issue
        from ingestion.sections import sections
        for item in read(folder / "queue.json"):
            if item["status"] != "done":
                continue
            for name in item.get("files", []):
                if not re.fullmatch(r"[0-9]+_[A-Za-z0-9_-]+\.json", name):
                    continue
                data = read(folder / name)
                pos = data["position"]
                number = data["source_posting_id"]
                if (name != f'{number}_{pos["source_position_id"]}.json' or active_issue(data)
                        or not pos.get("employment_type") or not priority_role(pos["role"])
                        or not any(k == "required" for k, _, _ in sections(data["raw_text"]))):
                    continue
                if not (dest / name).exists():
                    checkpoint(dest / name, data)
                elif read(dest / name) != data:
                    raise ValueError(f"같은 포지션에 서로 다른 원본 {name}")
                group = selected.setdefault(number, dict(number=number, status="done", files=[]))
                if name not in group["files"]:
                    group["files"].append(name)
    checkpoint(dest / "queue.json", list(selected.values()))
    print("IT 우선 검토", sum(len(i["files"]) for i in selected.values()), "개 포지션")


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


def stage_existing(root):
    """기존 done 포지션 중 이전에 분석하지 않은 원본만 별도 큐로 모은다."""
    from ingestion.publish_backend import active_issue
    from ingestion.sections import sections
    raw = root / "raw"
    dest = raw / "reuse01"
    dest.mkdir(parents=True, exist_ok=True)
    if (dest / "queue.json").exists():
        print("기존 재사용 큐 유지", len(read(dest / "queue.json")), "개 공고")
        return
    used = {f.name for f in (root / "private").glob("*/[0-9]*_*.json")}
    used.update(f.name.removesuffix(".error") for f in (root / "private").glob("*/[0-9]*_*.json.error"))
    seen = set()
    selected = {}
    for path in sorted(raw.glob("*/queue.json")):
        if path.parent.name in (FOLDER.name, dest.name):
            continue
        for item in read(path):
            if item["status"] != "done":
                continue
            number = item["number"]
            for name in item.get("files", []):
                if not re.fullmatch(r"[0-9]+_[A-Za-z0-9_-]+\.json", name) or name in seen:
                    continue
                seen.add(name)
                if name in used or (root / "processed" / name.replace(".json", ".reviewed.json")).exists():
                    continue
                data = read(path.parent / name)
                pos = data["position"]
                if (data["source_posting_id"] != number or name != f'{number}_{pos["source_position_id"]}.json'
                        or pos["source_position_id"] != data["selected_source_position_id"]
                        or active_issue(data) or not pos.get("employment_type")
                        or not any(kind == "required" for kind, _, _ in sections(data["raw_text"]))):
                    continue
                checkpoint(dest / name, data)
                selected.setdefault(number, dict(number=number, status="done", files=[]))["files"].append(name)
    checkpoint(dest / "queue.json", list(selected.values()))
    print("기존 원본 재사용 후보", len(selected), "개 공고", sum(len(i["files"]) for i in selected.values()), "개 포지션")


class ScaleClient(JobKorea):
    def _get(self, url):
        try:
            return super()._get(url)
        except (IncompleteRead, RemoteDisconnected, TimeoutError, ConnectionResetError):
            # 절단된 응답은 버리고 기존 요청 간격을 지킨 뒤 한 번만 다시 읽는다.
            time.sleep(5)
            return super()._get(url)


def collect_more(folder, target, keywords, ocr=False):
    client = ScaleClient()
    saved = folder / "searches.json"
    groups = read(saved) if saved.exists() else {}
    items = prepare(folder, groups.values())
    if blocked(items):
        raise SystemExit("접근 제한 기록이 있어 중단합니다.")
    retried = folder / "retried.json"
    prior = set(read(retried)) if retried.exists() else set()
    for item in items:
        if (item["status"] == "failed" and item["number"] not in prior and
                item.get("reason") in ("IncompleteRead","RemoteDisconnected","TimeoutError","ConnectionResetError")):
            item["status"] = "pending"
            prior.add(item["number"])
    checkpoint(folder / "queue.json", items)
    checkpoint(retried, sorted(prior))
    todo = iter(k for k in dict.fromkeys(keywords) if k not in groups)
    while True:
        done = len(items) - counts(items)["pending"]
        if done >= target:
            break
        if not counts(items)["pending"]:
            for _ in range(6):
                keyword = next(todo, None)
                if keyword is None:
                    break
                urls = list(links(client.search(keyword)))
                groups[keyword] = queue(urls) if urls else []
                checkpoint(saved, groups)
                print("검색", keyword, len(groups[keyword]), flush=True)
            items = prepare(folder, groups.values())
            if not counts(items)["pending"]:
                if keyword is None:
                    break
                continue
        process(client, folder, items, min(40, target-done), ocr=ocr)
        if blocked(items):
            raise SystemExit("접근 제한으로 수집 중단")
    print("수집 종료", dict(counts(items)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=2000)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--overnight", action="store_true", help="실행 중인 작업을 기다린 뒤 이어서 진행. Windows 자동 절전 방지")
    parser.add_argument("--stage-existing", action="store_true")
    parser.add_argument("--shortlist", action="store_true")
    parser.add_argument("--ocr", action="store_true")
    args = parser.parse_args()
    if args.stage_existing:
        stage_existing(Path("data"))
    elif args.shortlist:
        shortlist(Path("data"))
    elif args.status:
        path = FOLDER / "queue.json"
        items = read(path) if path.exists() else []
        if FOLDER.is_dir():
            try:
                with exclusive(FOLDER):
                    print("현재 수집 중지 또는 완료")
            except Busy:
                print("수집 실행 중")
        print("누적 처리", len(items)-counts(items)["pending"], dict(counts(items)))
        print("수집 완료 포지션", sum(len(i.get("files", [])) for i in items if i["status"] == "done"))
    else:
        FOLDER.mkdir(parents=True, exist_ok=True)
        from contextlib import nullcontext
        try:
            with (awake() if args.overnight else nullcontext()), exclusive(FOLDER, args.overnight):
                collect_more(FOLDER, args.target, PRIORITY + EXTRA, args.ocr)
        except Busy:
            raise SystemExit("수집 실행 중. 진행 확인은 --status 를 사용하세요.") from None
