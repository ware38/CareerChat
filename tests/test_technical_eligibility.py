"""실제 공고의 세부 역량 점수와 원문 단위 지원 조건 판정을 함께 검증한다."""
import unittest
from functools import partial

from agent.analysis import analyze_skills
from agent.dialog import Dialog
from frontend.roadmap import _check_row


LOCK = "RDBMS Lock 메커니즘 및 트랜잭션 격리 수준에 대한 이해를 보유하신 분"
LOCK_WORK = "MySQL에서 잠금과 트랜잭션 격리수준을 테스트했어"
BACKEND = "Java 및 Spring(Spring Boot)을 활용한 백엔드 서비스 및 REST API 개발 경험이 있으신 분"
BACKEND_WORK = "Java와 Spring Boot로 백엔드 서비스와 REST API를 직접 개발했어"
WEB = "웹 표준(HTML5, CSS3, JavaScript ES6+)에 대한 이해를 갖추신 분"
FRONT = "React, TypeScript를 활용한 프론트엔드 개발·운영 경험이 있으신 분"
GIT = "Git(GitHub)을 활용한 협업 경험이 있으신 분"
SCREEN_WORK = "HTML5, CSS3, JavaScript로 쇼핑몰 화면을 직접 개발했어"
FRONT_WORK = "React와 TypeScript로 쇼핑몰 프론트엔드를 직접 개발하고 운영했어"
GIT_WORK = "Git(GitHub)을 활용한 협업을 직접 수행했어"


