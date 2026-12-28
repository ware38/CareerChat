"""잡코리아 공고 수집. 개별 검색과 전체·신입 목표 수집을 지원한다."""
import argparse
import json
import re
from contextlib import nullcontext
from datetime import datetime
from http.client import HTTPException
from itertools import zip_longest
from pathlib import Path
from subprocess import TimeoutExpired
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from ingestion.core import collection
from ingestion.core.collection import checkpoint, read
from ingestion.core.supplement import Supplement
from ingestion.jobkorea import JobKorea, KST, ROOT, identify, inspect_page, prepare


def links(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("a[href]"):
        try:
            url = urljoin(ROOT, tag["href"])
            identify(url)
        except ValueError:
            continue
        yield url


def queue(urls):
    items = {}
    for url in urls:
        url = url.strip()
        if not url or url.startswith("#"):
            continue
        number, pid = identify(url)
        item = items.setdefault(number, dict(number=number, requested=[], status="pending"))
        if pid and pid not in item["requested"]:
            item["requested"].append(pid)
    if not items:
        raise ValueError("잡코리아 공고 링크를 찾지 못했습니다. 검색 결과와 페이지 구조를 확인하세요.")
    return list(items.values())


def search_queue(client, keywords):
    groups = [list(links(client.search(k))) for k in dict.fromkeys(keywords)]
    return queue(url for row in zip_longest(*groups) for url in row if url)


def exclude_previous(items, folders):
    # 미처리·통신 실패 공고는 다른 배치에서 다시 시도할 수 있다.
    seen = set()
    for folder in folders:
        previous = json.loads((folder / "queue.json").read_text(encoding="utf-8-sig"))
        seen.update(item["number"] for item in previous if item["status"] in ("done", "review"))
    return [item for item in items if item["number"] not in seen]


def combined(page, catalog):
    positions = dict(page["positions"])
    if not catalog:
        return positions
    if (catalog.get("source_site") != "jobkorea" or catalog.get("source_posting_id") != page["number"]
            or not page.get("company") or catalog.get("company") != page["company"]):
        raise ValueError("다른 기업 또는 공고의 보조 목록입니다.")
    codes = {"정규직": "PERMANENT", "계약직": "CONTRACT", "인턴": "INTERN"}
    for job in catalog["jobs"]:
        pid, name = job["source_position_id"], job["position_title"]
        if identify(job["source_url"]) != (page["number"], pid):
            raise ValueError("보조 목록 URL과 ID 불일치")
        if pid in positions:
            if positions[pid]["positionTitle"] != name:
                raise ValueError("기존 포지션 이름 변경 감지")
            continue
        if page["titles"].count(name) != 1 or any(p["positionTitle"] == name for p in positions.values()):
            raise ValueError("보조 목록의 직무명을 공고에서 고유하게 확인할 수 없습니다.")
        positions[pid] = dict(positionTitle=name, overview={"employmentTypes": [codes.get(job.get("employment_type"))]})
    if len(positions) > page["count"]:
        raise ValueError("공고의 포지션 수보다 ID가 많습니다.")
    return positions


def collect(page, folder, catalog=None):
    positions = combined(page, catalog)
    page = dict(page, positions=positions)
    folder.mkdir(parents=True, exist_ok=True)
    result = []
    for pid, pos in positions.items():
        source = "jobHubId" if page.get("legacy") else "html" if "positionId" in pos else "catalog"
        if pos.get("section"):
            source = "jobHubId+role"
        record = dict(id=pid, title=pos["positionTitle"], source=source)
        result.append(record)
        if not re.fullmatch("[A-Za-z0-9_-]+", pid):
            record["status"] = "invalid-id"
            continue
        try:
            draft = prepare(dict(page, selected=pid))
        except ValueError as exc:
            record.update(status="review", reason=str(exc))
            continue
        path = folder / f"{page['number']}_{pid}.json"
        if path.exists():
            same = json.loads(path.read_text(encoding="utf-8-sig")) == draft
            record["status"] = "unchanged" if same else "changed-review"
        else:
            with path.open("x", encoding="utf-8") as f:
                json.dump(draft, f, ensure_ascii=False, indent=2)
            record["status"] = "created"
    report = dict(number=page["number"], total=page["count"], missing_ids=page["count"]-len(positions),
                  positions=result)
    (folder / (page["number"] + ".manifest.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def process(client, folder, items, limit, retry=False, ocr=False):
    supplement = Supplement(client)
    folder.mkdir(parents=True,exist_ok=True)
    path = folder / "queue.json"
    checkpoint(path,items)
    todo = [i for i in items if i["status"] in (("failed","review") if retry else ("pending",))]
    for item in todo[:limit]:
        n = item["number"]
        url = ROOT + "/Recruit/GI_Read/" + n
        result = {}
        stop = False
        try:
            html = client.fetch(url)
            page = inspect_page(html,url,read_frame=client._get)
            if not 0 < len(page["positions"]) <= page["count"]:
                raise ValueError("포지션 ID 또는 개수 확인 필요")
            result.update(company=page["company"],title=page["title"],total=page["count"])
            supplement.enrich(page,folder,ocr)
            report = collect(page,folder)
            missing = sorted(set(item["requested"]) - set(page["positions"]))
            accepted = [r["id"] for r in report["positions"] if r["status"] in ("created","unchanged")]
            ok = not missing and len(accepted)==page["count"]
            result.update(status="done" if ok else "review",company=page["company"],
                          title=page["title"],total=page["count"],matched=len(accepted),
                          missing_ids=report["missing_ids"],missing_requested=missing,
                          files=[f"{n}_{pid}.json" for pid in accepted])
        except HTTPError as exc:
            result.update(status="failed",reason=f"HTTP {exc.code}")
            stop = exc.code in (401,403,429)
        except PermissionError as exc:
            result.update(status="failed",reason=str(exc)[:120])
            stop = True
        except (OSError,HTTPException) as exc:
            result.update(status="failed",reason=type(exc).__name__)
        except (ValueError,KeyError,TypeError,IndexError,AttributeError,TimeoutExpired,ImportError) as exc:
            result.update(status="review",reason=str(exc)[:120])
        for key in list(item):
            if key not in ("number","requested"):
                del item[key]
        item.update(result)
        checkpoint(path,items)
        print(n,item["status"],item.get("company",""),item.get("reason",""),
              f'{item.get("matched",0)}/{item.get("total","?")}',flush=True)
        if stop:
            print("접근 제한 또는 권한 문제로 수집을 중단합니다.")
            break
    print(path, {k:sum(i["status"]==k for i in items) for k in ("done","review","failed","pending")})


def entry_urls(html):
    for card in BeautifulSoup(html, "html.parser").select('[data-sentry-component="CardJob"]'):
        text = card.get_text(" ", strip=True)
        if re.search(r"신입|경력\s*무관", text) and not re.search(r"신입\s*(?:지원\s*)?불가|경력자만", text):
            yield from links(str(card))


def search_page(client, folder, word, page, pages, entry):
    if page == 1:
        html = client.search(word)
        if entry:
            pages[word] = sorted(set(collection.page_numbers(html, word)))
            checkpoint(folder / "pages.json", pages)
    else:
        html = client._get(ROOT + "/Search/?" + urlencode({"stext": word, "Page_No": page}))
    urls = list(entry_urls(html) if entry else links(html))
    return queue(urls) if urls else []


def run_collection(folder, target, entry, status=False):
    """기존 수집 폴더를 이어서 사용한다. 목표 단위는 접수 중인 고유 포지션이다."""
    def inventory():
        if not entry:
            return collection.inventory(folder.parents[1])
        keys = set()
        collection.add_positions(keys, folder, items)
        return keys

    def show():
        label = "신규" if entry else "누적"
        print(datetime.now(KST).strftime("%m-%d %H:%M"), f"{label} 접수 중 원본 {len(keys)}/{target}",
              "공고", dict(collection.counts(items)), flush=True)

    path = folder / "queue.json"
    items = read(path) if path.exists() else []
    keys = inventory()
    show()
    if status or len(keys) >= target:
        return

    history = folder / "searches.json"
    searches = read(history) if history.exists() else {}
    pages_path = folder / "pages.json"
    pages = read(pages_path) if entry and pages_path.exists() else {}
    tasks = collection.search_tasks(folder, searches, pages, entry)
    items = collection.prepare(folder, searches.values(), entry=entry)
    client = collection.ScaleClient()
    day = datetime.now(KST).date()
    while len(keys) < target:
        if collection.blocked(items):
            raise SystemExit("접근 제한 기록으로 수집 중단")
        if day != datetime.now(KST).date():
            day = datetime.now(KST).date()
            keys = inventory()
            if len(keys) >= target:
                break
        pending = [item for item in items if item["status"] == "pending"]
        if not pending:
            for _ in range(2 if entry else 6):
                task = next(tasks, None)
                if task is None:
                    break
                word, page, key = task
                try:
                    searches[key] = search_page(client, folder, word, page, pages, entry)
                except (HTTPError, PermissionError):
                    raise
                except (OSError, HTTPException) as exc:
                    if entry:
                        raise
                    print(word, type(exc).__name__, flush=True)
                    sleep(30)
                    continue
                checkpoint(history, searches)
                print("검색", key, len(searches[key]), flush=True)
            items = collection.prepare(folder, searches.values(), entry=entry)
            if task is None and not collection.counts(items)["pending"]:
                print("검색어 소진")
                break
            continue
        batch = pending[:min(6 if entry else 12, target-len(keys))]
        process(client, folder, items, len(batch))
        collection.add_positions(keys, folder, batch)
        show()
        if any(i["status"] == "pending" for i in batch) or collection.blocked(batch):
            raise SystemExit("수집 중단 · 접근 상태 확인 필요")
        if len(batch) >= (3 if entry else 5) and all(i["status"] == "failed" for i in batch):
            if entry:
                raise SystemExit("연속 실패로 중단")
            sleep(120)


def collect_mode(mode, target, status):
    entry = mode == "entry"
    folder = Path("data/raw") / ("entry03" if entry else "night01")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with collection.exclusive(folder, wait=not entry and not status):
            if status:
                print("중지 또는 완료")
            with collection.awake() if not entry and not status else nullcontext():
                run_collection(folder, target, entry, status)
    except collection.Busy:
        print("실행 중")
        if status:
            run_collection(folder, target, entry, status=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--mode", choices=("all", "entry"), help="전체 직무 또는 신입 대상 수집 재개")
    parser.add_argument("--target", type=int, help="접수 중 포지션 목표 (all 4000, entry 500)")
    parser.add_argument("--status", action="store_true", help="수집하지 않고 모드별 진행 상황 조회")
    source.add_argument("--keyword",action="append",help="검색어마다 --keyword 반복, 검색 결과 교차 수집")
    source.add_argument("--urls",type=Path,help="UTF-8 파일, 한 줄에 공고 URL 하나")
    source.add_argument("--html",type=Path,help="저장한 검색 결과 HTML")
    source.add_argument("--resume",action="store_true",help="미처리 공고 이어받기")
    source.add_argument("--retry",action="store_true",help="실패 및 검토 대상만 재수집")
    parser.add_argument("--limit", type=int, help="개별 수집 공고 수 (기본 5)")
    parser.add_argument("--exclude", action="append", type=Path, default=[],
                        help="이미 처리한 공고를 제외할 이전 수집 폴더. 여러 번 지정 가능")
    parser.add_argument("--ocr",action="store_true",help="Windows 한국어 OCR 검수용 원문 추출")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.mode:
        if args.limit is not None or args.out or args.exclude or args.ocr:
            parser.error("--mode에는 --target과 --status만 사용할 수 있습니다.")
        if args.target is not None and args.target < 1:
            parser.error("--target은 1 이상이어야 합니다.")
        return collect_mode(args.mode, args.target or (500 if args.mode == "entry" else 4000), args.status)
    if args.status or args.target is not None:
        parser.error("--target과 --status에는 --mode all 또는 --mode entry가 필요합니다.")
    args.out = args.out or Path("data/raw/crawl")
    if args.limit is None:
        args.limit = 5
    if args.exclude and (args.resume or args.retry):
        parser.error("--exclude는 새 목록을 만들 때만 사용할 수 있습니다.")
    if args.limit < 1:
        parser.error("--limit은 1 이상이어야 합니다.")
    path=args.out/"queue.json"
    client=JobKorea()
    try:
        if args.resume or args.retry:
            items=json.loads(path.read_text(encoding="utf8"))
            if any(not isinstance(i["number"],str) or not i["number"].isascii()
                   or not i["number"].isdigit() for i in items):
                raise ValueError("공고 번호 오류")
        elif path.exists():
            parser.error("기존 목록이 있습니다. --resume, --retry 또는 새 --out 폴더를 사용하세요.")
        elif args.urls:
            items=queue(args.urls.read_text(encoding="utf-8-sig").splitlines())
        elif args.html:
            items=queue(links(args.html.read_text(encoding="utf-8-sig")))
        else:
            items=search_queue(client,args.keyword)
        if args.exclude:
            items = exclude_previous(items, args.exclude)
            if not items:
                print("중복 제외 후 새 공고가 없습니다.")
                return
        process(client,args.out,items,args.limit,args.retry,args.ocr)
    except (OSError,ValueError,HTTPException,KeyError,TypeError) as exc:
        parser.error(str(exc)[:150])


if __name__=="__main__":
    main()
