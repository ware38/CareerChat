# CareerChat · 채용공고 추천 챗봇

희망 직무와 보유 역량을 입력하면 접수 중인 공고를 추천하고, 필수·우대 요건과 원문 링크를 보여 준다. 선택한 공고의 요건과 프로필을 비교하고 준비 순서와 자격증 일정을 안내한다.

## 실행

Docker Desktop과 프로젝트 루트의 `.env`가 필요하다. `.env.example`을 참고해 `DATABASE_URL`과 `OPENAI_API_KEY`를 설정한다. 팀 공용 DB를 사용하면 크롤링과 임베딩을 다시 실행할 필요가 없다.

```powershell
docker compose up -d --build --wait
docker compose port chatbot 8501
```

두 번째 명령이 출력한 주소 앞에 `http://`를 붙여 접속한다. 기본 포트는 8501이며, Windows에서 포트를 사용할 수 없으면 `.env`에 `CAREERCHAT_PORT=18080`을 넣고 다시 실행한다. Windows에서는 `run_docker.cmd`로도 실행할 수 있다.

로컬에서는 Python 3.12 가상환경에서 다음 명령으로 실행한다. Windows의 `run_demo.cmd`도 같은 통합 화면을 연다.

```powershell
python -m pip install -r requirements-a.txt -r requirements-c.txt
python -m streamlit run frontend/app.py
```

배포 전에는 [OCI 실행·검증·롤백 절차](docs/OCI.md)와 [팀 연동 규격](docs/CareerChat_Team_Guide_v3.md)을 확인한다.
