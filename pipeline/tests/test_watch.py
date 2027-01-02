"""「まちの計画」のもとの資料の点検の検査。町のサーバーにはつながない。"""

import copy
import json
import unittest
from datetime import date

from pipeline.build import site as S
from pipeline.common.http import FetchError, Response
from pipeline.verify import plan as V
from pipeline.verify import watch as W

PLAN = json.loads(V.PLAN.read_text(encoding="utf-8"))
SOUGOU = PLAN["sources"]["sougou"]["url"]
KIHON = PLAN["sources"]["kihon"]["url"]
LAW = PLAN["sources"]["law_toshi"]
DAY = date(2026, 12, 26)


def html_page(body):
    return f'<div id="main_body">{body}</div><div id="section_footer">連絡先</div>'


class FakeFetcher:
    """URL ごとに返すものを決めておく。例外を入れておくと、つながらないことにする。"""

    def __init__(self):
        self.pages, self.year, self.article = {}, 2024, "もとの条文"

    def get(self, url):
        x = self.pages.get(url)
        if isinstance(x, Exception):
            raise x
        if x is None and url == W.SOURCE_PAGE:
            x = f"<p>最新のデータは<b>{self.year}年度</b>（令和）版です。</p>"
        if x is None and "laws.e-gov" in url:
            x = "".join(f'<Article Num="{n}">{self.article}</Article>' for n in ("9", "12_5", "2", "96"))
        return Response(url, 200, "", (x or html_page("本文")).encode("utf-8"))

    def head(self, url):
        x = self.pages.get(url, "Last-Modified: Mon, 01 Jun 2026\nContent-Length: 10")
        if isinstance(x, Exception):
            raise x
        return Response(url, 200, x, b"")


class TestWatch(unittest.TestCase):
    def setUp(self):
        self.net = FakeFetcher()
        self.state, notes = W.run(PLAN, {}, self.net, DAY)
        self.assertEqual(notes, [], "初回は記録するだけ")

    def again(self, today=DAY, state=None):
        return W.run(PLAN, copy.deepcopy(state or self.state), self.net, today)

    def test_quiet_when_nothing_changed(self):
        state, notes = self.again()
        self.assertEqual((state, notes), (self.state, []))

    def test_every_source_is_watched(self):
        want = {x["url"] for x in PLAN["sources"].values()} | {W.TOWN_PLAN_URL, W.SOURCE_PAGE, W.COMMENTS[1]}
        self.assertEqual(set(self.state["seen"]), want)

    def test_new_plan_is_reported_once(self):
        self.net.pages[SOUGOU] = html_page('本文<a href="/uploaded/attachment/99999.pdf">第6次 後期基本計画</a>')
        state, notes = self.again()
        self.assertEqual([k for k, _ in notes], ["plan"])
        self.assertIn("[第6次 後期基本計画](https://www.town.onga.lg.jp/uploaded/attachment/99999.pdf)", notes[0][1])
        self.assertEqual(self.again(state=state)[1], [])

    def test_replaced_pdf(self):
        self.net.pages[KIHON] = "Last-Modified: Tue, 02 Jun 2026\nContent-Length: 11"
        self.assertIn("差し替えられました", self.again()[1][0][1])

    def test_changed_article(self):
        self.net.article = "新しい条文"
        notes = self.again()[1]
        self.assertEqual({k for k, _ in notes}, {"town"})
        self.assertTrue(any("第9条" in t and LAW["label"] in t for _, t in notes))

    def test_new_map_data_is_reported_once(self):
        self.net.year = 2025
        state, notes = self.again()
        self.assertEqual([k for k, _ in notes], ["map"])
        self.assertIn("2025年度版が出ました", notes[0][1])
        self.assertEqual(self.again(state=state)[1], [])

    def test_unreachable_page_is_reported_after_two_months_and_not_forgotten(self):
        self.net.pages[SOUGOU] = FetchError("404 Not Found: x")
        state, notes = self.again()
        self.assertEqual(notes, [])
        state, notes = self.again(state=state)
        self.assertEqual([k for k, _ in notes], ["error"])
        self.assertEqual(self.again(state=state)[1], [])
        self.assertEqual(state["seen"][SOUGOU], self.state["seen"][SOUGOU])

    def test_changed_layout_is_an_error_not_a_change(self):
        self.net.pages[SOUGOU] = "<main>作りが変わったページ</main>"
        state, notes = self.again()
        self.assertEqual(notes, [])
        self.assertIn(SOUGOU, state["errors"])

    def test_period(self):
        self.assertEqual(self.again(date(2026, 12, 31))[1], [])
        state, notes = self.again(date(2027, 1, 2))
        self.assertEqual([k for k, _ in notes], ["period"])
        self.assertEqual(self.again(date(2027, 2, 2), state)[1], [])
        state, notes = self.again(date(2027, 4, 2), state)
        self.assertIn("終わりました", notes[0][1])
        self.assertEqual(self.again(date(2027, 5, 2), state)[1], [])

    def test_page_says_the_period_is_over(self):
        self.assertNotIn("終わりました", S.plan_period(PLAN, date(2027, 3, 31)))
        self.assertIn("2027年3月で終わりました", S.plan_period(PLAN, date(2027, 4, 1)))

    def test_text_from_other_sites_cannot_act_as_markup(self):
        self.assertNotRegex(W.safe("@someone [x](http://a) `rm` <img> #1"), r"[@\[\]`<>#]")

    def test_notice(self):
        text = W.notice([("map", "地図"), ("plan", "計画")], DAY)
        self.assertEqual(text.splitlines()[0], "月次点検のお知らせ 2026-12-26：総合計画、地図のデータ")
        self.assertEqual(text.count("- [ ]"), 2)


if __name__ == "__main__":
    unittest.main()
