import unittest

from agent.conditions import project_clauses
from agent.profile import recover_profile, remember, visible_projects


class ProfileDedupTests(unittest.TestCase):
    work = "Python 강의를 수강했고, Java와 Spring Boot로 주문 API를 직접 개발했어"
    lock = "MySQL에서 잠금과 트랜잭션 격리수준을 테스트했어"
    short = "주문 API를 직접 개발했다."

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

    def test_model_sentence_and_short_summary_leave_only_the_original(self):
        profile = {}
        for work, summary in ((self.lock, self.lock[:-1] + "다."), (self.work, self.short)):
            message = work + ". 내 프로필에 반영해서 이 공고 적합도를 다시 계산해줘."
            for _ in range(2):
                changes = {"projects": [summary]}
                recover_profile(changes, message)
                self.assertEqual(changes["projects"], [work])
                remember(profile, changes, message)
        self.assertEqual(profile["projects"], [self.lock, self.work])

    def test_old_model_pairs_are_hidden_only_in_the_view(self):
        entries = [self.lock[:-1] + "다.", self.lock, self.short, self.work]
        saved = list(entries)
        self.assertEqual(visible_projects(entries), [self.lock, self.work])
        self.assertEqual(entries, saved)

    def test_repeated_work_can_change_speech_level(self):
        profile = {"projects": [self.lock]}
        for ending in ("다", "습니다", "어요"):
            message = self.lock[:-1] + ending + "."
            changes = {}
            recover_profile(changes, message)
            remember(profile, changes, message)
        self.assertEqual(profile["projects"], [self.lock])

    def test_other_work_with_the_same_suffix_remains_separate(self):
        others = [
            "Node.js로 주문 API를 직접 개발했다.", "결제 API를 직접 개발했다.",
            "팀원이 주문 API를 직접 개발했다.", "주문 API를 직접 개발하지 않았다.",
            "3개월간 주문 API를 직접 개발했다.", "주문 API를 직접 개발한 적이 없다.",
            "두 번째 프로젝트에서 주문 API를 직접 개발했다.",
        ]
        changes = {"projects": list(others)}
        recover_profile(changes, self.work)
        self.assertEqual(changes["projects"], [*others, self.work])
        self.assertEqual(visible_projects(changes["projects"]), [*others, self.work])

    def test_a_short_sentence_is_not_a_match_for_just_any_longer_sentence(self):
        for detail in ("팀원이", "카페 프로젝트에서", "2년간", "주문 관리 팀에서"):
            entries = [self.short, f"{detail} Java로 주문 API를 직접 개발했어"]
            self.assertEqual(visible_projects(entries), entries)

    def test_two_explicit_experiences_are_not_removed_as_tool_summaries(self):
        changes = {"projects": [self.short]}
        recover_profile(changes, f"{self.short} {self.work}.")
        self.assertEqual(changes["projects"], [self.short.rstrip("."), self.work])
        self.assertEqual(visible_projects(changes["projects"]), changes["projects"])

    def test_distinct_work_and_numeric_punctuation_survive(self):
        work = "Node.js로 1.5년간 주문 API를 구현했어"
        other = work.replace("주문", "결제")
        items = [work, other, work.replace("1.5", "15"), work.replace("Node.js", "Nodejs"),
                 "1,000건 분석", "1 000건 분석"]
        profile = {}
        remember(profile, {"projects": items}, "")
        self.assertEqual(profile["projects"], items)
