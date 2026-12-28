# 공고 데이터 갱신

수집과 저장은 관리자 PC에서 수행한다. 챗봇 Docker 이미지에는 수집기와 로컬 원본이 들어가지 않는다. 저장소 루트에서 Python 3.12 가상환경을 활성화한 뒤 `python -m pip install -r requirements-a.txt`로 준비한다.

## 1. 수집

```powershell
python -m ingestion.entry --status
python -m ingestion.entry --target 500
```

목표는 `entry03`에 쌓인 접수 중 포지션 수다. 500개를 이미 확보했다면 목표를 올려 재개한다. 전체 직무 수집은 `python -m ingestion.night --status`로 확인한다. 특정 검색어만 수집하려면 `python -m ingestion.crawl --keyword "백엔드" --limit 10 --out data/raw/backend02`처럼 새 폴더를 지정한다.

## 2. 검수 및 임베딩

```powershell
python -m ingestion.remaining --collection next01_rules --recover-fields
python -m ingestion.remaining --collection next01_rules --recover-fields --limit 10 --run
python -m ingestion.publish_backend --collection next01_rules --active-only
```

첫 명령은 전체 원본 큐에서 기존 검수본과 마감분을 제외하고 후보를 만든다. 실행 전에 `data/private/next01_rules_input`에서 지원 전형, 필수·우대 구분, 기업명, 근무지와 원문을 대조한다. 새 수집분에는 새 배치명을 사용한다. 같은 이름은 이전 목록을 재사용한다.

두 번째 명령은 검수를 통과한 신규 포지션을 최대 10개 임베딩하며 API 비용이 발생한다. 세 번째 명령은 임시 DB에서 저장과 조회를 검증한다.

## 3. 공용 DB 반영

```powershell
python -m ingestion.publish_backend --collection next01_rules --active-only --save
python -m ingestion.grades --embed --save
```

A등급 저장이 성공한 뒤 B등급을 갱신한다. 마지막 명령은 로컬 원본 전체를 기준으로 B등급의 활성 목록을 교체하므로 원본과 검수본을 모두 가진 PC에서 실행한다. 기존 임베딩 캐시는 재사용한다. 공유 DB를 초기화하거나 스키마 SQL을 재실행하지 않는다.

## 코드 위치

- `crawl.py`에서 잡코리아 공고를 수집하고 `core/`에서 구역·경력·문장 경계를 판별한다.
- `remaining.py`에서 중복과 마감 공고를 제외한다. `pipeline.py`는 원문과 추출 결과를 검증한다.
- `publish_backend.py`가 A등급, `grades.py`가 B등급 임베딩과 저장을 담당한다.

기존 단건 명령은 일괄 처리 흐름에 통합했다. `jobkorea`와 `batch` 대신 `python -m ingestion.crawl --urls urls.txt --limit 1 --out data/raw/single01`을 사용한다. 파일에 공고 URL을 한 줄씩 넣는다. `parse_job`, `index_job`, `load` 대신 위 2~3단계를 따른다. 2단계는 전체 큐를 대상으로 하므로 한 건만 수집해도 다른 미처리 공고가 포함될 수 있다.
