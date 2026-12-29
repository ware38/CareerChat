"""직무적합도 규칙 검증. 실모델·팀 DB 접속 없이 실행한다."""
import unittest
from unittest.mock import patch

from agent.analysis import analyze_skills, scoring_profile
from agent.fit import assess_fit
from rag.skill_match import parse


def item(text, result="unknown", kind="required"):
    return dict(kind=kind, name=text, evidence=text, result=result)


class FitTest(unittest.TestCase):
    def test_recommendation_reuses_profile_for_candidates_and_reserves(self):
        original = dict(skills=["SQL", "Python"], projects=["Python으로 서버 개발"], certificates=["SQLD"])
        job = dict(role="개발", requirements=[
            dict(kind="required", applies_to="공통", name=text, evidence=text)
            for text in ("Python 개발 경험", "SQL 활용", "SQLD 보유", "Java 경험")
        ])
        with patch("rag.jobs.certificate_scores", return_value={"sql": (50, "SQLD")}) as scores:
            expected = analyze_skills(1, original, job=job, include_fit=True)
            scores.reset_mock()
            with patch("agent.fit.parse", wraps=parse) as parser:
                prepared = scoring_profile(original)
                for jid in range(1, 61):
                    reply = analyze_skills(jid, prepared, job=job, include_fit=True)
                    self.assertEqual(reply, expected)
                    if jid in (20, 60):
                        self.assertEqual(parser.call_count, 3)
            scores.assert_called_once_with(["SQLD"])
        self.assertEqual(set(original), {"skills", "projects", "certificates"})
        self.assertEqual(set(expected), {"status", "answer", "checks", "sources", "stats", "fit"})

    def test_profile_is_reparsed_for_each_request(self):
        profile = {"skills": ["SQL"]}
        checks = [item("SQL 활용")]
        with patch("agent.fit.parse", wraps=parse) as parser:
            first = scoring_profile(profile)
            self.assertEqual(assess_fit(checks, first).rate, .5)
            profile["skills"] = ["Java"]
            self.assertEqual(assess_fit(checks, scoring_profile(profile)).rate, 0)
            self.assertEqual(assess_fit(checks, first).rate, .5)
            self.assertEqual(parser.call_count, 2)

    def test_internship_needs_a_deliverable_for_full_credit(self):
        for entry, points in [
            ("Java 인턴 1개월", 50), ("Java 인턴 6개월", 50),
            ("Java 인턴 개발 업무 담당", 50), ("Java 인턴 결과물 없음", 50),
            ("Java 인턴 중 결제 모듈 구현", 100), ("Java 인턴 결과물 보유", 100),
            ("Java 인턴 경험 없음", 0), ("Java 인턴 안 했어요", 0),
            ("Java 인턴 지원 예정", None), ("Python 인턴 결과물 보유", None),
        ]:
            with self.subTest(entry=entry):
                fit = assess_fit([item("Java 경험")], {"projects": [entry]})
                self.assertEqual(fit.items[0].points, points)

    def test_no_internship_does_not_erase_other_evidence(self):
        for evidence, expected in [("SQL 강의 수강", 50), ("SQL로 매출 분석 수행", 100)]:
            for projects in (["SQL 인턴 경험 없음", evidence], [evidence, "SQL 인턴 경험 없음"]):
                self.assertEqual(assess_fit([item("SQL")], {"projects": projects}).items[0].points, expected)

    def test_evidence_levels(self):
        for description, expected in [
            ("Java 경험 없음", 0), ("Java 전공 강의 수강", 50),
            ("Java 부트캠프 수료", 50), ("Java 단기 인턴 업무 보조", 50),
            ("Java 해커톤에서 직접 서버 구현", 100), ("인턴 1개월 Java 결제 모듈 구현", 100),
            ("Java 팀 프로젝트", None), ("JavaScript 앱 개발", None),
            ("Java 개발 예정", None), ("Java 강의 수강 예정", None),
            ("Java로 만들지 않았어요", None), ("인턴 2개월", None),
        ]:
            with self.subTest(description=description):
                fit = assess_fit([item("Java 경험")], {"projects": [description]})
                self.assertEqual(fit.items[0].points, expected)

    def test_denied_or_planned_training_is_not_knowledge(self):
        for entry in ("Java 학습 경험 없음", "Java 강의 미수강", "Java 교육을 수강하려고 합니다",
                      "Java 교육 신청만", "Java 강의 수강 예정", "Java 강의를 듣지 않았습니다",
                      "Java 수강 안함", "Java 수강 못함"):
            for field in ("skills", "projects"):
                with self.subTest(entry=entry, field=field):
                    fit = assess_fit([item("Java 개발 경험")], {field: [entry]})
                    self.assertEqual(fit.rate, 0)
        for entry in ("Java 수업을 수강했지만 실무 경험 없음", "Java 강의 수강, 개발 경험 없음", "Java 강의를 이미 수강했어요"):
            with self.subTest(entry=entry):
                fit = assess_fit([item("Java 개발 경험")], {"projects": [entry]})
                self.assertEqual(fit.rate, .5)
        fit = assess_fit([item("Java 개발 경험")], {"projects": ["Java 강의 미수강", "Java로 API 개발"]})
        self.assertEqual(fit.rate, 1)

    def test_learning_activity_title_is_not_a_completed_project(self):
        from agent.resume import apply

        for activity in ("강의", "부트캠프"):
            with self.subTest(activity=activity):
                row = dict(type=activity, name="직접 개발하고 Java로 배포하는 서비스", skills=["Java"],
                           months=None, output=False)
                profile = apply({}, [row])
                self.assertEqual(assess_fit([item("Java 개발 경험")], profile).rate, .5)

    def test_confirmed_average_and_one_vote_per_competency(self):
        checks = [item("SQL"), item("Git"), item("Java"), item("Linux"), item("Excel")]
        profile = {"projects": ["SQL 강의 수강", "SQL 부트캠프 수료", "Git 활용 경험",
                                "Java 사용 경험 없음", "Linux에서 배포"]}
        fit = assess_fit(checks, profile)
        self.assertEqual([s.points for s in fit.items], [50, 100, 0, 100, None])
        self.assertEqual(fit.rate, 0.5)
        self.assertIn("4개 근거 확인", fit.summary())
        self.assertIn("확인 필요 1건", fit.summary())
        profile["projects"].append("SQL로 주문 테이블 생성 쿼리 작성")
        self.assertEqual(assess_fit(checks, profile).rate, 0.6)

    def test_eligibility_and_preferred_stay_out_of_average(self):
        checks = [item("학력 : 대졸 이상", "met"), item("웹개발 경력 5년 이상", "met"),
                  item("해외 출장 가능자", "unmet"), item("기본 지식 보유"),
                  item("SQL", "met", "preferred")]
        self.assertEqual(assess_fit(checks, {"projects": ["SQL 활용 경험"]}).items, [])

    def test_java_development_does_not_prove_academy_completion(self):
        checks = [item("Java개발 관련 학원 수료"), item("Java 개발 경험")]
        fit = assess_fit(checks, {"projects": ["Java로 서버 개발"]})
        self.assertEqual([(unit.check_index, unit.score) for unit in fit.items], [(1, 100)])

    def test_training_with_alternative_experience_keeps_the_requirement_for_review(self):
        for text in ("교육과정 이수 또는 Java 개발 경험", "Java 개발 경험 또는 교육과정 이수"):
            with self.subTest(text=text):
                fit = assess_fit([item(text)], {"projects": ["Java로 서버 개발"]})
                self.assertEqual([unit.evidence for unit in fit.items], [text])
                self.assertIn("확인 필요", fit.items[0].reason)

    def test_silent_is_distinct_from_explicit_zero(self):
        checks = [item("SQL 활용 경험")]
        for profile in ({}, {"projects": ["SQL 프로젝트 이름"]}):
            self.assertEqual(assess_fit(checks, profile).rate, 0)
        self.assertEqual(assess_fit(checks, {"projects": ["SQL 경험 없음"]}).rate, 0)

    def test_project_actions_stay_with_their_technology(self):
        rows = [item(t) for t in ("PostgreSQL 활용 경험", "DB 설계 및 구성 경험",
                                 "Web API 설계 및 개발 경험", "Git 버전관리 사용 경험", "Linux OS")]
        profile = {"projects": ["PostgreSQL로 DB를 설계하고 Web API를 개발한 뒤 Git으로 버전을 관리하고 Linux에서 배포"]}
        self.assertEqual([s.points for s in assess_fit(rows, profile).items], [100, None, None, 100, 100])

    def test_certificate_is_specific_and_not_a_project(self):
        cert = item("정보처리기사 자격증 보유")
        skill = item("DB 설계 경험")
        fit = assess_fit([cert, skill], {"certificates": ["정보처리 기사"]})
        self.assertEqual([s.points for s in fit.items], [100, None])
        self.assertEqual(assess_fit([cert], {"certificates": ["SQLD"]}).rate, 0)

    def test_certificate_knowledge_is_not_work_history(self):
        profile = {"_cert_scores": {"db": (50, "정보처리기사"), "sql": (100, "SQLP")}}
        fit = assess_fit([item(t) for t in ("SQL 활용", "Python 및 SQL 활용 경험",
            "MySQL 운영 경험", "DB 설계 경험", "SQL 실무 경험", "SQLD 보유")], profile)
        self.assertEqual([c.score for c in fit.items], [100, 50, 0, 0, 0, 0])
        self.assertEqual(fit.rate, 0.25)

    def test_v3_learning_credit_does_not_change_eligibility(self):
        evidence = "Java 프로젝트 경험"
        req = dict(kind="required", name="Java", evidence=evidence, applies_to="공통", keywords=["Java"])
        job = dict(role="개발", posting_job_id=350, requirements=[req])
        with patch("agent.analysis.get_job_detail", return_value=job):
            reply = analyze_skills(350, {"projects": ["Java 강의 수강"]})
        self.assertEqual(set(reply), {"status", "answer", "sources", "checks", "stats"})
        self.assertIsNone(reply["stats"])
        self.assertEqual(reply["checks"], [item(evidence)])
        self.assertIn("직무적합도 50%", reply["answer"])
        self.assertIn("필수 요건 충족률 0%", reply["answer"])

    def test_skill_name_is_partial_evidence_and_never_stacks(self):
        checks = [item("SQL을 활용해 데이터를 추출하고 분석할 수 있는 분"), item("Python 개발 경험")]
        profile = {"skills": ["sql", "SQL"], "_cert_scores": {"sql": (50, "SQLD")}}
        fit = assess_fit(checks, profile)
        self.assertEqual([s.points for s in fit.items], [50, None])
        self.assertEqual(fit.rate, .25)
        self.assertIn("보유 기술", fit.items[0].reason)
        self.assertEqual(assess_fit([item("SQL 경험", "unmet")], profile).rate, 0)

    def test_aliases_and_project_phrasing(self):
        for text, project in [
            ("SQL 활용 경험", "SQL로 데이터를 추출하고 가공했습니다"),
            ("SQL 데이터 추출·가공", "SQL로 데이터를 추출하고 가공했습니다"),
            ("SQL 데이터 추출 및 가공 경험", "SQL로 데이터를 추출하고 가공했습니다"),
            ("데이터베이스 설계 경험", "DB 설계 경험"),
            ("서비스 데이터베이스를 설계하고 구축해 본 경험이 있는 분", "DB를 설계하고 구축했습니다"),
            ("데이터베이스 Migration을 수행해 본 경험", "PostgreSQL 마이그레이션 수행"),
            ("파이썬 활용 경험", "Python으로 서버를 구현했습니다"),
        ]:
            with self.subTest(text=text):
                fit = assess_fit([item(text)], {"projects": [project]})
                self.assertEqual(fit.rate, 1)

    def test_db_knowledge_credits_only_the_actions_demonstrated(self):
        text = "데이터베이스 보안, 백업 및 복구에 대한 이해도가 높은 분"
        check = item(text)
        for project, expected in [
            ("MySQL을 운영했고 AWS RDS에서 데이터 백업과 복구를 직접 수행했어", 50),
            ("Amazon RDS에서 백업하고 복원했습니다", 50),
            ("PostgreSQL 백업 및 복구를 수행했습니다", 50),
            ("AWS RDS에서 보안, 백업과 복구를 수행했습니다", 100),
            ("AWS RDS에서 DB를 운영했습니다", 0),
            ("Windows RDS 파일 백업과 복구를 수행했습니다", 0),
            ("AWS S3 백업 및 복구를 수행했습니다", 0),
            ("MySQL을 운영했고 S3에서 파일 백업과 복구를 수행했습니다", 0),
            ("AWS RDS 백업과 복구를 수행할 예정입니다", 0),
            ("AWS RDS에서 보안, 백업과 복구를 도입하고 싶습니다", 0),
            ("AWS RDS 백업을 공부해 보려고 준비했어요", 0),
            ("AWS RDS 백업과 복구를 동료가 수행했습니다", 0),
            ("AWS RDS와 별도로 S3에서 파일 백업 및 복구를 수행했어", 0),
            ("팀원이 AWS RDS 백업과 복구를 수행했습니다", 0),
            ("AWS RDS 백업과 복구를 수행하지 않았습니다", 0),
        ]:
            with self.subTest(project=project):
                unit = assess_fit([check], {"projects": [project]}).items[0]
                self.assertEqual(unit.score, expected)
                if expected == 50:
                    for term in ("백업", "복구", "보안 확인 필요"):
                        self.assertIn(term, unit.reason)

    def test_partial_knowledge_does_not_prove_practice_or_eligibility(self):
        text = "데이터베이스 보안, 백업 및 복구에 대한 이해"
        evidence = [text, "DB 보안, 백업 및 복구 실무 경험", "DB 백업 및 복구 경험",
                    "DB 백업 및 복구에 대한 이해와 경험", "AWS 환경에서 DB 운영 경험"]
        reqs = [dict(name=t, evidence=t, kind="required", applies_to="공통") for t in evidence]
        profile = {"projects": ["AWS RDS에서 백업과 복구를 직접 수행했습니다"]}
        result = analyze_skills(41, profile, job={"role": "DBA", "requirements": reqs}, include_fit=True)
        self.assertEqual([unit["score"] for unit in result["fit"]["items"]], [50, 0, 100, 100, 0])
        self.assertEqual(result["checks"][0]["result"], "unknown")
        self.assertEqual(assess_fit([item(text, "unmet")], profile).rate, 0)
        self.assertEqual(assess_fit([item("DB 보안 및 백업에 대한 이해와 경험")], profile).rate, 0)
        self.assertEqual(assess_fit([item("DB 보안 및 백업 실무 경험")],
                                    {"projects": ["MySQL 기초 강의를 수료함"]}).rate, 0)
        self.assertEqual(assess_fit([item("MySQL 및 PostgreSQL 백업 및 보안 지식")],
                                    {"projects": ["MySQL 백업을 수행했어요"]}).rate, 0)

    def test_compound_certificates_use_the_same_rule_in_analysis_and_fit(self):
        for text, held, expected in [
            ("정보처리기사 또는 SQLD", ["SQLD (SQL 개발자)"], 100),
            ("정보처리 기사 또는 정보처리 산업기사", ["정보처리기사"], 100),
            ("SQLD 및 정보처리기사", ["정보처리 기사", "SQLD"], 100),
            ("SQLD 및 정보처리기사", ["SQLD"], 0),
            ("SQLD 자격증 및 정보처리기사 자격증", ["SQLD"], 0),
            ("정보처리기사 또는 SQLD", [], 0),
            ("정보보안기사 또는 SQLD", ["SQLD"], 100),
            ("정보보안기사 및 SQLD", ["SQLD", "정보보안기사"], 100),
            ("전산회계 1급 및 SQLD", ["전산회계 1급", "SQLD"], 100),
        ]:
            with self.subTest(text=text, held=held):
                req = dict(name=text, evidence=text, kind="required", applies_to="공통")
                profile = {"certificates": held, "_cert_scores": {}, "projects": [text + " 강의 수강"]}
                reply = analyze_skills(1, profile, job={"role": "개발", "requirements": [req]}, include_fit=True)
                self.assertEqual(reply["checks"][0]["result"], "met" if expected else "unknown")
                self.assertEqual([c["score"] for c in reply["fit"]["items"]], [expected])
                self.assertEqual(assess_fit([item(text)], profile).rate, expected / 100)

    def test_work_does_not_substitute_for_explicit_certificates(self):
        profile = {"projects": ["정보보안 업무 수행", "회계 실습", "Java 개발 경험"],
                   "skills": ["정보보안", "회계", "Java"]}
        for text in ("정보보안기사 및 SQLD", "전산회계 1급 및 SQLD", "정보처리기사 및 Java 개발 경험"):
            with self.subTest(text=text):
                self.assertEqual(assess_fit([item(text)], profile).rate, 0)

    def test_knowledge_benchmark_does_not_require_holding_a_certificate(self):
        fit = assess_fit([item("SQLD 수준의 SQL 지식"), item("전산회계 프로그램을 활용한 회계 실무 경험")],
                         {"skills": ["SQL", "회계"]})
        self.assertEqual([c.score for c in fit.items], [50, 50])

    def test_duplicate_units_after_splitting_count_once_without_changing_checks(self):
        checks = [item("SQL 경험 및 Java 경험"), item("ㆍsql  경험."), item("SQL 설계 경험")]
        fit = assess_fit(checks, {"projects": ["SQL 활용 경험"]})
        self.assertEqual([(s.check_index, s.score) for s in fit.items], [(0, 100), (0, 0), (2, 0)])
        self.assertEqual(fit.rate, 1 / 3)
        self.assertEqual(len(checks), 3)

    def test_technology_boundaries_and_unverified_work(self):
        for target, other in [("Java", "JavaScript"), ("자바", "자바스크립트"),
                              ("SQL", "MySQL"), ("SQL", "SQLD"), ("Git", "GitHub")]:
            with self.subTest(target=target):
                profile = {"skills": [other], "projects": [other + " 활용 경험"]}
                self.assertEqual(assess_fit([item(target)], profile).rate, 0)
        for project in ["SQL로 추출하고 Python으로 가공", "SQL 데이터 가공 예정",
                        "팀원이 SQL로 가공", "SQL로 가공하지 않았습니다", "SQL 사용 경험 없음"]:
            with self.subTest(project=project):
                self.assertEqual(assess_fit([item("SQL 가공 경험")], {"projects": [project]}).rate, 0)
        self.assertEqual(assess_fit([item("DB 백업 경험")], {"projects": ["DB엔지니어 경력 2년"]}).rate, 0)

    def test_alternatives_are_one_vote_and_conjunction_requires_both(self):
        checks = [item("MySQL 또는 PostgreSQL 운영 경험"), item("MySQL 및 PostgreSQL 운영 경험")]
        profile = {"projects": ["Postgres 운영 경험"]}
        self.assertEqual([s.score for s in assess_fit(checks, profile).items], [100, 0])
        self.assertEqual(assess_fit(checks, {"skills": ["PostgreSQL"]}).rate, .5)

    def test_years_in_technical_work_do_not_prove_formal_eligibility(self):
        text = "MySQL 기반 데이터베이스를 2년 이상 운영해 본 경험이 있는 분"
        req = dict(kind="required", name="MySQL", evidence=text, applies_to="공통")
        job = dict(role="DBA", posting_job_id=441, requirements=[req])
        profile = {"career": "경력", "experience_years": 2}
        for extra, percent in [({}, 0), ({"skills": ["MySQL"]}, 50), ({"projects": ["MySQL 운영 경험"]}, 100)]:
            answer = analyze_skills(441, {**profile, **extra}, job=job)
            self.assertIn(f"직무적합도 {percent}%", answer["answer"])
            self.assertEqual(answer["checks"][0]["result"], "unknown")

    def test_certificate_names_and_technology_do_not_substitute_each_other(self):
        check = item("SQLD 보유")
        self.assertEqual(assess_fit([check], {"skills": ["SQL"]}).rate, 0)
        self.assertEqual(assess_fit([check], {"certificates": ["SQLD (SQL 개발자)"]}).rate, 1)
        profile = {"_cert_scores": {"sql": (100, "SQLP")}}
        self.assertEqual(assess_fit([item("SQL Server 활용")], profile).rate, 0)
        self.assertEqual(assess_fit([item("SQL 활용")], profile).rate, 1)
        self.assertEqual(assess_fit([item("SQL 프로젝트 경험")], profile).rate, 0)

    def test_paired_sql_certificate_titles_in_job_requirements(self):
        for evidence, held, expected in [
            ("SQLD (SQL 개발자) 보유", "SQLD", True),
            ("SQLP(SQL전문가) 자격증 필수", "SQLP", True),
            ("SQLD (SQL 개발자) 보유", "SQLP", False),
            ("SQLD (경력 2년) 보유", "SQLD", False),
        ]:
            with self.subTest(evidence=evidence, held=held):
                req = dict(kind="required", name=evidence, evidence=evidence, applies_to="공통")
                job = dict(role="DBA", posting_job_id=42, requirements=[req])
                profile = {"certificates": [held], "_cert_scores": {}}
                reply = analyze_skills(42, profile, job=job, include_fit=True)
                self.assertEqual(reply["checks"][0]["result"], "met" if expected else "unknown")
                if expected:
                    self.assertEqual(reply["fit"]["rate"], 1)
                else:
                    self.assertIn(reply["fit"]["rate"], (0, None))
