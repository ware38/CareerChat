"""API 키 없이 실행: python -m unittest tests.test_programs -v"""
import unittest
from datetime import date
from unittest.mock import patch

from agent.programs import PROGRAMS, describe, recommend
from agent.roadmap import build_roadmap

TODAY = date(2026, 12, 29)


def steps(*names):
    return [dict(name=n) for n in names]


class ProgramsTest(unittest.TestCase):
    def test_자료_형식(self):
        self.assertEqual(len({p["name"] for p in PROGRAMS}), len(PROGRAMS))
        for p in PROGRAMS:
            self.assertIn(p["kind"], ("부트캠프", "인턴"))
            self.assertTrue(p["url"].startswith("https://") and p["learn"] and p["who"])
            for days in (p["recruit"], p["period"]):
                known = [date.fromisoformat(d) for d in days if d]
                self.assertEqual(known, sorted(known))

    def test_부족한_요건을_많이_채우는_과정이_먼저다(self):
        rows = recommend(steps("SQL", "Python 활용 능력", "Tableau", "Excel"), "데이터 분석", today=TODAY)
        self.assertEqual((rows[0][0]["name"], len(rows[0][1])), ("아이티윌 데이터 분석 60기", 3))

    def test_지금_지원할_수_있는_과정만_권한다(self):
        later = date(2026, 12, 31)
        names = [p["name"] for p, _ in recommend(steps("SQL"), "데이터 분석", career="경력", today=later)]
        self.assertEqual(names, ["코드잇 스프린트 데이터 과학자"])
        self.assertIn("**모집 중** (~2027.01.27)", describe(recommend(steps("SQL"), today=later), later))

    def test_개강일만_알면_개강_전까지_권한다(self):
        rows = recommend(steps("Spring"), career="경력", today=TODAY)
        self.assertIn("2027.01.26 개강", describe(rows, TODAY))
        started = date(2027, 1, 26)
        self.assertIn("모집 종료", describe(recommend(steps("Spring"), career="경력", today=started), started))

    def test_모집_중인_과정이_없으면_최근에_끝난_하나만_다음_기수로_안내한다(self):
        rows = recommend(steps("알고리즘"), career="경력", today=TODAY)
        self.assertEqual(len(rows), 1)
        self.assertIn("모집 종료 (~2026.11.09), 다음 기수 확인", describe(rows, TODAY))
        self.assertEqual(recommend(steps("Swift"), career="경력", today=TODAY), [])  # 1년이 넘은 모집은 권하지 않는다

    def test_이미_시작한_과정은_모집_중으로_쓰지_않는다(self):
        rows = recommend(steps("포토샵"), today=TODAY)
        self.assertIn("이미 시작한 과정", describe(rows, TODAY))

    def test_요건에_맞는_과정이_없으면_직무로_찾는다(self):
        rows = recommend(steps("Linux"), "클라우드 서버 운영", today=TODAY)
        self.assertEqual((rows[0][0]["kind"], rows[0][1]), ("부트캠프", []))

    def test_자격증_이름의_일부를_직무로_착각하지_않는다(self):
        names = [p["name"] for p, _ in recommend(steps("전산회계"), "회계", today=TODAY)]
        self.assertEqual(names, ["미래내일 일경험(인턴형) 3차"])

    def test_인턴은_직무에_맞추고_없으면_일경험을_안내한다(self):
        names = [p["name"] for p, _ in recommend(steps("영어"), "해외영업", today=TODAY)]
        self.assertEqual(names, ["KOTRA 체험형 청년인턴 2027년 1기"])
        names = [p["name"] for p, _ in recommend(steps("용접"), "용접", today=TODAY)]
        self.assertEqual(names, ["미래내일 일경험(인턴형) 3차"])

    def test_경력에게는_인턴을_권하지_않는다(self):
        rows = recommend(steps("SQL"), "데이터 분석", career="경력", today=TODAY)
        self.assertEqual({p["kind"] for p, _ in rows}, {"부트캠프"})

    def test_로드맵_답변에_붙고_반환_형식은_그대로다(self):
        check = dict(kind="required", name="SQL", evidence="SQL 필수", result="unmet")
        data = dict(status="ok", answer="", sources=[dict(role="데이터 분석")], checks=[check], stats=None)
        with patch("agent.roadmap.get_schedules", return_value=[]), patch("agent.roadmap._default_client", return_value=None):
            out = build_roadmap(data, dict(career="신입"))
        self.assertIn("**부트캠프 · 인턴**", out["answer"])
        self.assertEqual(list(out), ["status", "answer", "steps", "certificates"])


if __name__ == "__main__":
    unittest.main()
