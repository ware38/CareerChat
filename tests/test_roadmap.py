"""API 키 없이 실행: python -m unittest tests.test_roadmap -v"""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from agent.certificates import find_certificates, get_schedules, parse_schedule, plan_rounds, related_certificates
from agent.materials import search
from agent.roadmap import build_roadmap
from agent.analysis import analyze_skills
from agent.learning import _advance, continue_learning
from agent.simulate import score

SOURCE = {"posting_job_id": 101, "company": "예시기업", "role": "데이터 분석"}
def check(name, result, kind="required", evidence=None):
    return dict(kind=kind, name=name, evidence=evidence or name, result=result)


def analysis(*checks, status="ok", sources=(SOURCE,)):
    return dict(status=status, answer="분석", sources=list(sources), checks=list(checks), stats=None)


class FakeClient:
    """OpenAI 대신 정한 답을 준다. 답이 예외면 그대로 낸다."""
    def __init__(self, *answers):
        self.answers, self.calls, self.responses = list(answers), [], self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def text(value):
    return NS(output=[], output_text=value)


def offline(data, profile=None):
    with patch("agent.roadmap._default_client", return_value=None):
        return build_roadmap(data, profile or {})


class RoadmapTest(unittest.TestCase):
    def setUp(self):  # 테스트에서는 공단 서버에 접속하지 않는다
        patcher = patch("agent.roadmap.get_schedules", side_effect=lambda name: [{"name": name}])
        patcher.start()
        self.addCleanup(patcher.stop)
        materials = patch("agent.roadmap.search", side_effect=lambda names, client: search(names))
        materials.start()
        self.addCleanup(materials.stop)

    def test_명세_예시와_같은_순서(self):
        out = offline(analysis(check("SQL", "met"), check("Python 프로젝트 경험", "unknown", "preferred")))
        self.assertEqual(list(out), ["status", "answer", "steps", "certificates"])
        self.assertEqual(out["steps"], [{"order": 1, "action": "확인", "name": "Python 프로젝트 경험"}])
        self.assertEqual(out["certificates"], [])

    def test_필수_미충족_우대_미충족_확인_순서(self):
        out = offline(analysis(check("A", "unknown"), check("B", "unmet", "preferred"), check("C", "unmet")))
        self.assertEqual([(s["name"], s["action"]) for s in out["steps"]],
                         [("C", "보완"), ("B", "보완"), ("A", "확인")])

    def test_분석이_실패하면_같은_상태와_빈_배열(self):
        for status in ("no_data", "error"):
            out = offline(analysis(status=status, sources=()))
            self.assertEqual((out["status"], out["steps"], out["certificates"]), (status, [], []))

    def test_포지션이_한_건이_아니거나_요건이_없으면_no_data(self):
        self.assertEqual(offline(analysis())["status"], "no_data")
        self.assertEqual(offline(analysis(check("A", "unmet"), sources=(SOURCE, SOURCE)))["status"], "no_data")

    def test_모두_충족이면_빈_계획(self):
        out = offline(analysis(check("SQL", "met")))
        self.assertEqual((out["status"], out["steps"]), ("ok", []))

    def test_personal_conditions_only_use_the_original_notice(self):
        notice = "국가유공자 및 장애인 등 취업보호대상자는 관계 법령에 따라 우대합니다."
        for result in ("unknown", "unmet"):
            with self.subTest(result=result):
                data = analysis(check("기타 우대", result, "preferred", notice))
                before = json.dumps(data)
                client = FakeClient()
                with patch("agent.roadmap.search") as materials, patch("agent.roadmap.recommend") as courses:
                    out = build_roadmap(data, {}, client=client)
                self.assertEqual(json.dumps(data), before)
                self.assertEqual(out["steps"], [dict(order=1, action="확인", name=notice)])
                self.assertIn(notice, out["answer"])
                self.assertNotIn("연습", out["answer"])
                self.assertEqual(out["certificates"], [])
                self.assertFalse(client.calls)
                materials.assert_not_called()
                courses.assert_not_called()

    def test_only_trainable_requirements_go_to_the_model_and_programs(self):
        technical = "SQL 튜닝, 성능 분석 및 장애 대응을 경험해 본 분"
        data = analysis(check(technical, "unknown", "preferred"),
                        check("국가 보훈 대상자 및 장 애 인 우대", "unmet", "preferred"),
                        check("고용촉진지원금 대상자", "unknown", "preferred"))
        client = FakeClient(text('{"1":"SQL 쿼리 실행 계획을 비교해 보세요."}'))
        with patch("agent.roadmap.recommend", return_value=[]) as courses:
            out = build_roadmap(data, {}, client=client)
        sent = json.loads(client.calls[0]["input"])["steps"]
        self.assertEqual([s["name"] for s in sent], [technical])
        self.assertEqual([s["name"] for s in courses.call_args.args[0]], [technical])
        self.assertIn("실행 계획", out["answer"])
        self.assertIn("공고에서 직접 확인", out["answer"])
        self.assertNotIn("지원금", str(out["certificates"]))

    def test_mixed_preference_keeps_the_certificate_and_separates_availability(self):
        data = analysis(check("SQLD 자격증 보유, 인근 거주자, 즉시 출근 가능자", "unmet", "preferred"))
        out = offline(data)
        self.assertEqual([c["name"] for c in out["certificates"]], ["SQLD"])
        self.assertEqual([s["name"] for s in out["steps"] if s["action"] == "보완"], ["SQLD 자격증 보유"])
        self.assertIn("인근 거주자", out["answer"])
        self.assertIn("즉시 출근", out["answer"])

    def test_real_work_is_not_a_personal_status(self):
        for skill in ("장애인 접근성 기능 개발 경험", "개인정보보호 관련 법령 지식",
                      "장애인의 웹 접근성 개선 경험", "차량 통신 프로토콜 이해",
                      "해외 출장·글로벌 이벤트 지원 경험", "보훈 시스템 개발 경험"):
            with self.subTest(skill=skill):
                out = offline(analysis(check(skill, "unmet", "preferred")))
                self.assertEqual(out["steps"], [dict(order=1, action="보완", name=skill)])

    def test_notice_phrasing_and_location_lists_do_not_create_study_tasks(self):
        for notice in ("관계 법령에 따라 장애인을 우대합니다.", "등록 장애인에 한함", "장애인 지원자 우대",
                       "장애인만 지원 가능", "장애인, 관련 법령에 따라 우대",
                       "부산시남구,수영구 거주자 우대", "장기근무, 즉시 출근",
                       "해외출장, 지방출장 가능자", "인근 거주자 (평택시 안중, 포승, 청북 등)"):
            with self.subTest(notice=notice):
                out = offline(analysis(check(notice, "unmet", "preferred")))
                self.assertEqual(out["steps"], [dict(order=1, action="확인", name=notice)])

    def test_required_status_preserves_checks_and_indexes_without_changing_skill_score(self):
        profile = {"skills": ["Python"]}
        data = self.analyze(profile, "등록 장애인에 한함", "Python 개발 경험")
        self.assertEqual(len(data["checks"]), 2)
        self.assertEqual([(u["check_index"], u["score"]) for u in data["fit"]["items"]], [(1, 50)])
        self.assertEqual(score(data["checks"], profile), ([("Python 개발 경험", 50)], 50.0))
        self.assertEqual([s["action"] for s in offline(data, profile)["steps"]], ["보완", "확인"])

    def test_resuming_old_personal_question_skips_to_the_next_skill(self):
        notice = check("보훈대상자", "unknown", "preferred")
        skill = check("SQL 튜닝 경험", "unknown", "preferred")
        state = dict(stage="check", question=notice, job_id=101, career=None, answers=[])
        data = analysis(notice, skill)
        with patch("agent.learning.analyze_skills", return_value=dict(data, fit={"items": []})):
            reply = continue_learning("네", {"_learning": state}, 101)
        self.assertEqual(state["answers"], [])
        self.assertEqual(state["question"], skill)
        self.assertIn("SQL 튜닝", reply["answer"])

    def test_learning_does_not_ask_for_personal_status_or_study_time(self):
        for result in ("unknown", "unmet"):
            with self.subTest(result=result):
                state = dict(stage="start", job_id=101, career=None, answers=[])
                data = analysis(check("취업 지원 대상자", result, "preferred"))
                with patch("agent.learning.analyze_skills", return_value=dict(data, fit={"items": []})):
                    reply = _advance({"_learning": state})
                self.assertEqual(state["stage"], "done")
                self.assertNotIn("question", state)
                self.assertFalse(state["answers"])
                self.assertIn("공고", reply["answer"])
                self.assertEqual(reply["checks"], data["checks"])

    def test_가진_자격증은_추천하지_않는다(self):
        data = analysis(check("SQL", "unmet"), check("정보처리기사", "unmet", "preferred"))
        self.assertEqual([c["name"] for c in offline(data)["certificates"]], ["정보처리기사", "SQLD"])
        self.assertEqual([c["name"] for c in offline(data, {"certificates": ["SQLD"]})["certificates"]],
                         ["정보처리기사"])

    def test_조언에_날짜가_있으면_쓰지_않는다(self):
        data = analysis(check("Java", "unmet"))
        answer = build_roadmap(data, {}, client=FakeClient(text('{"1": "과제"}')))["answer"]
        self.assertTrue(answer.startswith("1. Java: 과제\n\n**참고 자료**"))
        self.assertNotIn("3월", build_roadmap(data, {}, client=FakeClient(text('{"1": "3월 2일 시험"}')))["answer"])

    def test_모델_장애에도_순서는_나온다(self):
        with redirect_stdout(StringIO()):
            out = build_roadmap(analysis(check("Java", "unmet")), {}, client=FakeClient(OSError()))
            broken = build_roadmap(analysis(check("Java", "unmet")), {}, client=FakeClient(text("잘린 답")))
        self.assertEqual(broken["answer"], out["answer"])
        self.assertEqual((out["status"], len(out["steps"])), ("ok", 1))


    @staticmethod
    def analyze(profile, *texts):
        job = dict(SOURCE, requirements=[dict(name=t, evidence=t, kind="required", applies_to="공통")
                                        for t in texts])
        return analyze_skills(101, profile, job=job, include_fit=True)

    def test_fit_units_drive_steps_without_editing_eligibility(self):
        profile = {"projects": ["SQL로 데이터를 추출하고 가공했습니다"], "skills": ["Python"]}
        data = self.analyze(profile, "학력 대졸 이상", "SQL 데이터 추출·가공", "Python 개발 경험", "Git 사용 경험")
        snapshot = json.dumps(data)
        self.assertEqual(data["fit"]["rate"], .5)
        self.assertEqual([(u["check_index"], u["score"], u["has_evidence"]) for u in data["fit"]["items"]],
                         [(1, 100, True), (2, 50, True), (3, 0, False)])
        self.assertEqual(data["fit"]["items"][0]["skills"], ["sql"])
        self.assertNotIn("SQL로 데이터를", str(data["fit"]))
        plan = offline(data, profile)
        self.assertEqual(json.dumps(data), snapshot)
        self.assertEqual(data["checks"][1]["result"], "unknown")
        self.assertEqual(plan["steps"], [
            dict(order=1, action="보완", name="Python 개발 경험"),
            dict(order=2, action="확인", name="학력 대졸 이상"),
            dict(order=3, action="확인", name="Git 사용 경험")])
        self.assertIn("50점", plan["answer"])

    def test_completed_skill_with_duration_only_checks_time(self):
        profile = {"projects": ["MySQL 운영 경험 2년", "DB를 설계하고 구축했습니다"]}
        data = self.analyze(profile, "MySQL 기반 데이터베이스를 2년 이상 운영해 본 경험",
                            "서비스 데이터베이스를 설계하고 구축한 경험")
        plan = offline(data, profile)
        self.assertEqual(data["fit"]["rate"], 1)
        self.assertEqual(len(plan["steps"]), 1)
        self.assertIn("수행 기간 확인", plan["steps"][0]["name"])
        self.assertNotIn("설계", plan["answer"])

    def test_unconfirmed_duration_does_not_become_a_course(self):
        for person in ({}, {"skills": ["네트워크"]}):
            with self.subTest(profile=person):
                plan = offline(self.analyze(person, "네트워크 장비 운영 3년 이상"), person)
                self.assertIn("직접 수행한 기간", plan["answer"])
                self.assertNotIn("부트캠프", plan["answer"])

    def test_degree_and_graduation_year_are_not_work_durations(self):
        plan = offline(self.analyze({}, "4년제 대학 졸업", "2027년 졸업 예정자"))
        self.assertNotIn("직접 수행한 기간", plan["answer"])
        self.assertIn("지원 자격을 대조", plan["answer"])

    def test_unverified_education_and_duration_cannot_be_decided_by_model(self):
        profile = {"projects": ["MySQL 운영 경험 2년"]}
        data = self.analyze(profile, "학력 : 대졸이상", "MySQL 기반 데이터베이스를 2년 이상 운영해 본 경험",
                            "Python 개발 경험")
        client = FakeClient(text(json.dumps({"1": "학력 조건은 충족하셨군요.",
                                             "2": "심화 학습하세요.", "3": "작은 API를 만들어 보세요."})))
        plan = build_roadmap(data, profile, client=client)
        sent = json.loads(client.calls[0]["input"])["steps"]
        self.assertEqual([s["order"] for s in sent], [3])
        self.assertEqual([s["order"] for s in plan["steps"]], [1, 2, 3])
        self.assertNotIn("충족하셨", plan["answer"])
        self.assertIn("지원 자격을 대조", plan["answer"])
        self.assertIn("직접 수행한 기간", plan["answer"])
        self.assertIn("작은 API", plan["answer"])

    def test_unknown_advice_does_not_claim_eligibility_or_drop_other_tasks(self):
        client = FakeClient(text(json.dumps({"1": "이 조건을 충족했어요.", "2": "쿼리를 작성해 보세요."})))
        plan = build_roadmap(analysis(check("Java", "unknown"), check("SQL", "unknown")), {}, client=client)
        self.assertNotIn("충족했어요", plan["answer"])
        self.assertIn("쿼리를 작성해 보세요.", plan["answer"])
        self.assertEqual(plan["answer"].count("관련 경험이나 자격이 있나요?"), 2)

    def test_split_units_keep_one_parent_and_do_not_hide_unknown(self):
        profile = {"projects": ["PostgreSQL 활용 경험"]}
        data = self.analyze(profile, "PostgreSQL 활용 경험 및 DB 설계 및 구축 경험")
        self.assertEqual([u["check_index"] for u in data["fit"]["items"]], [0, 0])
        self.assertEqual(offline(data, profile)["steps"], [dict(order=1, action="확인", name="DB 설계 및 구축 경험")])

    def test_certificate_credit_shared_without_refetch_or_double_counting(self):
        profile = {"certificates": ["SQLD", "SQLP"]}
        with patch("rag.jobs.certificate_scores", return_value={"sql": (100, "SQLP")}) as fetch:
            data = self.analyze(profile, "SQL 활용", "SQL 데이터 추출·가공 경험", "SQL Server 운영 경험")
            self.assertEqual([u["score"] for u in data["fit"]["items"]], [100, 50, 0])
            plan = offline(data, profile)
            fetch.assert_called_once_with(profile["certificates"])
        self.assertIn("SQLP", plan["answer"])
        self.assertEqual([s["action"] for s in plan["steps"]], ["보완", "확인"])
        self.assertNotIn("_cert_scores", profile)

    def test_partial_credit_sent_to_advice_and_confirmed_work_left_out(self):
        profile = {"projects": ["DB 설계 경험"], "skills": ["Java"]}
        data = self.analyze(profile, "데이터베이스 설계 경험", "Java 개발 경험")
        client = FakeClient(text('{"1": "작은 API를 만들어 보세요."}'))
        plan = build_roadmap(data, profile, client=client)
        steps = json.loads(client.calls[0]["input"])["steps"]
        self.assertEqual(len(steps), 1)
        self.assertIn("java", steps[0]["credit"])
        self.assertEqual(set(plan["steps"][0]), {"order", "action", "name"})

    def test_learning_does_not_ask_for_proven_work_again(self):
        profile = {"projects": ["SQL로 데이터를 추출하고 가공했습니다"],
                   "_learning": {"stage": "check", "job_id": 101, "career": None, "answers": []}}
        job = dict(SOURCE, requirements=[dict(name=t, evidence=t, kind="required", applies_to="공통")
                                        for t in ("SQL 데이터 추출·가공", "Python 개발 경험")])
        with patch("agent.analysis.get_job_detail", return_value=job):
            answer = _advance(profile)
        self.assertIn("Python", answer["answer"])
        self.assertNotIn("SQL", answer["answer"])
        self.assertNotIn("fit", answer)


