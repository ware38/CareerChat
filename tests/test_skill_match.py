"""실제 검수본에서 발견한 직무·기술 표기 변형과 복합 조건의 회귀 사례."""
import unittest

from rag.occupations import role_category
from rag.skill_match import matches, parse, requirement


class SkillMatchTest(unittest.TestCase):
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
