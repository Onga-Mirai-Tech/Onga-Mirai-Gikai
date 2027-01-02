"""町のお知らせ（議会日程・意見募集）の検査。町のサーバーにはつながない。"""

import re
import unittest
from datetime import date

from pipeline.build import furigana as FG
from pipeline.build import site as S
from pipeline.common.http import Response
from pipeline.fetch import notices as N
from pipeline.tests.test_plan import make_site

DAY = date(2027, 2, 20)
SESSION, COMMENT = N.TOWN + "/site/gikai/99001.html", N.TOWN + "/soshiki/27/99002.html"


def page(body):
    return f'<div id="main_body">{body}</div><div id="section_footer"></div>'


PAGES = {
    N.SESSIONS: page('2027年2月19日更新 <a href="/site/gikai/99001.html">令和8年度第7回3月定例会</a>'),
    SESSION: page('会期予定表 <a href="/a.pdf">令和9年3月2日（火曜日）議事日程</a>'),
    N.LIVE: page("お知らせ 遠賀町議会3月定例会 Ｌｉｖｅ中継 3月 2日（火曜日） 9時30分から 3月 4日（木曜日） 9時30分から "
                 "遠賀町議会Live中継 ※令和6年9月定例会より字幕"),
    N.COMMENTS: page('<a href="/soshiki/27/99002.html">みどりの計画のパブリックコメントを実施します</a>'
                     '<a href="/soshiki/27/1.html">道の計画のパブリックコメントの結果</a>'),
    COMMENT: page("提出期限 令和9年3月12日（金曜日）17時15分必着 提出方法 持参"),
}


class Fake:
    def __init__(self, **kw):
        self.pages = {**PAGES, **kw.get("pages", {})}

    def get(self, url):
        return Response(url, 200, "", self.pages[url].encode("utf-8"))


def text(html):
    return re.sub(r"<[^>]+>", "", FG.strip_marks(html))


class TestRead(unittest.TestCase):
    def test_reads_all_days_and_deadlines(self):
        got = N.update({}, Fake(), DAY)
        self.assertEqual(got["sessions"], [{"name": "3月定例会", "url": SESSION, "days": [
            {"on": "2027-03-02", "time": "9時30分"}, {"on": "2027-03-04", "time": "9時30分"}]}])
        self.assertEqual(got["comments"], [
            {"name": "みどりの計画", "url": COMMENT, "until": "2027-03-12", "time": "17時15分"}])

    def test_unchanged_page_does_not_make_a_new_version(self):
        old = N.update({}, Fake(), DAY)
        self.assertIs(N.update(old, Fake(), date(2027, 2, 23)), old)
        self.assertIs(N.update(old, Fake(), date(2027, 3, 20)), old, "期限が過ぎただけでは PR にしない")

    def test_last_years_broadcast_page_is_not_mixed_in(self):
        live = page("お知らせ 遠賀町議会12月定例会 Live中継 12月 15日（火曜日） 9時30分から ※")
        got = N.update({}, Fake(pages={N.LIVE: live}), DAY)
        self.assertEqual(got["sessions"][0]["days"], [{"on": "2027-03-02"}])

    def test_year_comes_from_the_day_of_the_week(self):
        self.assertEqual(N.read_days("12月15日（火）", date(2027, 1, 2)), [(date(2026, 12, 15), "")])
        self.assertEqual(N.read_days("1月5日（火）", date(2026, 12, 28)), [(date(2027, 1, 5), "")])

    def test_wrong_day_of_the_week_is_an_error(self):
        with self.assertRaises(ValueError):
            N.read_days("令和9年3月2日（金曜日）", DAY)

    def test_unreadable_deadline_is_an_error(self):
        with self.assertRaises(ValueError):
            N.update({}, Fake(pages={COMMENT: page("期限は後日")}), DAY)


class TestShow(unittest.TestCase):
    def setUp(self):
        self.site = make_site(notices=N.update({}, Fake(), DAY))

    def test_next_session(self):
        h = S.upcoming(self.site, DAY)
        self.assertIn("3月2日（火） 9時30分から", text(h))
        self.assertIn('<li data-until="2027-03-02">', h)
        self.assertIn('data-from="2027-03-05" hidden', h)
        self.assertIn(SESSION, h)

    def test_past_days_are_left_out(self):
        h = S.upcoming(self.site, date(2027, 3, 3))
        self.assertNotIn("3月2日", text(h))
        self.assertIn("3月4日（木）", text(h))

    def test_says_so_when_nothing_is_announced(self):
        h = text(S.upcoming(self.site, date(2027, 3, 5)))
        self.assertIn("まだ町のホームページに出ていません（2027年2月20日時点）", h)

    def test_comments_disappear_after_the_deadline(self):
        self.assertIn("みどりの計画", text(S.comment_list(self.site, date(2027, 3, 12))))
        self.assertIn("町の意見募集", text(S.upcoming(self.site, date(2027, 3, 12))))
        self.assertEqual(S.comment_list(self.site, date(2027, 3, 13)), "")
        self.assertNotIn("町の意見募集", text(S.upcoming(self.site, date(2027, 3, 13))))

    def test_does_not_urge_anyone(self):
        for h in (S.upcoming(self.site, DAY), S.comment_list(self.site, DAY)):
            self.assertNotRegex(text(h), "ましょう|ぜひ|お寄せ|ご参加|しよう")


if __name__ == "__main__":
    unittest.main()