# 2026-12-27에 공단 MCP가 실제로 돌려준 표
REAL = """# 정보처리기사 (종목코드 1320 · 기사 · 정보통신) — 2026년 시험일정
(종목명/계열명 기준으로 관련 회차를 골라냈습니다)

| 회차 | 필기접수 | 필기시험 | 필기발표 | 실기(면접)접수 | 실기(면접)시험 | 최종발표 |
| --- | --- | --- | --- | --- | --- | --- |
| 2 | 2026-05-03 ~ 2026-05-04 | 2026-05-09 ~ 2026-05-29 | 2026-06-10 | 2026-06-22 ~ 2026-07-13 | 2026-07-18 ~ 2026-08-05 | 2026-09-04 |
| 2 | 2026-04-20 ~ 2026-04-23 | 2026-05-09 ~ 2026-05-29 | 2026-06-10 | 2026-06-22 ~ 2026-07-13 | 2026-07-18 ~ 2026-08-05 | 2026-09-04 |
| 1 | 2026-01-24 ~ 2026-01-25 | 2026-01-30 ~ 2026-03-03 | 2026-03-11 | 2026-03-23 ~ 2026-04-13 | 2026-04-18 ~ 2026-05-06 | 2026-06-05 |
| 1 | 2026-01-12 ~ 2026-01-15 | 2026-01-30 ~ 2026-03-03 | 2026-03-11 | 2026-03-23 ~ 2026-04-13 | 2026-04-18 ~ 2026-05-06 | 2026-06-05 |
"""


