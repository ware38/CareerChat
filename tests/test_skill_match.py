"""실제 검수본에서 발견한 직무·기술 표기 변형과 복합 조건의 회귀 사례."""
import unittest

from agent.conditions import project_clauses
from agent.fit import assess_fit
from rag.occupations import role_category
from rag.skill_match import matches, parse, requirement


class SkillMatchTest(unittest.TestCase):
    def test_tool_list_shares_an_action_but_separate_work_does_not(self):
        web = "웹 표준(HTML5, CSS3, JavaScript ES6+)에 대한 이해를 갖추신 분"
        front = "React, TypeScript를 활용한 프론트엔드 개발·운영 경험이 있으신 분"
        checks = [dict(kind="required", name=t, evidence=t, result="unknown") for t in (web, front)]
        for tools in ("HTML, CSS, JavaScript", "HTML5,CSS3,JavaScript", "HTML·CSS·JavaScript",
                      "HTML5，CSS3，JavaScript", "HTML, CSS 및 JavaScript"):
            with self.subTest(tools=tools):
                work = f"공동구매 서비스에서 {tools}로 주문 화면을 직접 개발했어"
                self.assertEqual(project_clauses(work), [work])
                self.assertEqual(assess_fit(checks, {"projects": [work]}).items[0].score, 100)
        for project, expected in [
            ("HTML5, CSS3, JavaScript 강의를 수강했고, React, TypeScript로 쇼핑몰을 개발하고 운영했어", [50, 100]),
            ("HTML, CSS, JavaScript 강의 수강, React와 TypeScript로 쇼핑몰 개발 및 운영", [50, 100]),
            ("HTML, CSS로 개발했고, JavaScript로 다른 화면을 개발했어", [0, 0]),
            ("React로 개발하고, TypeScript로 운영했어", [0, 0]),
            ("팀원이 HTML, CSS, JavaScript로 화면을 개발했어", [0, 0]),
            ("HTML, CSS, JavaScript로 화면을 개발하고 싶어", [0, 0]),
        ]:
            with self.subTest(project=project):
                fit = assess_fit(checks, {"projects": [project]})
                self.assertEqual([i.score for i in fit.items], expected)

    def test_git_usage_is_partial_and_collaboration_or_review_is_direct(self):
        evidence = "Git(GitHub)을 활용한 협업 경험이 있으신 분"
        check = dict(kind="required", name=evidence, evidence=evidence, result="unknown")
        for project, score in [
            ("GitHub에서 팀원들과 풀 리퀘스트로 코드를 리뷰했고, Docker로 서비스를 AWS EC2에 배포한 뒤 한 달간 운영했어", 100),
            ("GitHub에서 PR을 리뷰했어", 100),
            ("GitLab에서 동료와 Merge Request로 코드 리뷰를 진행했습니다", 100),
            ("Git으로 형상관리도 직접 수행했어", 50),
            ("Git으로 버전을 관리했어", 50),
            ("GitHub를 이용해 버전 관리를 수행했어", 50),
            ("Git으로 형상관리를 하고 싶어", 0),
            ("다른 팀원이 Git으로 형상관리를 수행했어", 0),
            ("Git으로 협업했어", 100),
            ("GitHub에서 팀원들과 협업했어", 100),
            ("GitHub Actions로 테스트를 자동화했어", 0),
            ("GitHub에 소스 코드를 공개했어", 0),
            ("GitHub에서 PR로 코드 리뷰를 받았어", 0),
            ("GitHub에서 팀원들이 PR로 코드를 리뷰했어", 0),
            ("GitHub에서 PR로 코드를 리뷰하지 않았어", 0),
            ("GitHub에서 PR로 코드를 리뷰하고 싶어", 0),
            ("GitHub에서 PR을 작성하고 제품을 리뷰했어", 0),
            ("GitHub에 문서를 작성했어. 팀원들과 PR로 코드를 리뷰했어", 0),
        ]:
            with self.subTest(project=project):
                result = assess_fit([check], {"projects": [project]})
                self.assertEqual(result.items[0].score, score)

    def test_job_domain_does_not_override_job_function(self):
        for title, expected in [
            ("정보보안 솔루션 영업 신입", "영업"),
            ("게임QA", "qa"),
            ("기계설계 엔지니어", "mechanical_design"),
            ("하드웨어 개발자", "hardware"),
            ("로봇 S/W 엔지니어", "software"),
            ("경비 보안", "시설보안"),
            ("보안 취약점 진단", "security"),
            ("로그 데이터 플랫폼 개발·구축 엔지니어", "data_engineering"),
            ("프론트 데스크", "unclassified"),
            ("DB손해보험 정보입력 실무자", "unclassified"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(role_category(title), expected)

    def test_variants_and_distinct_tools(self):
        for left, right in [
            ("JavaSc\nript", "JavaScript"), ("MS SQL", "SQL Server"),
            ("Maria DB", "MariaDB"), ("RESTful API", "RestAPI"),
            ("데이터모델링", "데이터 모델링"), ("NodeJS", "Node.js"),
            ("HTML5 / CSS3", "HTML 및 CSS"),
        ]:
            with self.subTest(left=left):
                self.assertTrue(parse(left).skills)
                self.assertEqual(parse(left).skills, parse(right).skills)
        for text in ["SQL Server", "My SQL", "Postgre SQL", "No SQL", "SQLD(SQL 개발자)"]:
            self.assertNotIn("sql", parse(text).skills)
        self.assertNotIn("java", parse("Java Script").skills)
        self.assertNotIn("analysis", parse("빅데이터분석기사").skills)
        self.assertNotIn("db", parse("DB손해보험").skills)

    def test_slash_between_complementary_technologies_requires_both(self):
        for text, entry in [("Java/Spring 개발 경험", "Java로 서버 개발"),
                            ("React / TypeScript 개발 경험", "React로 화면 개발")]:
            need = requirement(text)
            self.assertEqual(need.operator, "AND")
            self.assertFalse(matches(need, parse(entry), entry))
        entry = "Java와 Spring으로 서버 개발"
        self.assertTrue(matches(requirement("Java/Spring 개발 경험"), parse(entry), entry))

    def test_choice_and_shared_actions(self):
        for text in ("MySQL/PostgreSQL 운영 및 관리", "MySQL 또는 PostgreSQL 운영 및 관리", "MySQL/PostgreSQL 운영/관리"):
            need = requirement(text)
            self.assertEqual(need.operator, "OR")
            self.assertFalse(need.review)
            entry = "PostgreSQL 서버 운영 및 관리 경험"
            self.assertTrue(matches(need, parse(entry), entry))
            self.assertFalse(matches(need, parse("MySQL 운영 경험"), "MySQL 운영 경험"))

    def test_conflicting_or_ambiguous_branches_are_not_full_evidence(self):
        for text in ("Java 및 Spring 또는 Python 개발", "Java/Spring 또는 Python/Node.js 개발",
                     "Java 개발 또는 Python 분석", "Java + Spring 또는 Python 개발"):
            with self.subTest(text=text):
                need = requirement(text)
                self.assertTrue(need.review)
                self.assertFalse(matches(need, parse("Java 개발"), "Java 개발"))
        entry = "MySQL 또는 PostgreSQL 운영 경험"
        self.assertFalse(matches(requirement("MySQL 운영"), parse(entry), entry))

    def test_tool_alone_does_not_prove_underlying_concepts(self):
        cases = [
            ("OS(Windows/Linux 등) 커널 및 시스템 아키텍처 관련 기초 지식 보유",
             "Linux 사용 경험", "Linux 커널 및 시스템 아키텍처 분석 경험"),
            ("웹 서비스의 기본 동작 원리(HTTP, 네트워크, 브라우저)에 대한 이해",
             "네트워크 설정 경험", "HTTP 네트워크와 브라우저 원리 분석 경험"),
            ("데이터베이스 아키텍처 및 옵티마이저 이해도가 높으신 분",
             "DB 사용 경험", "DB 아키텍처 및 옵티마이저 분석 경험"),
        ]
        for text, basic, detailed in cases:
            with self.subTest(text=text):
                checks = [dict(kind="required", name=text, evidence=text, result="unknown")]
                self.assertLess(assess_fit(checks, {"projects": [basic]}).rate, 1)
                self.assertEqual(assess_fit(checks, {"projects": [detailed]}).rate, 1)
        profile = {"_cert_scores": {"network": (100, "CCNA")}}
        self.assertEqual(assess_fit([dict(checks[0], evidence=cases[1][0])], profile).rate, .5)

    def test_database_operations_do_not_prove_locks_and_isolation(self):
        text = "RDBMS Lock 메커니즘 및 트랜잭션 격리 수준에 대한 이해를 보유하신 분"
        check = dict(kind="required", name=text, evidence=text, result="unknown")
        for entry, expected in [
            ("DB 운영", 0), ("MySQL 데이터베이스를 2년간 운영했어", 0),
            ("MySQL에서 Lock 경합을 분석했어", 0),
            ("DB 트랜잭션 격리 수준을 테스트했어", 0),
            ("PostgreSQL에서 block 단위로 격리 수준 테스트", 0),
            ("MySQL에서 잠금과 트랜잭션 격리수준을 테스트했어", 100),
            ("RDBMS Lock 메커니즘 및 트랜잭션 격리 수준 분석 경험", 100),
            ("PostgreSQL의 락과 transaction isolation level을 분석했어", 100),
        ]:
            with self.subTest(entry=entry):
                fit = assess_fit([check], {"projects": [entry]})
                self.assertEqual(fit.items[0].score, expected)
        operations = "데이터베이스 운영 경력 5년 이상"
        fit = assess_fit([dict(check, name=operations, evidence=operations), check], {"projects": ["MySQL 운영"]})
        self.assertEqual([u.score for u in fit.items], [100, 0])

    def test_alternative_actions_and_alternative_tools_are_distinct(self):
        text = "SQL Server 운영 또는 개발 경력이 4년 이상 10년 이하이신 분"
        check = dict(kind="required", name=text, evidence=text, result="unknown")
        for project, expected in [("MS SQL 5년 운영", 1), ("SQL Server 개발 경험", 1),
                                  ("MySQL 운영 경험", 0), ("MS SQL 운영 또는 개발 경험", 0)]:
            with self.subTest(project=project):
                fit = assess_fit([check], {"projects": [project]})
                self.assertEqual(fit.rate, expected)
                unit = fit.as_dict()["items"][0]
                self.assertEqual((unit["operator"], unit["action_operator"], unit["duration"]), ("AND", "OR", True))
        for text, project in [("머신러닝 또는 통계 모델을 활용한 모델 개발 경험", "통계 모델 개발 경험"),
                              ("5년 이상의 MS SQL 또는 RDB 경험이 있으신 분", "PostgreSQL 운영 경험"),
                              ("C 또는 C++ 사용 능력", "C 언어 사용 경험")]:
            with self.subTest(text=text):
                fit = assess_fit([dict(check, name=text, evidence=text)], {"projects": [project]})
                self.assertEqual(fit.rate, 1)
                self.assertEqual(fit.as_dict()["items"][0]["operator"], "OR")

    def test_unresolved_alternatives_need_review(self):
        for text in ["클라우드 또는 IT 인프라 분야 실무", "Linux 기반 제품 개발 또는 배포 자동화 경력"]:
            self.assertTrue(requirement(text).review)
        self.assertFalse(requirement("Python 개발 경력 또는 이에 준하는 역량").review)
