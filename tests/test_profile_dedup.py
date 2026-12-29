import unittest

from agent.conditions import project_clauses
from agent.profile import recover_profile, remember, visible_projects


class ProfileDedupTests(unittest.TestCase):
    work = "Python 강의를 수강했고, Java와 Spring Boot로 주문 API를 직접 개발했어"

    def test_recovered_sentence_wins_over_tool_variants(self):
        message = self.work + ". 내 프로필에 반영해서 이 공고 적합도를 다시 계산해줘."
        profile = {}
        for variant in (self.work.replace(",", "") + ".", self.work.replace(", ", ","), self.work):
            changes = {"projects": [variant, "Java", "Java와 Spring Boot로 주문 API를 직접 개발했어"]}
            recover_profile(changes, message)
            self.assertEqual(changes["projects"], [self.work])
            remember(profile, changes, message)
            self.assertEqual(profile["projects"], [self.work])
        self.assertEqual(project_clauses(profile["projects"][0]),
                         ["Python 강의를 수강", "Java와 Spring Boot로 주문 API를 직접 개발했어"])

    def test_repeated_message_keeps_first_original(self):
        profile = {"projects": [self.work]}
        plain = self.work.replace(",", "")
        changes = {}
        recover_profile(changes, plain)
        remember(profile, changes, plain)
        self.assertEqual(profile["projects"], [self.work])

    def test_old_chat_reopens_without_duplicating_or_rewriting_history(self):
        entries = [self.work.replace(",", "") + ".", self.work, self.work.replace(",", "，")]
        saved = list(entries)
        self.assertEqual(visible_projects(entries), [self.work])
        self.assertEqual(entries, saved)

    def test_distinct_work_and_numeric_punctuation_survive(self):
        work = "Node.js로 1.5년간 주문 API를 구현했어"
        other = work.replace("주문", "결제")
        items = [work, other, work.replace("1.5", "15"), work.replace("Node.js", "Nodejs"),
                 "1,000건 분석", "1 000건 분석"]
        profile = {}
        remember(profile, {"projects": items}, "")
        self.assertEqual(profile["projects"], items)
