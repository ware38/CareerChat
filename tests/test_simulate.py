"""모의 프로필과 실제 분석 함수를 사용하며 API와 공유 DB에는 접속하지 않는다."""
import unittest
from datetime import date
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from agent.analysis import analyze_skills
from agent.resume import apply, rows_from
from agent.simulate import add, certificate_points, make_plan, score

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
        plan = self.plan(["SQL", "AWS", "Spring", "포토샵", "무역"], profile(), goal=100)
        kinds = [s["kind"] for s in plan["steps"]]
        self.assertEqual((kinds.count("부트캠프"), kinds.count("인턴") <= 1), (1, True))

    def test_배우기만_해서는_50점을_넘지_않는다(self):
        """요건에 '직접', '구축'이 있어도 수료나 인턴 기록에 해 본 것처럼 옮겨 적지 않는다."""
        for name in ("SQL을 직접 다뤄 본 분", "Linux 서버 구축 경험", "REST API 설계 및 구현 경험"):
            plan = make_plan(checks(name), profile(), 80, today=TODAY)
            self.assertEqual([s["after"] for s in plan["steps"]], [50.0, 100.0], name)
            self.assertEqual(plan["steps"][-1]["kind"], "프로젝트")

    def test_예상_점수는_이력에_추가하고_다시_분석한_점수와_같다(self):
        from frontend.resume import from_table, to_table
        self.table.return_value = TABLE + (("정보처리기사", "cs", 100),)
        person = dict(profile(("강의", "운영체제", ["Linux"], False)), career="신입")
        jobs = (["정보처리기사 자격증 보유자", "Java, Spring Boot 기반 백엔드 개발 경험"],
                ["SQLD 자격증", "Linux 서버 구축 경험"], ["Python과 SQL로 데이터를 직접 뽑고 다루실 수 있는 분", "Tableau 활용"],
                ["Java 및 JavaScript 기반 웹 개발", "Git 등 형상관리 도구 활용 능력", "RDBMS 및 SQL에 대한 이해"])

        def analyze(who, names):
            job = dict(posting_job_id=55, company="가", role="개발", requirements=[
                dict(kind="required", name=n, evidence=n, applies_to="공통") for n in names])
            return analyze_skills(55, dict(who, _cert_scores=certificate_points(who["certificates"], self.table())),
                                  job=job, include_fit=True)

        for names in jobs:
            first = analyze(person, names)
            plan = make_plan(first["checks"], person, 100, job=first["sources"][0], today=TODAY)
            self.assertEqual(plan["before"], round(first["fit"]["rate"] * 100, 1))
            rows = rows_from(person) + [r for s in plan["steps"] for r in s["rows"]]
            real = analyze(apply(person, from_table(to_table(rows))), names)  # 화면의 표에 적고 저장한 것과 같다
            self.assertEqual(plan["after"], round(real["fit"]["rate"] * 100, 1), names)
            self.assertGreater(plan["after"], plan["before"])

    def test_취득한_자격증은_처음_판정이_미충족이어도_반영한다(self):
        stale = [dict(c, result="unmet") for c in checks("정보처리기사 자격증 보유자")]
        plan = make_plan(stale, profile(), 80, today=TODAY)
        self.assertEqual([(s["title"], s["after"]) for s in plan["steps"]], [("정보처리기사 취득", 100.0)])

    def test_경력에게_인턴을_권하지_않는다(self):
        for career, expected in (("신입", True), ("경력", False)):
            # 실제 평가기는 공고의 '무역 사무'와 과정의 개별 주제 '무역', '사무'를 대조한다.
            plan = make_plan(checks("무역 사무"), dict(profile(), career=career), 100, today=TODAY)
            interns = [a for a in plan["steps"] + plan["others"] if a["kind"] == "인턴"]
            self.assertEqual(bool(interns), expected)
            if expected:
                self.assertEqual(interns[0]["rows"][0]["skills"], ["무역", "사무"])

    def test_모집이_끝난_과정은_계획에_넣지_않는다(self):
        plan = self.plan(["Kotlin", "포토샵", "알고리즘"], profile(), goal=100)
        self.assertNotIn("부트캠프", [s["kind"] for s in plan["steps"]])
        self.assertTrue(plan["others"] and not any(a["open"] for a in plan["others"]))

    def test_학력은_활동으로_채우라고_하지_않는다(self):
        self.assertEqual(self.plan(["학사 이상"], profile())["steps"], [])

    def test_경력_기간을_교육과_팀과제로_만들지_않는다(self):
        for name in ("네트워크 장비 운영 3년 이상", "MySQL 기반 데이터베이스를 2년 이상 운영해 본 경험이 있는 분",
                     "Java로 웹 서비스를 6개월 개발한 경험"):
            with self.subTest(name=name):
                plan = make_plan(checks(name), {"career": "경력"}, today=TODAY)
                self.assertEqual((plan["before"], plan["after"]), (0, 0))
                self.assertEqual(plan["steps"] + plan["others"], [])
                self.assertIn(name, plan["left"])

    def test_기간_포함_요건은_기존_점수만_유지하고_별도_기술은_추천한다(self):
        name = "MySQL 운영 2년 이상"
        person = {"career": "경력", "skills": ["MySQL"], "experience_years": 3}
        plan = make_plan(checks(name, "Python 개발 경험"), person, 100, today=TODAY)
        self.assertGreater(plan["after"], plan["before"])
        self.assertLess(plan["after"], 100)
        self.assertIn(name, plan["left"])
        for activity in plan["steps"] + plan["others"]:
            self.assertNotIn("2년", str(activity["rows"]))
        self.assertEqual(add(person, plan["steps"])["experience_years"], 3)

    def test_실제_과정에는_등록된_주제만_기재한다(self):
        plan = make_plan(checks("SQL 및 Oracle RAC 운영 경험"), profile(), today=TODAY)
        courses = [a for a in plan["steps"] + plan["others"] if "코드잇 스프린트 데이터 과학자" in a["title"]]
        self.assertTrue(courses)
        for course in courses:
            self.assertEqual(course["rows"][0]["skills"], ["SQL"])
            self.assertFalse(course["rows"][0]["output"])

    def test_같은_개수의_대안으로_바꾸면_선택한_활동_점수로_안내한다(self):
        from frontend import goal

        plan = dict(before=0, after=50, steps=[{}, {}], others=[{"rows": []}, {"rows": []}],
                    left=["성실한 소통"], items=[("Python 개발 경험", 0), ("성실한 소통", 0)])
        turn = {"profile": {}, "analysis": {"checks": [], "sources": [{}]}}
        with patch.object(goal, "st") as ui, patch.object(goal, "_compare"), \
                patch.object(goal, "make_plan", return_value=plan), \
                patch.object(goal, "_activity", side_effect=[False, False, True, True]), \
                patch.object(goal, "after", return_value=([("Python 개발 경험", 50), ("성실한 소통", 0)], 25)):
            ui.slider.return_value = 80
            ui.columns.return_value = [MagicMock() for _ in range(3)]
            goal.show_goal(turn, NS(goal=80), "test")
            self.assertIn("55%p", ui.info.call_args.args[0])
            self.assertIn("Python 개발 경험", ui.info.call_args.args[0])

    def test_세번째_활동만_고르면_그_조합의_상승폭만_표시한다(self):
        from frontend import goal

        steps = [dict(kind="프로젝트", title=f"실습 {i}", gain=gain, info="", url=None, rows=[])
                 for i, gain in enumerate((37.5, 12.5, 12.5), 1)]
        plan = dict(before=25, steps=steps, others=[], items=[])
        turn = {"profile": {}, "analysis": {"checks": [], "sources": [{}]}}
        with patch.object(goal, "st") as ui, patch.object(goal, "_compare"), \
                patch.object(goal, "make_plan", return_value=plan), \
                patch.object(goal, "after", return_value=([], 62.5)) as recalculate:
            ui.slider.return_value = 80
            ui.checkbox.side_effect = [False, False, True]
            ui.columns.return_value = [MagicMock() for _ in range(3)]
            goal.show_goal(turn, NS(goal=80), "test")
            self.assertEqual(recalculate.call_args.args[2], [steps[2]])
            for call in ui.checkbox.call_args_list:
                self.assertNotIn("%p", call.args[0])
            _, score, delta = ui.columns.return_value[1].metric.call_args.args
            self.assertEqual((score, delta), ("62.5%", "37.5%p"))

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
