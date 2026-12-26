"""更新履歴の検査。"""

import json
import re
import unittest

from pipeline.build import furigana as FG
from pipeline.build import site as S
from pipeline.build import updates as U
from pipeline.tests.test_plan import make_site

DATA = json.loads(U.UPDATES.read_text(encoding="utf-8"))


def meeting(name, days):
    return {"name": name, "first": "2026-09-01", "last": "2026-09-01", "days": ["x"] * days}


class TestUpdates(unittest.TestCase):
    def test_entries_are_well_formed(self):
        for e in DATA["entries"]:
            with self.subTest(e["title"]):
                self.assertRegex(e["on"], r"^\d{4}-\d\d-\d\d$")
                self.assertIn(e["kind"], U.KINDS)
                self.assertTrue(e["text"])
                self.assertIsNone(re.match("https?:|/", e.get("href", "")))
        self.assertEqual([e["on"] for e in DATA["entries"]],
                         sorted((e["on"] for e in DATA["entries"]), reverse=True))

    def test_new_meetings_are_added_once(self):
        data = {"entries": [{"on": "2026-01-01"}], "recorded": {"a": 2}}
        now = {"a": meeting("第1回定例会", 3), "b": meeting("第2回定例会", 4)}
        added = U.add_meetings(data, now, "2027-01-05")
        self.assertEqual({e["title"] for e in added}, {"第1回定例会の日程を追加", "第2回定例会を追加"})
        self.assertEqual(data["entries"][-1]["on"], "2026-01-01")
        self.assertEqual(U.add_meetings(data, now, "2027-02-05"), [])

    def test_shown_on_the_page_and_the_top(self):
        site = make_site(updates=U.load())
        page = FG.strip_marks(S.render_updates(site))
        for e in DATA["entries"]:
            self.assertIn(e["title"], page)

    def test_top_shows_the_latest_two(self):
        top = FG.strip_marks(S.render_index(make_site(updates=U.load())))
        news = top[top.index('class="news"'):top.index("</section>")]
        latest = U.load()
        self.assertEqual(news.count("<li>"), 2)
        for e in latest[:2]:
            self.assertIn(e["title"], news)
        self.assertNotIn(latest[2]["title"], news)

    def test_top_mentions_the_plan_only_when_it_is_published(self):
        with_plan = FG.strip_marks(S.render_index(make_site()))
        self.assertIn("町が計画していること", with_plan)
        self.assertIn('<a href="plan/">まちの計画</a>を分野ごとに', with_plan)
        self.assertNotIn("計画", FG.strip_marks(S.render_index(make_site(plan=None))).split("<main>")[1].split("</main>")[0])

    def test_menu_has_the_same_links_as_the_footer(self):
        page = S.render_updates(make_site(updates=U.load()))
        navs = [re.findall(r'href="([^"]+)"', n) for n in re.findall(r"<nav .*?</nav>", page, re.S)]
        self.assertEqual(len(navs), 2)
        self.assertEqual(navs[0], navs[1])
        self.assertIn("../updates/", navs[0])


if __name__ == "__main__":
    unittest.main()
