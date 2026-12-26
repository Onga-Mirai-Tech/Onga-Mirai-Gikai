"""「まちの計画」の説明文と、原典との照合の検査。"""

import json
import re
import unittest
from pathlib import Path

from pipeline.build import furigana as FG
from pipeline.build import site as S
from pipeline.verify import plan as V

ROOT = Path(__file__).resolve().parents[2]
PLAN = json.loads((ROOT / "masters" / "plan.json").read_text(encoding="utf-8"))


def make_site(**kw):
    base = dict(out=Path("x"), transcripts={}, fino={"K_1": 7}, threads=[], bills=[], speakers={},
                meetings={"2024-t7": {"name": "令和６年第７回定例会", "first": "2024-12-03",
                                      "last": "2024-12-13", "days": []}},
                slugs={}, member_bills={}, current_members=set(), summaries={}, kekka={}, plan=PLAN)
    return S.Site(**{**base, **kw})


def thread(title, on="2024-12-06"):
    return {"id": "2024-t7-q02-K_1", "meeting_id": "2024-t7", "meeting": "", "unid": "K_1", "on": on,
            "order": 2, "questioner": "遠賀太郎", "questioner_title": "７番議員", "responders": [],
            "turns": [{"seq": 1, "huid": 55}], "topics": [{"no": 1, "title": title}], "note": ""}


class TestPlanMaster(unittest.TestCase):
    def test_checked_against_the_sources(self):
        """書き換えたのに照合していないと、公開ページから消える。その前にここで気づく。"""
        self.assertTrue(V.is_verified(PLAN), "python -m pipeline.verify.plan を実行してください")

    def test_every_item_links_to_a_known_source(self):
        for where, _, refs, _ in V.iter_items(PLAN):
            with self.subTest(where):
                self.assertTrue(refs)
                for sid, _at in refs:
                    self.assertIn(sid, PLAN["sources"])

    def test_sources_are_official(self):
        for x in PLAN["sources"].values():
            self.assertRegex(x["url"], r"^https://(www\.town\.onga\.lg\.jp|laws\.e-gov\.go\.jp)/")

    def test_no_evaluative_words(self):
        """事業や計画の良し悪しを書かない。"""
        for where, text, _, _ in V.iter_items(PLAN):
            self.assertIsNone(re.search("素晴らし|画期的|残念|問題だ|べきだ|べきで|成功し|失敗し|無駄", text), where)


class TestCheck(unittest.TestCase):
    SRC = V.squash("計画期間 令和 8（2026）年度 → 令和２7（2045）年度　目標 18,000 人　平成 25 年 3 月　約 19.4ha")

    def test_finds_numbers_in_other_notations(self):
        self.assertEqual(V.check("2026年度から2045年度まで。18,000人。約19.4ヘクタール", self.SRC), [])
        self.assertEqual(V.check("2013年3月に策定", self.SRC), [])

    def test_reports_wrong_numbers(self):
        self.assertEqual(V.check("人口は19,000人", self.SRC), ["19000"])
        self.assertEqual(V.check("2030年まで", self.SRC), ["2030年"])
        self.assertEqual(V.check("約9.4ヘクタール", self.SRC), ["9.4"])

    def test_reports_quotes_that_are_not_in_the_source(self):
        self.assertEqual(V.check("「計画期間」と「住みよい町」", self.SRC), ["引用「住みよい町」"])

    def test_editing_the_text_removes_the_mark(self):
        edited = json.loads(json.dumps(PLAN))
        edited["glance"][0]["text"] += "。"
        self.assertFalse(V.is_verified(edited))


class TestPlanPage(unittest.TestCase):
    def test_every_summary_shows_its_source(self):
        page = S.render_plan(make_site())
        boxes = re.findall(r'<div class="(?:qa|box)">(.*?)</p></div>', page, re.S)
        self.assertGreater(len(boxes), 30)
        for b in boxes:
            self.assertRegex(b, r'class="cap">原典</span><a href="https://')

    def test_says_it_is_an_ai_summary_and_unofficial(self):
        page = S.render_plan(make_site())
        self.assertIn("AIが遠賀町の公開資料と法令から作った要約", page)
        self.assertIn("町の公式の説明ではありません", page)
        self.assertIn(S.TOP_NOTICE_HEAD, page)
        self.assertIn(S.FOOTER_PARTY_HEAD, page)
        # 点線の枠ごとに「AI要約」と書く
        self.assertEqual(page.count('<div class="ai'), len(re.findall(r'<div class="ai[^>]*><p class="tag"', page)))

    def test_topics_are_chosen_by_words_only(self):
        site = make_site(threads=[thread("遠賀川駅南地区の開発について"), thread("学校給食について")])
        for w in PLAN["council_words"]:
            self.assertGreaterEqual(len(w), 2)
        self.assertEqual([x["title"] for _, x in S.plan_topics(site)], ["遠賀川駅南地区の開発について"])
        page = S.render_plan(site)
        self.assertIn("#HUID55", page)
        self.assertNotIn("学校給食", page)

    def test_hidden_everywhere_when_not_verified(self):
        self.assertNotIn("まちの計画", FG.strip_marks(S.render_index(make_site(plan=None))))
        self.assertIn('href="plan/"', S.render_index(make_site()))


if __name__ == "__main__":
    unittest.main()