class TechnicalEligibilityTest(unittest.TestCase):
    def test_reassessment_counts_conditions_separately_from_competencies(self):
        requirements = [
            "웹 애플리케이션 개발·운영 경험(신입~8년 이하) 또는 이에 준하는 역량을 보유하신 분",
            WEB, FRONT, BACKEND, "Oracle 등 RDBMS 설계 및 SQL 활용이 가능하신 분", GIT,
            "웹 서비스의 기본 동작 원리(HTTP, 네트워크, 브라우저)에 대한 이해를 갖추신 분",
        ]
        job = dict(role="백엔드", posting_job_id=101, requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="공통") for t in requirements])
        profile = dict(career="신입", skills=["SQL", "네트워크"], projects=[BACKEND_WORK])
        initial = analyze_skills(101, profile, job=job, include_fit=True)
        profile["projects"].extend([SCREEN_WORK, FRONT_WORK, GIT_WORK])
        updated = analyze_skills(101, profile, job=job, include_fit=True)
        self.assertEqual(initial["fit"]["rate"], 3 / 7)
        self.assertEqual(sum(c["result"] == "met" for c in initial["checks"]), 1)
        self.assertEqual(updated["fit"]["rate"], 6 / 7)
        self.assertEqual([c["result"] for c in updated["checks"]],
                         ["unknown", "met", "met", "met", "unknown", "met", "unknown"])
        self.assertIn("직무적합도 85.7%", updated["answer"])
        self.assertIn("필수 요건 충족률 57.1% · 필수 7건 중 4건 충족", updated["answer"])
        self.assertNotIn("확인 필요 0건", updated["answer"])
        self.assertNotIn("원문 조건은 추가 확인 필요", updated["answer"])
        for i in (1, 2, 3, 5):
            self.assertEqual(updated["fit"]["check_notes"][i], "")
            self.assertIn('class="cc-tag met"', _check_row(updated["checks"][i]))

    def test_direct_work_is_specific_to_the_whole_requirement(self):
        course = SCREEN_WORK.replace("개발했어", "개발하는 강의를 수강했어")
        self.assertEqual(self.analyze(WEB, course, "unknown"), [50])
        for need, work in [
            (WEB, "HTML5, CSS3, JavaScript 강의를 수강했어"),
            (WEB, SCREEN_WORK.replace("CSS3", "CSS")),
            (WEB, SCREEN_WORK.replace("개발했어", "개발 예제를 봤어")),
            (WEB, "HTML5, CSS3로 화면을 구현했어. JavaScript로 다른 화면을 개발했어"),
            (WEB, "팀원이 " + SCREEN_WORK),
            (WEB, SCREEN_WORK.replace("직접 개발했어", "개발하고 싶어")),
            (WEB + " 및 웹 접근성 검수 경험", SCREEN_WORK),
            ("JavaScript ES6+ 모듈 개발 경험", SCREEN_WORK),
            (FRONT, FRONT_WORK.replace("개발하고 운영", "개발")),
            (FRONT, FRONT_WORK.replace("TypeScript", "JavaScript")),
            (FRONT, FRONT_WORK.replace("프론트엔드", "백엔드")),
            (FRONT, FRONT_WORK.replace("운영했어", "운영하지 않았어")),
            (FRONT, FRONT_WORK.replace("운영했어", "운영할 거야")),
            (FRONT, "React와 TypeScript로 프론트엔드 개발·운영 강의를 수강했어"),
            (FRONT + " (3년 이상)", FRONT_WORK),
            (GIT, GIT_WORK.replace("GitHub", "GitLab")),
            (GIT, "팀원이 " + GIT_WORK),
            (GIT, "GitHub에서 버전 관리를 수행했어"),
        ]:
            with self.subTest(need=need, work=work):
                self.analyze(need, work, "unknown")

    def test_git_review_proves_collaboration_only_for_the_named_tool(self):
        need = "Git(GitHub)을 활용한 협업 경험이 있으신 분"
        work = "GitHub에서 팀원들과 풀 리퀘스트로 코드를 리뷰했고, Docker로 서비스를 AWS EC2에 배포했어."
        self.assertEqual(self.analyze(need, work, "met"), [100])
        for other in (work.replace("팀원들과", "팀원들이"), work.replace("GitHub", "GitLab"),
                      "GitHub Actions로 테스트 자동화", "GitHub에서 PR로 코드를 리뷰하고 싶어"):
            self.analyze(need, other, "unknown")
        self.analyze(need + " 및 리더 경험", work, "unknown")

    def test_selected_job_distinguishes_confirmed_conditions_gaps_and_plan(self):
        git = "Git(GitHub)을 활용한 협업 경험이 있으신 분"
        job = dict(role="백엔드", company="예시", posting_job_id=101, requirements=[
            dict(kind="required", name=text, evidence=text, applies_to="공통") for text in (BACKEND, git)
        ])
        dialog = Dialog(None, partial(analyze_skills, job=job, include_fit=True),
                        lambda *_: dict(status="ok", answer="준비 계획"))
        dialog.jobs = [job]
        dialog.profile["projects"] = [BACKEND_WORK]
        met = dialog.ask("방금 추천한 1번 공고에서 내가 충족하는 조건은 뭐야?")
        gaps = dialog.ask("이 공고에 지원하려면 어떤 역량을 보완해야 해?")
        plan = dialog.ask("목표 직무적합도를 80%로 설정하고 준비 로드맵을 만들어 줘.")
        self.assertIn(BACKEND, met["reply"]["answer"])
        self.assertNotIn(git, met["reply"]["answer"])
        self.assertIn(git, gaps["reply"]["answer"])
        self.assertNotIn(BACKEND, gaps["reply"]["answer"])
        self.assertIn("근거를 찾지 못한", gaps["reply"]["answer"])
        self.assertEqual(met["reply"]["checks"], gaps["reply"]["checks"])
        self.assertEqual(len(gaps["check_notes"]), 2)
        self.assertEqual((dialog.job_id, dialog.goal, plan["plan"]["answer"]), (101, 80, "준비 계획"))
        # 한 문장 안의 백엔드 서비스와 REST API는 각각 하나의 세부 역량이다.
        self.assertEqual(plan["analysis"]["fit"]["rate"], 2 / 3)

    def test_partial_score_does_not_mean_a_confirmed_condition(self):
        job = dict(role="개발", posting_job_id=1, requirements=[
            dict(kind="required", name=BACKEND, evidence=BACKEND, applies_to="공통")
        ])
        dialog = Dialog(None, partial(analyze_skills, job=job, include_fit=True), None)
        dialog.jobs = [job]
        dialog.profile["projects"] = ["Java와 Spring Boot로 주문 API를 직접 개발했어"]
        answer = dialog.ask("방금 추천한 1번 공고에서 내가 충족하는 조건은 뭐야?")["reply"]["answer"]
        self.assertIn("충족이 확인된 요건은 없어요", answer)
        self.assertIn("100점", answer)
        self.assertIn("추가 확인", answer)

    def analyze(self, evidence, project, expected, **extra):
        req = dict(kind="required", name=evidence, evidence=evidence, applies_to="공통")
        job = dict(posting_job_id=101, role="개발", requirements=[req])
        profile = dict(career="경력", projects=[project], **extra)
        reply = analyze_skills(101, profile, job=job, include_fit=True)
        self.assertEqual(reply["status"], "ok")
        check, = reply["checks"]
        self.assertEqual(check["evidence"], evidence)
        self.assertEqual(check["result"], expected)
        items = reply["fit"]["items"]
        for item in items:
            self.assertEqual(item["check_index"], 0)
        return [item["score"] for item in items]

    def test_system_project_accepts_same_domain_and_confirmed_work(self):
        for project in (
            "부트캠프에서 금융기관 시스템 구현 프로젝트를 진행했어",
            "금융기관 시스템을 직접 개발했습니다",
            "금융기관 유사 시스템 구축 프로젝트를 직접 진행했어",
            "금융기관 시스템 구축을 직접 했어",
            "SQL 활용 · 금융기관 시스템 구축 · 프로젝트 경험 · 결과물 보유",
        ):
            with self.subTest(project=project):
                self.assertEqual(self.analyze("금융기관 유사 시스템 구축 경험 가능자", project, "met"), [100])
        self.assertEqual(self.analyze("의료 서비스 개발 경험", "의료 서비스 구현 프로젝트를 수행했어", "met"), [100])

    def test_system_project_does_not_promote_courses_plans_or_other_peoples_work(self):
        requirement = "금융기관 유사 시스템 구축 경험 가능자"
        for project, score in (
            ("부트캠프에서 금융기관 시스템 구현 강의를 수강했어", 50),
            ("금융기관 시스템 구현 · 부트캠프 수료", 50),
            ("예약 시스템 구현 프로젝트를 진행했어", 0),
            ("금융기관 서비스 구현 프로젝트를 진행했어", 0),
            ("금융기관 시스템 설계 프로젝트를 진행했어", 0),
            ("금융기관 시스템 구현 프로젝트를 진행할 예정이야", 0),
            ("금융기관 시스템 구현 프로젝트를 진행하지 않았어", 0),
            ("팀원이 금융기관 시스템 구현 프로젝트를 진행했어", 0),
            ("친구가 금융기관 유사 시스템 구축 프로젝트를 진행했어", 0),
            ("금융기관 유사 시스템 구축 프로젝트를 진행했어?", 0),
        ):
            with self.subTest(project=project):
                self.assertEqual(self.analyze(requirement, project, "unknown"), [score])
        self.analyze(requirement + " 및 보안 교육 이수", "금융기관 시스템을 개발했어", "unknown")

    def test_lock_and_isolation_demonstrated_together(self):
        for project in (LOCK_WORK, "PostgreSQL의 락과 transaction isolation level을 분석했어"):
            with self.subTest(project=project):
                self.assertEqual(self.analyze(LOCK, project, "met"), [100])

    def test_lock_requires_both_concepts_and_own_experience(self):
        for project in (
            "MySQL 데이터베이스를 2년간 운영했어",
            "MySQL에서 Lock 경합을 분석했어",
            "MySQL에서 트랜잭션 격리 수준을 테스트했어",
            "MySQL 잠금과 트랜잭션 격리 수준 테스트 강의를 수강했어",
            "팀원이 MySQL에서 잠금과 트랜잭션 격리수준을 테스트했어",
            "MySQL에서 잠금과 트랜잭션 격리수준을 테스트하지 않았어",
        ):
            with self.subTest(project=project):
                self.assertNotIn(100, self.analyze(LOCK, project, "unknown"))

    def test_interview_answer_takes_precedence_over_technical_match(self):
        answer = dict(kind="required", name=LOCK, evidence=LOCK, result="unmet")
        session = dict(job_id=101, career="경력", answers=[answer])
        self.assertEqual(self.analyze(LOCK, LOCK_WORK, "unmet", _learning=session), [0])

    def test_order_api_alone_does_not_establish_rest(self):
        project = "Python 강의를 수강했고, Java와 Spring Boot로 주문 API를 직접 개발했어"
        service, api = self.analyze(BACKEND, project, "unknown")
        self.assertEqual(service, 100)
        self.assertLess(api, 100)

    def test_explicit_backend_and_rest_work_meets_one_combined_requirement(self):
        self.assertEqual(self.analyze(BACKEND, BACKEND_WORK, "met"), [100, 100])
        self.assertEqual(self.analyze(BACKEND, BACKEND_WORK.replace("REST API", "RESTful API"), "met"), [100, 100])

    def test_two_separate_projects_or_an_extra_constraint_need_review(self):
        self.analyze(BACKEND, "Java와 Spring Boot로 백엔드 서비스를 개발했어. Python으로 REST API를 개발했어", "unknown")
        self.analyze(BACKEND, BACKEND_WORK.replace("Spring Boot", "Spring"), "unknown")
        self.analyze(LOCK + " 및 학사 학위 보유자", LOCK_WORK, "unknown")
        self.analyze(LOCK, "MySQL 잠금 테스트 경험. MySQL 트랜잭션 격리 수준 분석 경험", "unknown")

    def test_selected_job_keeps_notes_aligned_without_changing_v3_checks(self):
        job = dict(role="개발", posting_job_id=101, requirements=[
            dict(name=text, evidence=text, applies_to="공통", kind=kind)
            for text, kind in [("Git", "preferred"), (BACKEND, "required"), (LOCK, "required")]
        ])
        dialog = Dialog(None, partial(analyze_skills, job=job, include_fit=True), None)
        dialog.job_id = 101
        dialog.profile["projects"] = ["Java와 Spring Boot로 주문 API를 개발했어", LOCK_WORK]
        turn = dialog.ask("이 공고 분석해줘", action="analyze")
        reply = turn["reply"]
        self.assertEqual(set(reply), {"status", "answer", "sources", "checks", "stats"})
        self.assertIn("REST 방식인지", reply["answer"])
        self.assertIn("필수 요건 충족률 50%", reply["answer"])
        self.assertEqual(len(turn["check_notes"]), 3)
        self.assertIn("REST API", turn["check_notes"][1])
        self.assertEqual(turn["check_notes"][2], "")
        check = reply["checks"][1]
        self.assertIn("확인할 내용", _check_row(check, turn["check_notes"][1]))
        self.assertNotIn("확인할 내용", _check_row(check))
        self.assertIn("&lt;내용&gt;", _check_row(check, "<내용>"))

    def test_total_experience_does_not_prove_a_specific_work_duration(self):
        for evidence, project in (
            ("RDBMS Lock 및 트랜잭션 격리 수준 테스트 경험 3년 이상", LOCK_WORK),
            (BACKEND.replace("개발 경험이", "개발 경험이 3년 이상"), BACKEND_WORK),
        ):
            with self.subTest(evidence=evidence):
                self.analyze(evidence, project, "unknown", experience_years=5)


if __name__ == "__main__":
    unittest.main()
