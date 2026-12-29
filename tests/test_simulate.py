"""API 키와 B의 코드 없이 실행: python -m unittest tests.test_simulate -v"""
import unittest
from datetime import date
from types import SimpleNamespace as NS
from unittest.mock import patch

from agent.resume import apply
from agent.simulate import add, after, certificate_points, make_plan, score

TODAY = date(2026, 12, 29)


def checks(*names):
    return [dict(kind="required", name=n, evidence=n, result="unknown") for n in names]


def assess(items, profile):
    """B 대신 쓰는 간단한 계산. 결과물이 있으면 100, 배우기만 했으면 50, 없으면 None."""
    def points(name):
        found = [100 if "결과물" in p else 50 for p in profile.get("projects", []) if name.casefold() in p.casefold()]
        return max(found, default=100 if name.split()[0] in profile.get("certificates", []) else None)
    return [NS(name=c["name"], points=points(c["name"])) for c in items]


def profile(*rows):
    return apply({}, [dict(type=t, name=n, skills=s, months=None, output=o) for t, n, s, o in rows])


TABLE = (("SQLD (SQL 개발자)", "sql", 50), ("SQLP (SQL 전문가)", "sql", 100), ("리눅스마스터 2급", "linux", 50))


class SimulateTest(unittest.TestCase):
    def setUp(self):
        table = patch("agent.simulate.certificate_table", return_value=())
        self.table = table.start()
        self.addCleanup(table.stop)

    def plan(self, names, person, goal=80):
        return make_plan(checks(*names), person, goal, today=TODAY, assess=assess)

    def test_증명할_이력이_없으면_0점이다(self):
        items, rate = score(checks("Python", "AWS"), profile(("프로젝트", "분석", ["Python"], True)), assess)
        self.assertEqual((items, rate), ([("Python", 100), ("AWS", 0)], 50.0))

    def test_배우고_나서_프로젝트로_목표를_채운다(self):
        person = profile(("프로젝트", "분석", ["Tableau"], True))
        plan = self.plan(["SQL", "Python", "Tableau"], person)
        self.assertEqual([s["kind"] for s in plan["steps"]], ["부트캠프", "프로젝트"])
        self.assertEqual((plan["before"], [s["after"] for s in plan["steps"]]), (33.3, [66.7, 100.0]))
        self.assertEqual(plan["after"], 100.0)
        self.assertEqual(len(person["evidence"]), 1)  # 실제 이력은 바뀌지 않는다

    def test_목표를_채우면_멈춘다(self):
        plan = self.plan(["SQL", "Python"], profile(), goal=50)
        self.assertEqual((len(plan["steps"]), plan["after"]), (1, 50.0))
        done = self.plan(["Python"], profile(("프로젝트", "분석", ["Python"], True)))
        self.assertEqual((done["steps"], done["before"]), ([], 100.0))

    def test_맞는_과정이_없어도_먼저_배우고_프로젝트를_한다(self):
        plan = self.plan(["Rust"], profile())
        self.assertEqual([(s["kind"], s["after"]) for s in plan["steps"]], [("교육", 50.0), ("프로젝트", 100.0)])

    def test_오래_걸리는_과정은_하나씩만_권한다(self):
        plan = self.plan(["SQL", "포토샵", "Kotlin", "AI", "무역"], profile(), goal=100)
        kinds = [s["kind"] for s in plan["steps"]]
        self.assertEqual((kinds.count("부트캠프"), kinds.count("인턴") <= 1), (1, True))

    def test_배우기만_해서는_50점을_넘지_않는다(self):
        """요건에 '직접'이 있어 계산 함수가 100점을 줘도 수료만 한 활동은 50점까지만 인정한다."""
        def generous(items, person):
            return [NS(name=c["name"], points=100 if person.get("projects") else None) for c in items]
        plan = make_plan(checks("SQL을 직접 다뤄 본 분"), profile(), 80, today=TODAY, assess=generous)
        self.assertEqual([(s["kind"], s["after"]) for s in plan["steps"]], [("부트캠프", 50.0), ("프로젝트", 100.0)])

    def test_인턴은_3개월_이상일_때만_100점까지_인정한다(self):
        def generous(items, person):
            return [NS(name=c["name"], points=100 if person.get("projects") else None) for c in items]
        intern = lambda months: dict(kind="인턴", rows=[dict(type="인턴", name="인턴", skills=["SQL"], months=months, output=False)])
        rates = [after(checks("SQL"), profile(), [intern(m)], generous)[1] for m in (1.8, 3, None)]
        self.assertEqual(rates, [50.0, 100.0, 50.0])

    def test_B의_계산으로_자격증과_프로젝트가_오른다(self):
        self.table.return_value = TABLE
        plan = make_plan(checks("SQL 활용 능력", "Linux 또는 Windows 서버 운영 경험"), profile(), 100, today=TODAY)
        self.assertIn("SQLD 취득", [a["title"] for a in plan["steps"] + plan["others"]])
        self.assertNotIn("SQLP 취득", [a["title"] for a in plan["steps"] + plan["others"]])
        self.assertEqual((plan["before"], plan["after"]), (0.0, 100.0))

    def test_자격증_점수표는_최고점_하나만_쓴다(self):
        self.assertEqual(certificate_points(["sqld", "SQL 전문가"], TABLE), {"sql": (100, "SQLP (SQL 전문가)")})

    def test_태도_요건은_활동을_지어내지_않는다(self):
        plan = self.plan(["원활한 의사소통 능력"], profile())
        self.assertEqual((plan["steps"], plan["left"], plan["after"]), ([], ["원활한 의사소통 능력"], 0.0))
        self.assertEqual(self.plan(["새로운 기술 및 개발환경에 대한 학습 의지"], profile())["steps"], [])

    def test_요구한_자격증은_취득_활동으로_권한다(self):
        plan = self.plan(["정보처리기사 자격증 보유"], profile())
        self.assertEqual((plan["steps"][0]["kind"], plan["after"]), ("자격증", 100.0))

    def test_점수는_내려가지_않고_평가할_역량이_없으면_None이다(self):
        plan = self.plan(["SQL", "AWS", "Rust", "소통 능력"], profile(), goal=100)
        rates = [plan["before"]] + [s["after"] for s in plan["steps"]]
        self.assertEqual(rates, sorted(rates))
        self.assertIsNone(self.plan([], profile()))
        self.assertEqual(add(profile(), [])["projects"], [])


if __name__ == "__main__":
    unittest.main()
