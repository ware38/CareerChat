# 공고 데이터 갱신

수집과 저장은 관리자 PC에서 수행한다. 챗봇 Docker 이미지에는 수집기와 로컬 원본이 들어가지 않는다. 저장소 루트에서 Python 3.12 가상환경을 활성화한 뒤 `python -m pip install -r requirements-a.txt`로 준비한다.

## 1. 수집

```powershell
python -m ingestion.crawl --mode all --status
python -m ingestion.crawl --mode entry --status
```

`--status`는 검색 요청 없이 현재 진행 상황만 확인한다. 수집을 재개할 때는 아래에서 원하는 명령 하나를 실행한다.

```powershell
python -m ingestion.crawl --mode all --target 4000
python -m ingestion.crawl --mode entry --target 500
```

| 모드 | 목표 기준 | 기존 기록 |
|---|---|---|
| `all` | 검수본과 수집 큐를 합친 접수 중 고유 포지션 수 | `data/raw/night01` |
| `entry` | 신입 지원 가능 표시가 있는 공고에서 새로 확보한 접수 중 포지션 수 | `data/raw/entry03` |

두 모드의 수량은 합산하지 않는다. 목표를 이미 달성했다면 더 큰 값을 지정해야 추가 수집한다. 기존 큐와 검색 이력을 자동으로 이어받으며 신입 모드는 페이지 기록도 유지한다. 이전의 `night`, `entry` 독립 실행 명령은 위 모드로 대체했다.

특정 검색어는 `python -m ingestion.crawl --keyword "백엔드" --limit 10 --out data/raw/backend02`처럼 새 폴더를 지정한다. 해당 폴더의 미처리 공고는 `python -m ingestion.crawl --resume --out data/raw/backend02`로 재개한다.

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
