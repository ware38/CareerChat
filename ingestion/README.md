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

두 모드의 수량은 합산하지 않는다. 목표를 이미 달성했다면 더 큰 값을 지정해야 추가 수집한다. 기존 큐와 검색 이력을 자동으로 이어받으며 신입 모드는 페이지 기록도 유지한다.

특정 검색어는 `python -m ingestion.crawl --keyword "백엔드" --limit 10 --out data/raw/backend02`처럼 새 폴더를 지정한다. 해당 폴더의 미처리 공고는 `python -m ingestion.crawl --resume --out data/raw/backend02`로 재개한다.

## 2. 검수 및 임베딩

```powershell
python -m ingestion.preprocess --collection next01_rules --recover-fields
python -m ingestion.preprocess --collection next01_rules --recover-fields --limit 10 --run
python -m ingestion.publish --collection next01_rules --active-only
```

첫 명령은 전체 원본 큐에서 기존 검수본과 마감분을 제외하고 후보를 만든다. 실행 전에 `data/private/next01_rules_input`에서 지원 전형, 필수·우대 구분, 기업명, 근무지와 원문을 대조한다. 새 수집분에는 새 배치명을 사용한다. 같은 이름은 이전 목록을 재사용한다.

두 번째 명령은 검수를 통과한 신규 포지션을 최대 10개 임베딩하며 API 비용이 발생한다. 세 번째 명령은 임시 DB에서 저장과 조회를 검증한다.

## 3. 공용 DB 반영

```powershell
python -m ingestion.publish --collection next01_rules --active-only --save
python -m ingestion.grades
python -m ingestion.grades --embed --save
```

A등급 저장이 성공한 뒤 `ingestion.grades`로 등급별 수량을 확인한다. 마지막 명령은 로컬 원본 전체를 기준으로 B등급의 활성 목록을 교체하므로 원본과 검수본을 모두 가진 PC에서 실행한다. 기존 임베딩 캐시는 재사용한다. 공유 DB를 초기화하거나 스키마 SQL을 재실행하지 않는다.

## 특정 폴더만 검수할 때

전체 큐를 처리하는 2단계 대신 아래 방법을 선택할 수 있다. URL 목록으로 수집하려면 공고 주소를 한 줄씩 담은 파일을 준비한다.

```powershell
python -m ingestion.crawl --urls urls.txt --limit 1 --out data/raw/single01
python -m ingestion.pipeline data/raw/single01 --collection extra01
python -m ingestion.pipeline data/raw/single01 --collection extra01 --limit 5 --run
```

기본 검수는 사전 점검이다. `--run`을 붙이면 LLM 파싱과 임베딩 비용이 발생한다. 규칙 기반으로 처리하려면 두 검수 명령 모두 `--structured-only`를 추가하고 배치명을 `extra01_rules`로 바꾼다. 검수 후에는 선택한 배치명을 `ingestion.publish --collection`에 지정해 임시 DB 검증 후 저장한다.

## 코드 위치

- `crawl.py`와 `jobkorea.py`가 공고를 수집하고 `preprocess.py`가 중복과 마감 공고를 제외한다.
- [pipeline.py](pipeline.py)의 `pipeline`이 수집 큐를 순회한다. `_Batch.process`는 포지션을 하나씩 선별하고 요건을 추출한 뒤 `audit`으로 원문과 대조한다. 실행 모드에서는 검수를 통과한 포지션을 임베딩하고 적재 목록에 기록한다.
- `grades.py`가 활용 등급을 분류한다.
- `publish.py`가 적재를 관리한다. 벡터 생성과 캐시 처리는 `rag/vectors.py`, DB 저장은 `database/load.py`가 담당한다.

## 추천용 A등급 역량 갱신

`python -m ingestion.competencies`는 접수 중인 검수본만 로컬 SQLite에 가공한다.
`python -m ingestion.competencies --save`는 관리자 환경에서 같은 포지션의 DB 요건과 원문을 대조하고
누락된 역량 연결만 추가한 뒤 재조회한다. 기존 태그·공고·벡터를 지우지 않는다.
새 공고는 기존 적재 과정에서도 역량 코드가 함께 저장된다.

- `skills.category = 'competency'`인 행의 `name`이 문자열 코드다. 연결에는 기존 정수 PK를 사용한다.
- 자격증 매핑과 공통인 코드는 `certification_scores.skill_id`와 비교한다. 코드 일치만으로 실무 경험을 인정하지 않는다.
- `requirement_skills`는 원문에서 언급된 기술을 가리킨다. 선택 요건의 모든 기술을 필수로 해석하지 않는다.
- 맞춤 추천은 [검색](../rag/jobs.py) 한 번으로 A등급 후보를 최대 60건 가져온다. [추천 코드](../agent/chat.py)가 먼저 상위 20건을 평가한다. 점수를 계산할 수 있는 공고가 요청 개수보다 적으면 남은 후보도 평가한다. 기본 출력은 5건이다.
- 지원자의 기술과 프로젝트 경험은 한 요청에서 한 번 해석한다. 후보별로 지원 전형에 맞는 필수 역량을 평가하며, 근거가 부족한 역량은 0점으로 포함한다. 평가할 필수 역량이 없으면 산정을 보류한다.
- 적합도를 계산한 공고를 먼저 보여 준다. DB 엔지니어·DBA 요청에서는 해당 직무를 우선하고, 같은 우선순위에서는 점수가 높은 순으로 정렬한다. 동점이면 검색 순서를 유지한다.
