"""잡코리아 기업 구분 보충. 기본은 로컬 미리보기, --collect 수집, --save DB 반영."""
import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

from database.connection import connect, run
from ingestion.jobkorea import JobKorea, KST, ROOT, _stream, company_type
from ingestion.publish_backend import active_issue, read

CACHE = Path("data/private/company_sizes")


def extract(html, number):
    soup = BeautifulSoup(html, "html.parser")
    stream = "".join(_stream(soup))
    names = []
    for script in soup.select('script[type="application/ld+json"]'):
        item = json.loads(script.text)
        if isinstance(item, dict) and item.get("@type") == "JobPosting":
            names.append((item.get("hiringOrganization") or {}).get("name"))
    return dict(number=number, ids=sorted(set(re.findall(r'"jobId":(\d+)', stream))),
                names=names, posting_names=re.findall(r'"postingCompanyName":"([^"]+)"', stream),
                company_size=company_type(stream), date=datetime.now(KST).date().isoformat())


def verified(record, number, company):
    names = {name.strip() for name in record["names"] + record["posting_names"] if name}
    size = record["company_size"]
    if (record["number"] == number and record["ids"] == [number] and names == {company.strip()}
            and isinstance(size, str) and re.fullmatch(r"[가-힣A-Za-z0-9·/() ,&-]{1,40}", size)
            and size.strip() not in ("", "-", "미기재", "정보없음", "미확인")):
        return size.strip()


def targets(folder):
    result = {}
    for path in sorted(folder.glob("*.reviewed.json")):
        data = read(path)
        if data["source_site"] != "jobkorea" or active_issue(data):
            continue
        number = data["source_posting_id"]
        if not re.fullmatch(r"[0-9]+", number):
            raise ValueError("공고 번호 오류")
        for job in data["jobs"]:
            key = number, job["source_position_id"]
            if key in result:
                raise ValueError(f"중복 포지션 {key}")
            result[key] = data["company"].strip()
    if not result:
        raise ValueError("접수 중인 검수본이 없습니다.")
    return result


def collect(items, folder=CACHE):
    folder.mkdir(parents=True, exist_ok=True)
    client = JobKorea()
    failures = 0
    for number in sorted({key[0] for key in items}):
        dest = folder / (number + ".json")
        if dest.exists():
            continue
        try:
            html = client.fetch(f"{ROOT}/Recruit/GI_Read/{number}")
            record = extract(html, number)
            temp = dest.with_suffix(".tmp")
            temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            temp.replace(dest)
            print(number, record["company_size"] or "미확인", flush=True)
            failures = 0
        except (OSError, ValueError) as exc:
            failures += 1
            print(number, type(exc).__name__, flush=True)
            if isinstance(exc, PermissionError) or getattr(exc, "code", None) in (403, 429) or failures >= 3:
                break


def preview(items, folder=CACHE):
    sizes = {}
    for key, company in items.items():
        number = key[0]
        path = folder / (number + ".json")
        if path.is_file():
            size = verified(read(path), number, company)
            if size:
                sizes[key] = size
    return sizes


def apply_sizes(db, items, sizes):
    """호출자의 트랜잭션 안에서 대상과 원격 공고를 대조한 뒤 빈 기업 구분만 갱신한다."""
    today = datetime.now(KST).date()
    sql = """SELECT c.company_id,c.company_size,c.name,p.source_posting_id,j.source_position_id
             FROM companies c JOIN postings p USING(company_id) JOIN posting_jobs j USING(posting_id)
             WHERE p.source_site='jobkorea' AND p.is_closed IS FALSE
             AND (p.application_start IS NULL OR p.application_start<=%s)
             AND (p.deadline IS NULL OR p.deadline>=%s)"""
    groups = defaultdict(set)
    known = {}
    for row in run(db, sql, (today, today)):
        key = row["source_posting_id"], row["source_position_id"]
        if key not in sizes:
            continue
        if items[key].strip() != row["name"].strip():
            raise ValueError(f"DB 회사명 불일치 {key}")
        cid = row["company_id"]
        known[key] = cid
        groups[cid].add(sizes[key])
    if sizes.keys() - known.keys():
        raise ValueError(f"DB 접수 중 포지션 누락 {len(sizes.keys() - known.keys())}건. 반영 취소")
    changed = 0
    for cid, values in groups.items():
        if len(values) != 1:
            raise ValueError(f"기업 구분 상충 company_id={cid}")
        size, = values
        cur = run(db, """UPDATE companies SET company_size=%s
                         WHERE company_id=%s AND company_size IS NULL""", (size, cid))
        changed += cur.rowcount
    checked = 0
    preserved = 0
    for row in run(db, sql, (today, today)):
        key = row["source_posting_id"], row["source_position_id"]
        if key in known:
            if row["company_id"] != known[key] or row["company_size"] is None:
                raise ValueError(f"반영 재검증 실패 {key}")
            checked += 1
            preserved += row["company_size"] != sizes[key]
    if checked != len(known):
        raise ValueError("반영 후 포지션 수 불일치")
    return changed, checked, preserved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    items = targets(Path("data/processed"))
    if args.collect:
        collect(items)
    sizes = preview(items)
    print(f"접수 중 {len(items)}개 | 기업 구분 확인 {len(sizes)}개 | 보류 {len(items)-len(sizes)}개")
    print(dict(Counter(sizes.values())))
    if args.save:
        if not sizes:
            raise SystemExit("기업 구분 캐시가 없습니다. --collect 먼저 실행하세요.")
        with connect() as db:
            changed, checked, preserved = apply_sizes(db, items, sizes)
        print(f"저장 완료 | 기업 행 {changed}개 변경 | 포지션 {checked}개 재검증 | 출처와 다른 기존 값 {preserved}개 유지")


if __name__ == "__main__":
    main()
