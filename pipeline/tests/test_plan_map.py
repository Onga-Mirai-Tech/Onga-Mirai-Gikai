"""都市計画のページの地図の検査。"""

import re
import unittest
from xml.etree import ElementTree

from pipeline.build import furigana as FG
from pipeline.build import plan_map as PM
from pipeline.build import site as S
from pipeline.tests.test_plan import PLAN, ROOT, make_site

MAP = PM.load()
CSS = (ROOT / "site" / "assets" / "style.css").read_text(encoding="utf-8")


class TestPlanMap(unittest.TestCase):
    def setUp(self):
        self.page = FG.strip_marks(S.render_plan_toshi(make_site(plan_map=MAP)))

    def test_credit_and_caution_are_shown(self):
        self.assertIn("「国土数値情報（都市計画決定情報データ）」（国土交通省）</a>をもとに当サイトが作成", self.page)
        self.assertIn("土地ごとの確認には使えません", self.page)
        self.assertLess(self.page.index("土地ごとの確認には使えません"), self.page.index("<svg class=\"fig\""))

    def test_figure_is_well_formed_and_has_no_ruby(self):
        site = make_site(plan_map=MAP)
        svg = re.search(r'<svg class="fig".*?</svg>', FG.strip_marks(PM.render(MAP, S.esc)), re.S)[0]
        ElementTree.fromstring(svg)
        self.assertNotIn("<ruby>", svg)
        self.assertIn('id="map"', S.plan_map_section(site))

    def test_every_switch_has_a_style(self):
        """input を足しても CSS を足し忘れると、押しても何も起きない。"""
        for key, _name, _on in PM.LAYERS:
            self.assertIn(f"#ml-{key}:not(:checked) ~ .fig .{key}", CSS)
            self.assertIn(f'id="ml-{key}"', self.page)
        for z in MAP["zones"]:
            self.assertIn(f'#mz-{z["code"]}:checked ~ .fig .zone:not(.z{z["code"]})', CSS)

    def test_every_zone_is_explained(self):
        explained = {x["head"] for x in PLAN["zones"]}
        self.assertEqual({z["name"] for z in MAP["zones"]} | {"準防火地域"}, explained)

    def test_mismatch_with_the_town_document_is_noted(self):
        self.assertEqual([g[0] for g in PM.area_gaps(MAP, PLAN["districts"])], ["木守・浅木地区"])
        self.assertIn("合っていません", self.page)

    def test_page_works_without_the_map(self):
        self.assertNotIn('id="map"', S.render_plan_toshi(make_site()))

    @unittest.skipUnless(PM.RAW.exists(), "元のデータは非公開のデータリポジトリにある")
    def test_matches_the_source_data(self):
        self.assertEqual(PM.convert(), MAP)


if __name__ == "__main__":
    unittest.main()
