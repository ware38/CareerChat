"""잡코리아 검색 첫 페이지 또는 URL 목록을 읽어 검수용 포지션 JSON을 만든다."""
import argparse
import json
from subprocess import TimeoutExpired
from http.client import HTTPException
from pathlib import Path
from itertools import zip_longest
from urllib.error import HTTPError
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ingestion.batch import collect
from ingestion.core.supplement import Supplement
from ingestion.jobkorea import JobKorea, ROOT, identify, inspect_page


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


def checkpoint(path, items):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(path)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--keyword",action="append",help="검색어마다 --keyword 반복, 검색 결과 교차 수집")
    source.add_argument("--urls",type=Path,help="UTF-8 파일, 한 줄에 공고 URL 하나")
    source.add_argument("--html",type=Path,help="저장한 검색 결과 HTML")
    source.add_argument("--resume",action="store_true",help="미처리 공고 이어받기")
    source.add_argument("--retry",action="store_true",help="실패 및 검토 대상만 재수집")
    parser.add_argument("--limit",type=int,default=5)
    parser.add_argument("--exclude", action="append", type=Path, default=[],
                        help="이미 처리한 공고를 제외할 이전 수집 폴더. 여러 번 지정 가능")
    parser.add_argument("--ocr",action="store_true",help="Windows 한국어 OCR 검수용 원문 추출")
    parser.add_argument("--out",type=Path,default=Path("data/raw/crawl"))
    args=parser.parse_args()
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