# 2027년을 물었을 때의 실제 답. 141회는 기사가 아니라 기술사 회차다.
OTHER_GRADE = """# 정보처리기사 (종목코드 1320 · 기사 · 정보통신) — 2027년 시험일정
이 종목만의 개별 일정은 없고, 국가기술자격 전체 회차 일정이 적용됩니다. 아래에서 '기사' 회차를 확인하세요.

| 회차 | 필기접수 | 필기시험 | 필기발표 | 실기(면접)접수 | 실기(면접)시험 | 최종발표 |
| --- | --- | --- | --- | --- | --- | --- |
| 141 | 2027-01-24 ~ 2027-01-25 | 2027-01-30 | 2027-03-17 | - | - | - |
| 141 | 2027-01-05 ~ 2027-01-08 | 2027-01-30 | 2027-03-17 | - | - | - |
"""


def look(today, *texts, plan=lambda name: []):
    return get_schedules("정보처리기사", today, fetch=lambda *_: texts or [REAL], plan=plan)


class CertificateTest(unittest.TestCase):
    def test_이름_찾기(self):
        self.assertEqual(find_certificates("정보처리산업기사 또는 sqld 소지자"), ["정보처리산업기사", "SQLD"])
        self.assertEqual(related_certificates("MySQL 운영"), [])

    def test_회차마다_정기접수_한_건(self):
        rows = look(date(2026, 1, 2))
        self.assertEqual([(r["registration_start"], r["registration_end"], r["exam_date"]) for r in rows],
                         [("2026-01-12", "2026-01-15", "2026-01-30"), ("2026-04-20", "2026-04-23", "2026-05-09")])
        self.assertEqual(list(rows[0]), ["name", "exam_code", "registration_start", "registration_end",
                                         "exam_date", "source_url"])
        self.assertEqual(rows[0]["exam_code"], "1320")

    def test_정기접수가_끝났으면_남은_추가접수(self):
        self.assertEqual(look(date(2026, 1, 20))[0]["registration_start"], "2026-01-24")

    def test_지난_시험만_있으면_미확인(self):
        self.assertEqual([r["exam_date"] for r in look(date(2026, 12, 27))], [None])

    def test_다른_종목이나_연도가_어긋난_자료는_쓰지_않는다(self):
        self.assertEqual(parse_schedule("정보처리산업기사", REAL), [])
        self.assertEqual(parse_schedule("정보처리기사", REAL.replace("2026년", "2027년")), [])

    def test_기술사_회차를_기사_일정으로_쓰지_않는다(self):
        self.assertIsNone(look(date(2026, 12, 27), REAL, OTHER_GRADE)[0]["exam_date"])

    def test_공고_일정은_사람이_확인한_뒤에만_쓴다(self):
        data = json.loads((Path(__file__).parents[1] / "agent/exam_plan_2027.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            for verified, expected in ((False, [None]), (True, ["2027-02-12", "2027-05-07", "2027-08-13"])):
                path.write_text(json.dumps(dict(data, verified=verified)), encoding="utf-8")
                rows = look(date(2026, 12, 27), REAL, OTHER_GRADE, plan=lambda name: plan_rounds(name, path))
                self.assertEqual([r["exam_date"] for r in rows], expected)
            self.assertEqual(plan_rounds("물류관리사", path), [])

    def test_다른_기관_시험도_공고에_있으면_일정을_보여준다(self):
        rows = get_schedules("빅데이터분석기사", date(2026, 12, 27), fetch=lambda *_: self.fail("조회하면 안 된다"))
        self.assertEqual([r["exam_date"] for r in rows], ["2027-04-10", "2027-09-04"])
        self.assertIn("moel.go.kr", rows[0]["source_url"])

    def test_조회_실패와_안내문은_미확인(self):
        def broken(*_):
            raise OSError
        with redirect_stdout(StringIO()):
            self.assertIsNone(get_schedules("정보처리기사", fetch=broken, plan=lambda name: [])[0]["exam_date"])
        self.assertIsNone(look(date(2026, 1, 2), "일정이 없습니다.")[0]["exam_date"])

    def test_공단_시험이_아니면_공식_링크만(self):
        rows = get_schedules("SQLD", fetch=lambda *_: self.fail("조회하면 안 된다"))
        self.assertEqual((rows[0]["exam_date"], rows[0]["source_url"]), (None, "https://www.dataq.or.kr"))


if __name__ == "__main__":
    unittest.main()
