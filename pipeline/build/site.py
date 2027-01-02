"""静的サイトを生成する。

P3（閲覧MVP）は**原文のみ**。AI要約はP4で足す。

- ページはビルド時に事前生成する。各ページに固有URLとOGPを持たせるため
- 外部からは何も読み込まない。フォントも端末が持っているものだけ
- JSはUI補助と検索にだけ使う（P5）
- スマホでの閲覧を最優先にする

出力先は `dist/`（git管理外）。

    python -m pipeline.build.site                令和元年5月以降を生成
    python -m pipeline.build.site --all          平成17年から全部
    python -m pipeline.build.site --limit-meetings 3   動作確認用
"""

from __future__ import annotations

import argparse
import collections
import functools
import hashlib
import html
import json
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from pipeline.build import furigana as FG
from pipeline.build import plan_map as PM
from pipeline.build import updates as U
from pipeline.common.http import decode_cp932
from pipeline.fetch import notices as N
from pipeline.fetch.voices import unid_to_date
from pipeline.parse import transcript as T
from pipeline.verify.plan import is_verified as plan_is_verified
from pipeline.verify.plan import pdf_page as plan_pdf_page

# このサイト自身のソースコードの公開先。フッターの「ソースコード（GitHub）」から辿れるようにする
# （本家みらい議会の FORK_GUIDELINES.md に倣う。fork ではないので義務ではない）。
SOURCE_URL = "https://github.com/Onga-Mirai-Tech/Onga-Mirai-Gikai"

# スタイルシートの実体。中身の印をURLに付けて、古いCSSが残らないようにする。
CSS_SOURCE = Path(__file__).resolve().parents[2] / "site" / "assets" / "style.css"

# 本家「みらい議会」のFork ガイドラインに合わせ「みらい議会＠地域名」の形にする（2026-09-24）。
# https://github.com/team-mirai/mirai-gikai/blob/develop/FORK_GUIDELINES.md
# コードは流用していないので fork ではないが、名称を借りている以上この形に従う。
SITE_NAME = "みらい議会＠遠賀町"
# 公開は令和元年〜を先行する（docs/設計ドラフト.md「2. 決定事項」）
DEFAULT_FROM = date(2019, 5, 1)

# 会議録検索システム（VOICES）。他の自治体で使うときは、ここと
# pipeline/fetch/voices.py の BASE を書き換える。
# 2026年12月に町のサーバー（iasb-sv.town.onga.lg.jp）から移った。
VOICES_TOP = "https://onga.gijiroku.com/gikai/index.html"
# 町HPの都市計画の一覧。「まちの計画」の資料はここから辿れる
TOWN_PLAN_URL = "https://www.town.onga.lg.jp/life/5/19/88/"
VOICES_BODY = (
    "https://onga.gijiroku.com/gikai/voices/cgi/voiweb.exe"
    "?ACT=203&FINO={fino}&HATSUGENMODE=1&HYOUJIMODE=0&STYLE=0"
)

# 本番のURL。SNSで共有したときの画像は絶対URLでないと読まれない。
SITE_URL = "https://miraigikai.onga-mirai-tech.com"

# ロゴ（C案「川と芽」）。外部読み込みをしないのでSVGを直接埋める。
LOGO_SVG = (
    '<svg width="30" height="30" viewBox="0 0 40 40" aria-hidden="true">'
    '<path d="M4 30 C 12 30, 14 24, 22 24 S 32 27, 36 25" fill="none" stroke="currentColor" '
    'stroke-width="2.4" stroke-linecap="round" opacity=".4"/>'
    '<path d="M4 35 C 12 35, 14 29, 22 29 S 32 32, 36 30" fill="none" stroke="currentColor" '
    'stroke-width="2.4" stroke-linecap="round" opacity=".25"/>'
    '<path d="M20 22 V 11" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>'
    '<path d="M20 15 C 20 10, 24 7, 28 7 C 28 12, 24 15, 20 15 Z" fill="currentColor"/>'
    '<path d="M20 19 C 20 15.5, 17 13.5, 14 13.5 C 14 17, 17 19, 20 19 Z" fill="currentColor" opacity=".55"/>'
    "</svg>"
)

FOOTER_HEAD = "遠賀町・遠賀町議会が公式に提供しているWEBサイトではありません"
FOOTER_BODY = (
    "遠賀町公式HPに公開されている情報を基にしたAI要約を含みます。"
    "正確な内容は必ず原典（遠賀町議会 会議録検索システム）をご確認ください。"
)
FOOTER_OSS = "なお、本WEBサイトはチームみらいが公開しているOSSを参考に作成されています。"

# 政党との関係の断り。見出しは本家のFork ガイドラインが指定する文言そのまま。
# 「政治思想が異なる」とは書かない。別の思想があると書けば、それも一つの立場になる。
# このサイトの立場は「どの政党の側にも立たない」ことなので、関係がないことと、
# 支持も宣伝もしないことを書く（2026-09-24）。
FOOTER_PARTY_HEAD = "これは政党チームみらいが運営しているものではありません"
FOOTER_PARTY_BODY = (
    "特定の政党・政治団体の立場に立つものではなく、"
    "チームみらいを含むいずれの政党の主張や政策を支持・宣伝するものでもありません。"
)

# 全ページの先頭に出す断り。フッターの断りは最後まで読まないと目に入らないため、
# 町・議会・政党チームみらいと関係がないことを最初に示す（2026-10-19、町からの依頼）。
# ヘッダーと違って画面に固定はしない。スマホでは本文の場所を取りすぎる。
TOP_NOTICE_HEAD = "遠賀町・遠賀町議会、政党チームみらいとは関係のない、個人運営の非公式サイトです。"
TOP_NOTICE_BODY = "AI要約を含みます。正確な内容は必ず原典（会議録）をご確認ください。"

_BILL_NO_RE = re.compile(r"^(.+?)第(\d+)号$")
_KIND_SLUG = {
    "議案": "b", "発議": "h", "発委": "hi", "報告": "r", "意見書案": "i",
    "決議案": "k", "請願": "s", "陳情": "c", "選挙": "e", "推薦": "su", "指定": "si",
    "承認": "sn", "諮問": "sm",
}


def esc(s: str) -> str:
    """会議録の発言・人名など、**ふりがなを付けない文字**をHTMLに入れる。

    付けない印も一緒に付ける（pipeline/build/furigana.py）。
    自動の読みが公式の記録の上に載ると、読みの誤りが原文の誤りのように見えるため。
    """
    return FG.mark_source(esc_text(s))


def esc_text(s: str) -> str:
    """このサイトが書いた文、AI要約、見出しに使う公式の文言（質問事項・議案名・会議名）を
    HTMLに入れる。ふりがなを付けてよい。"""
    return html.escape(FG.strip_marks(s or ""), quote=True)


def paragraphs(text: str) -> str:
    """原文を段落に割る。会議録は改行＋全角スペースで段落が始まる。"""
    out = []
    for block in (text or "").split("\n"):
        block = block.strip("　 ")
        if block:
            out.append(f"<p>{esc(block)}</p>")
    return "".join(out) or "<p></p>"


def bill_slug(bill_id: str) -> str:
    """「2026-t3-b議案第42号」→「2026-t3-b41」相当のURL用の名前。"""
    meeting, _, number = bill_id.partition("-b")
    m = _BILL_NO_RE.match(number)
    if not m:
        return re.sub(r"[^A-Za-z0-9\-]", "-", bill_id)
    kind, no = m.groups()
    return f"{meeting}-{_KIND_SLUG.get(kind, 'x')}{no}"


def thread_slug(thread: dict) -> str:
    """「2026-t3-q01-K_R08060900031」→「2026-t3-q01」。同じ会議で日をまたぐ場合に備えて日付を足す。"""
    return f"{thread['meeting_id']}-{thread['on'].replace('-', '')}-q{thread['order']:02d}"


@dataclass
class Site:
    out: Path
    transcripts: dict[str, T.Transcript]
    fino: dict[str, int]
    threads: list[dict]
    bills: list[dict]
    speakers: dict[str, dict]
    meetings: dict[str, dict]
    slugs: dict[str, str]
    # 氏名 → その人が発言した議案（議案での発言の索引）
    member_bills: dict[str, list[dict]]
    # いちばん新しい会議の出欠表に載っている議員＝現職
    current_members: set[str]
    # 議案ID・一般質問ID → AI要約。検証を通ったものだけ入れる
    summaries: dict[str, dict]
    # 議案ID → 町HP「審議案件・結果」PDFの議決結果。表記が違うときに併記する
    kekka: dict[str, dict]
    # ふりがなを付ける。None なら付けない（テスト用）
    furigana: FG.Furigana | None = None
    # 「まちの計画」の説明文。原典との照合を通っていなければ None（ページもリンクも出さない）
    plan: dict | None = None
    # 都市計画のページの地図（masters/plan_map.json）
    plan_map: dict | None = None
    # 更新履歴（新しい順）
    updates: list[dict] | tuple = ()
    # 町のお知らせ（議会日程・意見募集。masters/notices.json）
    notices: dict | None = None

    def voices_url(self, unid: str, huid: int | None = None) -> str:
        f = self.fino.get(unid)
        if f is None:
            return ""
        url = VOICES_BODY.format(fino=f)
        return f"{url}#HUID{huid}" if huid else url


# ---------------------------------------------------------------- テンプレート

@functools.lru_cache(maxsize=1)
def css_version(path: str) -> str:
    """スタイルシートの中身から短い印を作り、URLに付ける。

    静的サイトなので、見た目を直しても**閲覧者のブラウザが古いCSSを持ち続ける**。
    中身が変わったときだけURLが変わるようにして、確実に読み直させる。
    中身が同じならURLも同じなので、無駄な再取得は起きない。
    """
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:8]


# 原典（会議録検索システム・町公式HP）へのリンクは新しいタブで開く（2026-10-19）。
# 原文を確かめた後、読んでいたページに戻りやすくするため。
_SOURCE_LINK_RE = re.compile(
    r'<a ((?:class="[^"]*" )?)href="((?:https://onga\.gijiroku\.com|https://www\.town\.onga\.lg\.jp|https://laws\.e-gov\.go\.jp)[^"]*)"'
)


def open_sources_in_new_tab(html_text: str) -> str:
    return _SOURCE_LINK_RE.sub(r'<a \1href="\2" target="_blank" rel="noopener"', html_text)


# ふりがなの表示・非表示を切り替える。<head> で読み、表示が切り替わる前の
# ちらつきを防ぐ（本文を描く前に <html> に印を付ける）。
FURIGANA_JS = Path(__file__).resolve().parents[2] / "site" / "assets" / "furigana.js"
MENU_JS = FURIGANA_JS.with_name("menu.js")
DATES_JS = FURIGANA_JS.with_name("dates.js")


def page(site: Site, *, title: str, body: str, depth: int, description: str = "",
         town_sources: bool = False) -> str:
    root = "../" * depth or "./"
    v = css_version(str(CSS_SOURCE))
    fv = css_version(str(FURIGANA_JS))
    mv = css_version(str(MENU_JS))
    # 「まちの計画」だけは、原典が会議録ではなく町の資料なので、断りの文言を合わせる
    notice_body, footer_body, town_link = TOP_NOTICE_BODY, FOOTER_BODY, ""
    if town_sources:
        notice_body = notice_body.replace("（会議録）", "（町の公開資料・会議録）")
        footer_body = footer_body.replace(
            "（遠賀町議会 会議録検索システム）", "（遠賀町の公開資料、遠賀町議会 会議録検索システム）")
        town_link = f'　<a href="{TOWN_PLAN_URL}">遠賀町公式ホームページ</a><span class="ext">（外部サイト）</span>'
    plan_nav = f'<a href="{root}plan/">まちの計画</a>\n    ' if site.plan else ""
    # ヘッダーのメニューとフッターで同じものを使う。片方だけ直し忘れることがないように。
    nav_links = f"""<a href="{root}">トップ</a>
    <a href="{root}meetings/">会議一覧</a>
    <a href="{root}members/">議員の発言</a>
    {plan_nav}<a href="{root}search/">ことばで検索</a>
    <a href="{root}about/">このサイトについて</a>
    <a href="{root}updates/">更新履歴</a>
    <a href="{root}terms/">利用規約</a>
    <a href="{root}privacy/">プライバシーポリシー</a>
    <a href="{SOURCE_URL}">ソースコード（GitHub）</a>"""
    out = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}｜{SITE_NAME}</title>
<meta name="description" content="{esc(description)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:type" content="article">
<meta property="og:image" content="{SITE_URL}/assets/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{SITE_NAME}。遠賀町・遠賀町議会、政党チームみらいとは関係のない、個人運営の非公式サイトです。">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="{root}assets/apple-touch-icon.png">
<link rel="stylesheet" href="{root}assets/style.css?v={v}">
<script src="{root}assets/furigana.js?v={fv}"></script>
</head>
<body>
<header class="site-head"><div class="inner">
  <a class="logo" href="{root}">{LOGO_SVG}<span><span class="n">{SITE_NAME}</span></span></a>
  <span class="badge-unofficial">非公式</span>
  <button id="furigana-toggle" class="furigana-toggle" type="button" aria-pressed="false" hidden>ふりがな</button>
  <details class="menu" id="site-menu">
    <summary><span class="bars" aria-hidden="true"></span><span class="label">メニュー</span></summary>
    <nav aria-label="メニュー">
    {nav_links}
    </nav>
  </details>
</div></header>
<div class="top-notice" role="note"><div class="inner">
  <b>{TOP_NOTICE_HEAD}</b>{notice_body}<a href="{root}about/">このサイトについて</a>
</div></div>
<main>
{body}
</main>
<footer class="site-foot"><div class="inner">
  <p class="notice"><b>{FOOTER_HEAD}</b>{footer_body}</p>
  <p class="notice party"><b>{FOOTER_PARTY_HEAD}</b>{FOOTER_PARTY_BODY}</p>
  <p class="foot-contact"><b>誤りのご指摘・修正のご依頼</b>{contact_links()}</p>
  <nav class="foot-nav" aria-label="サイト内の案内">
    {nav_links}
  </nav>
  <p class="foot-source">出典：<a href="{VOICES_TOP}">遠賀町議会 会議録検索システム</a><span class="ext">（外部サイト）</span>{town_link}</p>
  <p class="oss">{FOOTER_OSS}</p>
</div></footer>
<script src="{root}assets/menu.js?v={mv}"></script>
</body>
</html>
"""
    if site.furigana:
        out = site.furigana.annotate(out)
    return open_sources_in_new_tab(FG.strip_marks(out))


def crumb(depth: int, *parts: tuple[str, str]) -> str:
    root = "../" * depth or "./"
    items = [f'<a href="{root}">トップ</a>']
    for label, href in parts:
        # ふりがなを付けない文字は、呼び出し側が FG.mark_source() で包んで渡す
        text = esc(FG.strip_marks(label)) if label.startswith(FG.SRC_OPEN) else esc_text(label)
        items.append(f'<a href="{root}{href}">{text}</a>' if href else text)
    return f'<p class="crumb">{" ＞ ".join(items)}</p>'


# ---------------------------------------------------------------- ページ

AI_NOTE = (
    "この要約は<b>AIが会議録から作ったもの</b>です。"
    "要点ごとに原文へのリンクを付けています。正確な内容は原文でご確認ください。"
)


def ai_sources(site: Site, huids: list, unid_of) -> str:
    """要点の根拠になった発言へのリンクを並べる。

    AI要約には必ず原文へのリンクを併記する（CLAUDE.md）。

    リンクの文字は「原文」ではなく**発言者の名前**にする。
    同じ要点に複数の根拠が付くのが普通で、「原文 原文 原文」と並ぶと
    どれを開けばよいか分からなくなるため。記号は会議録の話者記号に合わせる。
    """
    out = []
    for h in huids:
        unid = unid_of(h)
        tr = site.transcripts.get(unid)
        u = next((x for x in tr.utterances if x.huid == int(h)), None) if tr else None
        mark = {"質問者": "◆", "答弁者": "◎", "議長": "○"}.get(u.kind, "") if u else ""
        label = (u.name or u.title) if u else f"発言{h}"
        url = site.voices_url(unid, int(h))
        out.append(f'<a href="{url}"><span class="mark">{mark}</span>{esc(label)}</a>'
                   if url else f'<span>{esc(label)}</span>')
    return f'<p class="src"><span class="cap">原文</span>{"".join(out)}</p>' if out else ""


def summarized_topics(site: Site, thread: dict) -> set:
    """AI要約が載っている質問事項の番号。

    要約がない質問事項にリンクを張ると、押しても何も起きないページになる。
    検証を通らなかった要約は載せていないので、あるものだけを結ぶ。
    """
    s = site.summaries.get(thread["id"])
    if not s:
        return set()
    return {t.get("no") for t in s["summary"].get("topics", []) if t.get("points")}


def render_ai_thread(site: Site, thread: dict) -> str:
    s = site.summaries.get(thread["id"])
    if not s:
        return ""
    unid = thread["unid"]
    # 見出しは通告書の文言を使う。番号が合えば、AIの言い換えを見出しにする理由がない。
    # 通告書は公式の文言で、AIの見出しは「中高年の引きこもり」（通告書は「ひきこもり」）
    # のように少しずつ言い換わる（実測: 5件）。
    official = {x["no"]: x["title"] for x in thread.get("topics") or []}
    blocks = []
    for topic in s["summary"].get("topics", []):
        points = "".join(
            '<div class="qa">'
            f'<p class="q">{esc_text(pt.get("question", ""))}</p>'
            f'<p class="a">{esc_text(pt.get("answer", ""))}</p>'
            + ai_sources(site, pt.get("huids", []), lambda _h: unid)
            + "</div>"
            for pt in topic.get("points", [])
        )
        heading = official.get(topic.get("no"), topic.get("title", ""))
        blocks.append(
            f'<h3 id="t{topic.get("no", "")}">{topic.get("no", "")}. '
            f'{esc_text(heading)}</h3>{points}')
    if not blocks:
        return ""
    return (f'<h2>AI要約</h2><div class="ai"><p class="tag">{AI_NOTE}</p>'
            + "".join(blocks) + "</div>")


def render_ai_bill(site: Site, bill: dict) -> str:
    s = site.summaries.get(bill["id"])
    if not s:
        return ""
    # 発言IDから、その発言がどの日の会議録にあるかを引く
    where = {u["huid"]: u["unid"] for u in bill["utterances"]}
    blocks = []
    for pt in s["summary"].get("points", []):
        blocks.append(
            '<div class="qa">'
            f'<p class="k">{esc_text(pt.get("kind", ""))}</p>'
            f'<p>{esc_text(pt.get("text", ""))}</p>'
            + ai_sources(site, pt.get("huids", []), lambda h: where.get(int(h), ""))
            + "</div>"
        )
    if not blocks:
        return ""
    return (f'<h2>AI要約</h2><div class="ai"><p class="tag">{AI_NOTE}</p>'
            + "".join(blocks) + "</div>")


def thread_heading(thread: dict, *, with_name: bool = True) -> str:
    """一般質問の見出し。

    **質問事項が2件以上あるときは、1件目を見出しにしない。**
    1人が無関係な4テーマを質問することが普通にあり、1件目を見出しにすると
    そのページ全体がその話題であるかのように読める。
    """
    topics = thread.get("topics") or []
    if len(topics) == 1:
        return topics[0]["title"]
    return f'{thread["questioner"]}議員の一般質問' if with_name else "一般質問"


def thread_heading_html(thread: dict, *, with_name: bool = True) -> str:
    """見出しをHTMLにする。氏名にはふりがなを付けない。"""
    topics = thread.get("topics") or []
    if len(topics) == 1:
        return esc_text(topics[0]["title"])
    return (esc(thread["questioner"]) + esc_text("議員の一般質問")) if with_name else esc_text("一般質問")


def topic_lines(thread: dict) -> str:
    """質問事項を通告書の番号つきで並べる。一覧のカードの中で使う。

    見出しだけでは何を尋ねたのかが分からないので、一覧の時点で中身を見せる。
    1件だけのときは見出しがその文言そのものなので、繰り返さない。
    """
    topics = thread.get("topics") or []
    if len(topics) < 2:
        return ""
    return '<span class="topics">' + "".join(
        f'<span><i>{t["no"]}</i>{esc_text(t["title"])}</span>' for t in topics
    ) + "</span>"


def render_thread(site: Site, thread: dict) -> str:
    tr = site.transcripts[thread["unid"]]
    by_seq = {u.seq: u for u in tr.utterances}
    depth = 2

    topics = ""
    if thread["topics"]:
        # 要約のある質問事項は、その箇所へ飛べるようにする。
        # 4テーマの往復が1ページに並ぶので、読みたいところまで遠い。
        linked = summarized_topics(site, thread)
        items = "".join(
            (f'<p><a href="#t{t["no"]}">{t["no"]}. {esc_text(t["title"])}</a></p>'
             if t["no"] in linked else f'<p>{t["no"]}. {esc_text(t["title"])}</p>')
            for t in thread["topics"]
        )
        note = ('<span class="tag">一般質問通告書より　／　項目を押すと要約の該当箇所に移動します</span>'
                if linked else '<span class="tag">一般質問通告書より</span>')
        topics = f'<h2>通告された質問事項</h2><div class="origin">{note}{items}</div>'

    turns = []
    for t in thread["turns"]:
        u = by_seq.get(t["seq"])
        if u is None or not u.text.strip():
            continue
        side = {"質問者": "q", "答弁者": "a"}.get(t["kind"], "c")
        who = f'{esc(t["title"])}（{esc(t["name"])}）' if t["name"] else ""
        mark = {"質問者": "◆", "答弁者": "◎", "議長": "○"}.get(t["kind"], "")
        link = site.voices_url(thread["unid"], u.huid)
        anchor = f' <a href="{link}" title="原文（会議録）で読む">原文</a>' if link else ""
        turns.append(
            f'<div class="turn {side}">'
            f'<div class="who"><span class="mark">{mark}</span>{who}{anchor}</div>'
            f'<div class="bubble">{paragraphs(u.text)}</div></div>'
        )

    meeting = site.meetings[thread["meeting_id"]]
    title = thread_heading(thread)
    body = (
        crumb(depth, (meeting["name"], f'meetings/{thread["meeting_id"]}/'), ("一般質問", ""))
        + f"<h1>{thread_heading_html(thread)}</h1>"
        + f'<p class="meta">{esc(thread["on"])} ／ {esc(thread["questioner_title"])}'
        f'（<a href="../../members/{esc(member_slug(site, thread["questioner"]))}/">'
        f'{esc(thread["questioner"])}</a>） ／ 通告順{thread["order"]}</p>'
        + topics
        + render_ai_thread(site, thread)
        + "<h2>やりとり</h2>"
        + f'<div class="turns">{"".join(turns)}</div>'
        + (f'<a class="source" href="{site.voices_url(thread["unid"])}">この日の会議録をすべて読む</a>'
           if site.voices_url(thread["unid"]) else "")
    )
    desc = f'{thread["on"]} {thread["questioner"]}議員の一般質問。{title}'
    return page(site, title=title, body=body, depth=depth, description=desc)


# 二つの公式資料で表記が違うときの断り。どちらかを正とは書かない。
ASIS_NOTE = (
    "遠賀町議会の会議録と、遠賀町ホームページの「審議案件・結果」とで表記が異なります。"
    "どちらが正しいかをこのサイトでは判断せず、<b>両方を原典のまま</b>載せています。"
)

MINUTES_LABEL = "会議録"
KEKKA_LABEL = "審議案件・結果"


def dual(minutes: str, pdf: str) -> tuple[str, bool]:
    """会議録の値とPDFの値を並べる。同じなら1つだけ返す。

    **どちらかに揃えない。** 「可決」と「認定」を同じ意味とみなして書き換えるのは
    こちらの判断が入る行為で、中立性の方針に反する（CLAUDE.md）。
    出どころを添えて両方そのまま出し、読む人が原典にあたれるようにする。
    """
    if not pdf or pdf == minutes:
        return esc(minutes), False
    pair = "".join(
        f'<span class="pair"><b>{esc(v)}</b><small>{esc_text(label)}</small></span>'
        for v, label in ((minutes, MINUTES_LABEL), (pdf, KEKKA_LABEL))
        if v
    )
    return pair, True


def render_bill(site: Site, bill: dict) -> str:
    depth = 2
    meeting = site.meetings.get(bill["meeting_id"], {"name": bill["meeting"]})
    k = site.kekka.get(bill["id"], {})

    rows = [("提出された日", esc(bill["submitted_on"]))]
    differs = False
    if bill["decided_on"] or k.get("decided_on"):
        html, d = dual(bill["decided_on"] or "", k.get("decided_on") or "")
        rows.append(("議決年月日", html))
        differs = differs or d
    result_html, d = dual(bill["result"] or "", k.get("result") or "")
    differs = differs or d
    rows.append(("議決結果", result_html or "（会議録から判定できませんでした）"))
    kv = "".join(f"<dt>{esc_text(key)}</dt><dd>{val}</dd>" for key, val in rows)
    if differs:
        kv += f'<dt></dt><dd><span class="asis">{ASIS_NOTE}</span></dd>'

    vote = ""
    if bill["vote"]:
        v = bill["vote"]
        if v["method"] == "起立" and v["yes"] is not None:
            vote = (
                '<h2>採決</h2><div class="tally">'
                f'<div class="row"><span>賛成</span><span>{v["yes"]}</span></div>'
                f'<div class="row"><span>反対</span><span>{v["no"]}</span></div>'
                f'<div class="row"><span>出席議員</span><span>{v["present"]}</span></div>'
                '<p class="cap">起立採決。会議録に記載があるのは人数までで、'
                'どの議員が賛成・反対したかは公表されていません。このサイトでは推測しません。</p>'
                "</div>"
            )
        else:
            vote = (
                '<h2>採決</h2><div class="referral">'
                f'{esc(v["method"])}による採決です。'
                "会議録に個人別の賛否の記載はありません。</div>"
            )

    if bill["referral_status"] == "committee":
        names = "・".join(bill["committees"])
        ref = (f'<div class="referral">この議案は{"所管ごとに" if len(bill["committees"]) > 1 else ""}'
               f"<b>{esc(names)}</b>に付託されました。委員会の会議録はHPに公開されていません。</div>")
    elif bill["referral_status"] == "omitted":
        ref = '<div class="referral">この議案は<b>委員会付託を省略</b>し、本会議で採決されました。</div>'
    else:
        ref = ""

    # 質疑に入る前の発言（町長の提案理由の説明、委員長報告、監査委員の報告など）は
    # 質疑・討論ではない。同じ日のうちで「質疑」「討論」の進行より前にあるものを分ける
    # （2026-10-19、町からの指摘）。
    opened = {}
    for s in bill["stages"]:
        if s["kind"] in ("質疑", "討論"):
            opened[s["unid"]] = min(opened.get(s["unid"], s["seq"]), s["seq"])

    talk = []
    explain = []
    explainers = set()
    for u_ref in bill["utterances"]:
        tr = site.transcripts.get(u_ref["unid"])
        if tr is None:
            continue
        u = next((x for x in tr.utterances if x.seq == u_ref["seq"]), None)
        if u is None or u.kind not in ("質問者", "答弁者") or not u.text.strip():
            continue
        side = "q" if u.kind == "質問者" else "a"
        mark = "◆" if u.kind == "質問者" else "◎"
        link = site.voices_url(u_ref["unid"], u.huid)
        anchor = f' <a href="{link}" title="原文（会議録）で読む">原文</a>' if link else ""
        turn = (
            f'<div class="turn {side}"><div class="who"><span class="mark">{mark}</span>'
            f'{esc(u.title)}（{esc(u.name)}）{anchor}</div>'
            f'<div class="bubble">{paragraphs(u.text)}</div></div>'
        )
        if u_ref["seq"] < opened.get(u_ref["unid"], float("inf")):
            explain.append(turn)
            explainers.add(u.title)
        else:
            talk.append(turn)

    proposal = ""
    if explain:
        # 町長だけなら会議録の言い方どおり「提案理由の説明」。
        # 委員長報告や監査委員の報告が入るときは「・報告」を添える。
        head = "提案理由の説明" if explainers <= {"町長"} else "提案理由の説明・報告"
        proposal = f'<h2>{head}</h2><div class="turns">{"".join(explain)}</div>'

    if talk:
        discussion = f'<h2>質疑・討論</h2><div class="turns">{"".join(talk)}</div>'
    else:
        discussion = '<h2>質疑・討論</h2><div class="referral">質疑・討論はありませんでした。</div>'

    body = (
        crumb(depth, (meeting["name"], f'meetings/{bill["meeting_id"]}/'), ("議案", ""))
        + f'<h1>{esc_text(bill["number"])}</h1>'
        + f'<p class="meta">{esc_text(bill["title"])}</p>'
        + f"<dl class=\"kv\">{kv}</dl>"
        + vote
        + render_ai_bill(site, bill)
        + proposal
        + discussion
        + (f"<h2>委員会付託</h2>{ref}" if ref else "")
    )
    return page(site, title=f'{bill["number"]} {bill["title"][:30]}', body=body, depth=depth,
                description=f'{bill["meeting"]} {bill["number"]} {bill["title"]}')


def render_meeting(site: Site, mid: str, meeting: dict) -> str:
    depth = 2
    threads = [t for t in site.threads if t["meeting_id"] == mid]
    bills = [b for b in site.bills if b["meeting_id"] == mid]

    days = "".join(
        f'<div class="card"><span class="t">{esc(d["on"])}（{d["issue"]}号）</span>'
        f'<span class="s">発言 {d["count"]}件'
        + (f' ／ <a href="{d["url"]}">会議録の原文</a>' if d["url"] else "")
        + "</span></div>"
        for d in meeting["days"]
    )

    q_cards = "".join(
        f'<a class="card" href="../../questions/{thread_slug(t)}/">'
        f'<span class="t">{thread_heading_html(t)}</span>'
        f'<span class="s"><span class="mark">◆</span>{esc(t["questioner"])} 議員 ／ {esc(t["on"])}'
        + (f' ／ 質問事項 {len(t["topics"])}件' if t["topics"] else "")
        + "</span>" + topic_lines(t) + "</a>"
        for t in threads
    )

    b_cards = "".join(
        f'<a class="card" href="../../bills/{bill_slug(b["id"])}/">'
        f'<span class="t">{esc_text(b["number"])}　{esc_text(b["title"])}</span>'
        f'<span class="s">{esc(b["decided_on"] or b["submitted_on"])}'
        + (f' ／ {esc(b["result"])}' if b["result"] else "")
        + (f' ／ {esc("・".join(b["committees"]))}に付託' if b["committees"] else "")
        + "</span></a>"
        for b in bills
    )

    results = collections.Counter(b["result"] for b in bills if b["result"])
    summary = "、".join(f"{k}{v}件" for k, v in results.most_common())
    body = (
        crumb(depth, ("会議一覧", "meetings/"))
        + f'<h1>{esc_text(meeting["name"])}</h1>'
        + f'<p class="meta">{esc(meeting["first"])} 〜 {esc(meeting["last"])} ／ 全{len(meeting["days"])}日'
        f'<br>一般質問 {len(threads)}件 ／ 議案 {len(bills)}件'
        + (f"（{esc(summary)}）" if summary else "") + "</p>"
        + (f'<h2>一般質問</h2><div class="stack">{q_cards}</div>' if q_cards else "")
        + (f'<h2>議案</h2><div class="stack">{b_cards}</div>' if b_cards else "")
        + f'<h2>会議の日</h2><div class="stack">{days}</div>'
    )
    return page(site, title=meeting["name"], body=body, depth=depth,
                description=f'{meeting["name"]}の一般質問{len(threads)}件と議案{len(bills)}件。')


def render_meeting_index(site: Site) -> str:
    depth = 1
    by_year = collections.defaultdict(list)
    for mid, m in site.meetings.items():
        by_year[m["first"][:4]].append((mid, m))
    out = []
    for year in sorted(by_year, reverse=True):
        cards = "".join(
            f'<a class="card" href="../meetings/{mid}/"><span class="t">{esc_text(m["name"])}</span>'
            f'<span class="s">{esc(m["first"])} 〜 {esc(m["last"])} ／ 全{len(m["days"])}日</span></a>'
            for mid, m in sorted(by_year[year], key=lambda x: x[1]["first"], reverse=True)
        )
        out.append(f'<h2>{year}年</h2><div class="stack">{cards}</div>')
    body = crumb(depth) + "<h1>会議一覧</h1>" + "".join(out)
    return page(site, title="会議一覧", body=body, depth=depth,
                description="遠賀町議会の定例会・臨時会の一覧。")


# 「令和元年」の「元」は数字ではない。会議録がそう書いているので、そのまま受ける。
_ERA_HEAD_RE = re.compile(r"^(令和|平成|昭和)(元|\d+)年")


def coverage_label(site: Site) -> str:
    """載せている期間の言い方を、いちばん古い会議の名前から作る。

    「令和元年第5回定例会」→「令和元年」。和暦をこちらで組み立てず、
    会議録に書かれている表記をそのまま使う。
    """
    if not site.meetings:
        return ""
    oldest = min(site.meetings.values(), key=lambda m: m["first"])
    m = _ERA_HEAD_RE.match(oldest["name"])
    if not m:
        return oldest["first"][:4] + "年"
    era, year = m.groups()
    return f"{era}{year}年"


def render_index(site: Site) -> str:
    latest = max(site.meetings.items(), key=lambda kv: kv[1]["first"], default=None)
    recent = sorted(site.threads, key=lambda t: t["on"], reverse=True)[:6]
    q_cards = "".join(
        f'<a class="card" href="questions/{thread_slug(t)}/">'
        f'<span class="t">{thread_heading_html(t)}</span>'
        f'<span class="s"><span class="mark">◆</span>{esc(t["questioner"])} 議員 ／ {esc(t["on"])}</span>'
        + topic_lines(t) + "</a>"
        for t in recent
    )
    latest_card = ""
    if latest:
        mid, m = latest
        threads = sum(1 for t in site.threads if t["meeting_id"] == mid)
        bills = sum(1 for b in site.bills if b["meeting_id"] == mid)
        latest_card = (
            f'<h2>いちばん新しい会議</h2><a class="card" href="meetings/{mid}/">'
            f'<span class="t">{esc_text(m["name"])}</span>'
            f'<span class="s">{esc(m["first"])} 〜 {esc(m["last"])}・全{len(m["days"])}日<br>'
            f"一般質問 {threads}件 ／ 議案 {bills}件</span></a>"
        )
    # 「まちの計画」は原典との照合を通ったときだけ出る。出ないときは会議録のことだけを書く。
    if site.plan:
        head = "<h1>遠賀町議会で話されていること、<br>町が計画していること</h1>"
        lead = ('からの会議録を読みやすく並べ直し、<a href="plan/">まちの計画</a>を分野ごとにまとめています。'
                f"会議録は、いま{len(site.meetings)}会議を載せています。")
        about = ("遠賀町議会の会議録を、議事の流れと誰が何を言ったかが分かる形で並べ直し、"
                 "町の計画を分野ごとにまとめた、個人運営の非公式サイトです。")
    else:
        head = "<h1>遠賀町議会で、<br>いま話されていること</h1>"
        lead = f"からの会議録を、読みやすく並べ直しています。いま載せているのは{len(site.meetings)}会議です。"
        about = "遠賀町議会の会議録を、議事の流れと誰が何を言ったかが分かる形で並べ直した個人運営の非公式サイトです。"
    body = (
        head
        + f'<p class="lead">{esc_text(coverage_label(site))}{lead}'
        "それより前の会議録は、遠賀町議会の会議録検索システムでご覧になれます。</p>"
        + upcoming(site) + latest_updates(site) +
        '<h2>さがす</h2><div class="chips">'
        '<a class="chip" href="meetings/">定例会・臨時会</a>'
        '<a class="chip" href="members/">議員の発言</a>'
        + ('<a class="chip" href="plan/">まちの計画</a>' if site.plan else "")
        + '<a class="chip" href="search/">ことばで検索</a>'
        '<a class="chip" href="about/">このサイトについて</a>'
        "</div>"
        + latest_card
        + (f'<h2>最近の一般質問</h2><div class="stack">{q_cards}</div>' if q_cards else "")
    )
    return page(site, title="トップ", body=body, depth=0,
                description=about)


def today_jst() -> date:
    return datetime.now(timezone(timedelta(hours=9))).date()


def day_label(on: str, time: str = "") -> str:
    d = date.fromisoformat(on)
    return f"{d.month}月{d.day}日（{'月火水木金土日'[d.weekday()]}）" + time


def dates_script(root: str) -> str:
    return f'<script src="{root}assets/dates.js?v={css_version(str(DATES_JS))}"></script>'


def open_comments(site: Site, today: date | None = None) -> list[dict]:
    now = (today or today_jst()).isoformat()
    return [c for c in (site.notices or {}).get("comments", []) if c["until"] >= now]


def upcoming(site: Site, today: date | None = None) -> str:
    """トップの「これからの予定」。次の議会日程と、町の意見募集。

    町のページにある名前と日付だけを載せ、傍聴や意見の提出を勧める言葉は入れない。
    公開したあとに過ぎた日は dates.js が隠す。
    """
    if not site.notices:
        return ""
    now = (today or today_jst()).isoformat()
    regular = "定例会は毎年3月、6月、9月、12月に開かれます。"
    rows = ended = ""
    for s in site.notices["sessions"]:
        days = [d for d in s["days"] if d["on"] >= now]
        if s["days"] and not days:
            continue
        name = f'<a href="{s["url"]}">{esc_text(s["name"])}</a>'
        if not days:
            rows += f"<p>{name}<br>日にちは、町のページでご確認ください。</p>"
            continue
        last = days[-1]["on"]
        rows += (f'<div data-until="{last}"><p>{name}（本会議）</p><ul class="days">'
                 + "".join(f'<li data-until="{d["on"]}"><time datetime="{d["on"]}">'
                           f'{day_label(d["on"], " " + d["time"] + "から" if "time" in d else "")}</time></li>' for d in days)
                 + '</ul><p class="aside">日程は変わることがあります。</p></div>')
        after = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
        ended = (f'<p data-from="{after}" hidden>{esc_text(s["name"])}の日程は終わりました。'
                 f"次の日程は、町の議会日程のページでご確認ください。{regular}</p>")
    if not rows:
        rows = (f'<p>次の日程は、まだ町のホームページに出ていません（{month_label(site.notices["checked_on"])}時点）。<br>{regular}</p>')
    council = (f"<dt>次の議会日程</dt><dd>{rows}{ended}"
               f'<p class="links"><a href="{N.SESSIONS}">議会日程</a><a href="{N.GUIDE}">傍聴案内</a>'
               f'<a href="{N.LIVE}">議会Live中継</a><span class="ext">（町の公式HP）</span></p></dd>')
    comments = open_comments(site, today)
    notice = ""
    if comments and site.plan:
        last = max(c["until"] for c in comments)
        notice = (f'<div data-until="{last}"><dt>町の意見募集</dt><dd><p><a href="plan/#iken">計画の案など{len(comments)}件</a>'
                  f'（{day_label(min(c["until"] for c in comments))}{"" if len({c["until"] for c in comments}) == 1 else "から順に"}締め切り）</p></dd></div>')
    return ('<section class="news" aria-labelledby="upcoming"><p class="head"><b id="upcoming">これからの予定</b></p>'
            f"<dl><div>{council}</div>{notice}</dl></section>" + dates_script("./"))


def comment_list(site: Site, today: date | None = None) -> str:
    """まちの計画の入口に出す、町の意見募集。名前・期限・町のページへのリンクだけ。案の要約はしない。"""
    comments = open_comments(site, today)
    if not comments:
        return ""
    rows = "".join(
        f'<li data-until="{c["until"]}"><a href="{c["url"]}">{esc_text(c["name"])}</a>'
        f'<time datetime="{c["until"]}">{day_label(c["until"], " " + c["time"] if c["time"] else "")}まで</time></li>'
        for c in comments)
    return (f'<section class="news iken" id="iken" aria-labelledby="iken-h" data-until="{max(c["until"] for c in comments)}">'
            '<p class="head"><b id="iken-h">町が意見を募集しているもの</b></p>'
            f'<ul>{rows}</ul><p class="aside">町の公式HPへのリンクです。対象になる人や提出のしかたは、町のページでご確認ください。'
            "このページの要約は、いまの計画によるもので、募集中の案の内容は含みません。</p></section>" + dates_script("../"))


def latest_updates(site: Site) -> str:
    """トップの上のほうに、最新とその一つ前の更新をいつも出す。

    会議の内容より目立たないよう、日付と題名だけにする。説明は更新履歴のページで読める。
    """
    if not site.updates:
        return ""
    rows = "".join(
        f'<li><time datetime="{e["on"]}">{month_label(e["on"])}</time>'
        f'<a href="{e.get("href") or "updates/"}">{esc_text(e["title"])}</a></li>'
        for e in site.updates[:2]
    )
    return ('<section class="news" aria-labelledby="news"><p class="head"><b id="news">サイトの更新</b>'
            f'<a href="updates/">すべて見る</a></p><ul>{rows}</ul></section>')


def update_list(entries: list[dict], root: str) -> str:
    rows = ""
    for e in entries:
        title = esc_text(e["title"])
        if "href" in e:
            title = f'<a href="{(root + e["href"]) or "./"}">{title}</a>'
        rows += (f'<li><p class="s"><time datetime="{e["on"]}">{month_label(e["on"])}</time>'
                 f'<span class="kind">{esc_text(e["kind"])}</span></p>'
                 f'<p class="t">{title}</p><p>{esc_text(e["text"])}</p></li>')
    return f'<ol class="updates">{rows}</ol>'


def render_updates(site: Site) -> str:
    """更新履歴。いつ何を変えたかを、あとから確かめられるようにする。"""
    body = (crumb(1, ("更新履歴", "")) + "<h1>更新履歴</h1>"
            '<p class="lead">機能の追加、ページの更新、会議録の追加、内容の訂正などを、新しい順に載せています。</p>')
    for year in sorted({e["on"][:4] for e in site.updates}, reverse=True):
        body += f"<h2>{year}年</h2>" + update_list([e for e in site.updates if e["on"].startswith(year)], "../")
    body += ('<p class="meta mt-20">誤字の修正など、内容に関わらない小さな変更は省いています。'
             f'プログラムのすべての変更は<a href="{SOURCE_URL}">ソースコード（GitHub）</a>で見られます。</p>')
    return page(site, title="更新履歴", body=body, depth=1,
                description="みらい議会＠遠賀町の、機能の追加やページの更新、会議録の追加などの記録です。")


def ai_model(site: Site) -> str:
    """要約に使ったモデル名。要約JSONに記録してあるものを読む。

    こちらで書き足すと、実際に使ったモデルとずれる。
    """
    names = sorted({s.get("model", "") for s in site.summaries.values()} - {""})
    return "・".join(names) or "（まだありません）"


def ai_prompt_version(site: Site) -> str:
    vs = sorted({s.get("prompt_version", "") for s in site.summaries.values()} - {""})
    return "・".join(vs) or "（まだありません）"


# ---------------------------------------------------------------- 規約類

OPERATOR = "Onga-Mirai-Tech（個人運営）"
CONTACT = "info@onga-mirai-tech.com"
# 公開する連絡先。第三者からの修正依頼を受けられるように（2026-10-19、町からの依頼）。
# 空のものは表示しない。
CONTACT_X = "https://x.com/OngaMiraiTech"
CONTACT_INSTAGRAM = "https://www.instagram.com/onga_no_mirai"
# 施行日。変えたら「改訂」として日付を足す。
POLICY_ENACTED = "2026年9月24日"
# プライバシーポリシーの改訂日。
#   2026-11-19 ふりがなの設定をブラウザに保存するようにした
#   2026-12-26 AI要約のもとに、町の都市計画の資料と法令を加えた（まちの計画）
PRIVACY_REVISED = "2026年12月26日"
# 利用規約の改訂日。AI要約のもとに町の公開資料を加えた（まちの計画）。
TERMS_REVISED = "2026年12月26日"


def contact_channels() -> list[tuple[str, str, str]]:
    """（種類, 表示, URL）。メールを先頭にする。"""
    out = [("メール", CONTACT, f"mailto:{CONTACT}")]
    if CONTACT_X:
        out.append(("X", "@" + CONTACT_X.rstrip("/").rsplit("/", 1)[-1], CONTACT_X))
    if CONTACT_INSTAGRAM:
        out.append(("Instagram", "@" + CONTACT_INSTAGRAM.rstrip("/").rsplit("/", 1)[-1],
                    CONTACT_INSTAGRAM))
    return out


def contact_links() -> str:
    """フッター用の1行。"""
    return "".join(f'<span>{kind}：<a href="{url}">{esc(label)}</a></span>'
                   for kind, label, url in contact_channels())


def contact_block() -> str:
    lines = "<br>".join(f'{kind}：<a href="{url}">{esc(label)}</a>'
                        for kind, label, url in contact_channels())
    return f'<div class="referral"><b>{esc_text(OPERATOR)}</b><br>{lines}</div>'


def legal_page(site: Site, *, title: str, lead: str, sections: list[tuple[str, str]],
               description: str, revised: str = "") -> str:
    """規約類のページ。見出しと本文の組を並べるだけの、長文を読むための組み方。"""
    depth = 1
    body = (
        crumb(depth, (title, ""))
        + f"<h1>{esc_text(title)}</h1>"
        + f'<p class="lead">{lead}</p>'
        + "".join(f'<h2>{esc_text(h)}</h2><div class="prose">{html}</div>' for h, html in sections)
        + "<h2>お問い合わせ先</h2>" + contact_block()
        + f'<p class="meta enacted">{POLICY_ENACTED} 制定'
        + (f"<br>{revised} 改訂" if revised else "") + "</p>"
    )
    return page(site, title=title, body=body, depth=depth, description=description)


def render_privacy(site: Site) -> str:
    """プライバシーポリシー。

    **実際に集めているものだけを書く。** 2026-09-24 に確認した事実:
    Cookie・ブラウザへの保存・外部からの読み込みは全ページでゼロ。
    JavaScript は検索ページ（search.js）だけ。検索語はURLの「#」以降に持たせて
    サーバーに送らない。
    2026-11-19: 全ページに「ふりがな」ボタン（furigana.js）を足した。表示する設定にしたときだけ、
    その設定をブラウザ（localStorage）に保存する。サーバーには送らない。
    集まるのはサーバー会社が自動で取るアクセスログ（AWStatsで集計）と、
    問い合わせのメールだけ。サイトに機能を足したら、ここも見直すこと。
    2026-10-19: 連絡先にSNS（X・Instagram）を足したので、そのメッセージも含めた。
    """
    sections = [
        ("1. 本サイトが集める情報",
         "<p>本サイトそのものは、利用者の情報を集めていません。本サイトはあらかじめ作成したページを配信するだけの仕組みで、"
         "<b>Cookie（クッキー）、アクセス解析ツール、広告を使っていません。</b>"
         "外部のサービスからフォントや画像を読み込むこともありません。</p>"
         "<p>JavaScriptは、「ことばで検索」のページの検索と、各ページの「ふりがな」ボタンにだけ使っています。"
         "検索はお使いの端末の中で行い、"
         "<b>検索したことばは、本サイトのサーバーを含め、どこにも送られません。</b>"
         "検索ページを開いたときに検索用の索引ファイルを取得したことはアクセスログに記録されますが、"
         "検索したことばは記録されません。</p>"
         "<p>「ふりがな」ボタンでふりがなを表示する設定にすると、<b>その設定だけ</b>をお使いのブラウザの中"
         "（ローカルストレージ）に保存します。ほかのページを開いたときも同じ表示にするためです。"
         "この設定は、本サイトのサーバーを含め、どこにも送られません。"
         "ふりがなを表示しない設定に戻すと、保存した設定は消えます。</p>"
         "<p>ただし、次の情報は取り扱います。</p>"
         "<ol>"
         "<li><b>アクセスログ</b>　本サイトを置いているレンタルサーバー（エックスサーバー株式会社）が、閲覧のたびに自動で記録します。"
         "IPアドレス、閲覧した日時とページ、ブラウザの種類、参照元のページなどです。"
         "サーバーの機能による閲覧数の集計にも使われます。</li>"
         "<li><b>お問い合わせの内容</b>　メールまたはSNS（X・Instagram）のメッセージでお問い合わせいただいた場合の、"
         "メールアドレスまたはアカウント名、お名前（書かれていれば）、お問い合わせの内容。"
         "SNSのメッセージは、各サービスの利用規約・プライバシーポリシーのもとでやり取りされます。</li>"
         "</ol>"),
        ("2. 使いみち",
         "<ul>"
         "<li>アクセスログは、サーバーの障害への対応、不正なアクセスの調査、閲覧数の把握に使います。"
         "閲覧数はページごとの件数などの形で集計し、個人を特定する目的では使いません。</li>"
         "<li>お問い合わせの内容は、回答と、ご指摘いただいた誤りの訂正に使います。</li>"
         "</ul>"
         "<p>これ以外の目的には使いません。</p>"),
        ("3. 第三者への提供",
         "<p>法令に基づく場合を除き、第三者に提供しません。</p>"
         "<p>なお、アクセスログはサーバー会社の設備に記録されます。"
         "サーバー会社による取り扱いは、同社のプライバシーポリシーに従います。</p>"),
        ("4. AI（人工知能）の利用について",
         "<p>本サイトのAI要約は、<b>遠賀町議会が公開している会議録と、遠賀町が公開している都市計画などの資料、法令だけをもとに</b>作成しています。"
         "利用者の情報（アクセスログやお問い合わせの内容）をAIに送ることはありません。"
         "本サイトにはAIと対話する機能もありません。</p>"),
        ("5. 会議録に含まれる氏名について",
         "<p>本サイトは、遠賀町議会の会議録に記載された発言を掲載しています。"
         "議員、町長をはじめとする町の職員の氏名は、会議録の記載のとおりに掲載します。</p>"
         "<p>それ以外の方で、会議録に記載されたご自身の氏名などの掲載について訂正や削除を希望される場合は、"
         "下記のお問い合わせ先までご連絡ください。内容を確認のうえ、個別に対応します。</p>"),
        ("6. 管理と保管",
         "<p>お問い合わせのメールとメッセージは、運営者だけが閲覧できる環境で管理し、"
         "対応に必要な期間を過ぎたものから削除します。</p>"),
        ("7. 改訂",
         "<p>内容を変更する場合は、このページに改訂日とともに掲載します。</p>"),
    ]
    return legal_page(
        site, title="プライバシーポリシー",
        lead=f"みらい議会＠遠賀町（以下「本サイト」）を運営する{esc_text(OPERATOR)}（以下「運営者」）は、"
             "本サイトの利用者の情報を次のとおり取り扱います。",
        sections=sections,
        description="本サイトが集める情報（アクセスログとお問い合わせのみ）と、その扱い。",
        revised=PRIVACY_REVISED,
    )


def render_terms(site: Site) -> str:
    """利用規約。

    再利用は「引用の範囲」にとどめる（2026-09-24決定）。AI要約は会議録の翻案で、
    元の権利は町・議会にある。議会事務局に掲載の可否を尋ねている最中なので、
    先回りして他人に広く使ってよいと許さない。回答が来たら広げられる。

    プログラムはMITライセンス（第3条4項）。会議録や要約には及ばないことを明記する。
    """
    sections = [
        ("第1条（本サイトについて）",
         "<ol>"
         "<li>本サイトは、遠賀町議会の会議録と遠賀町の公開資料をもとに、議事の流れや町の計画を見やすく整理した、個人が運営する非公式のサイトです。</li>"
         "<li>遠賀町・遠賀町議会が公式に提供しているものではありません。</li>"
         f"<li>{esc_text(FOOTER_PARTY_HEAD)}。{esc_text(FOOTER_PARTY_BODY)}</li>"
         "</ol>"),
        ("第2条（AI要約について）",
         "<ol>"
         "<li>本サイトには、AIが会議録や町の公開資料から作成した要約が含まれます。AIが作成した部分はその旨を表示し、"
         "根拠となった発言や資料へのリンクを付けています。</li>"
         "<li>AI要約には誤りが含まれる可能性があります。正確な内容は、必ず原典（遠賀町議会 会議録検索システム、遠賀町の公開資料）でご確認ください。"
         "<b>本サイトの記載と原典が異なる場合は、原典が優先します。</b></li>"
         "</ol>"),
        ("第3条（著作権）",
         "<ol>"
         "<li>本サイトに掲載している会議録の発言、一般質問通告書および審議案件・結果の内容、ならびに要約のもとになった町の資料の著作権は、"
         "遠賀町、遠賀町議会その他のそれぞれの権利者に帰属します。</li>"
         "<li>AI要約、本サイトの説明文およびページの構成は、運営者が作成したものです。"
         "出典（本サイトの名称と該当ページ）を明示した引用の範囲でご利用いただけます。"
         "それを超えるご利用を希望される場合は、お問い合わせ先までご相談ください。</li>"
         "<li>前項は、AI要約のうち運営者が作成した部分についての定めです。AI要約のもとになった会議録や資料の権利は、第1項の権利者にあります。</li>"
         f'<li>本サイトのプログラム（ソースコード）は、<a href="{SOURCE_URL}">GitHub</a>で'
         "MITライセンスのもとに公開しています。会議録・AI要約など、プログラム以外のものにはこのライセンスは及びません。</li>"
         "</ol>"),
        ("第4条（リンク）",
         "<p>本サイトへのリンクは自由です。事前のご連絡は必要ありません。"
         "ただし、本サイトが遠賀町・遠賀町議会または特定の政党・団体と関係があるかのように誤解させる方法でのリンクはお控えください。</p>"),
        ("第5条（誤りの指摘）",
         "<p>本サイトの内容に誤りを見つけられた場合は、お問い合わせ先までご連絡ください。確認のうえ訂正します。</p>"),
        ("第6条（禁止事項）",
         "<p>本サイトの利用にあたり、次の行為を禁止します。</p>"
         "<ol>"
         "<li>本サイトのサーバーに過度な負荷をかける行為（短時間に大量のページを自動で取得することなど）</li>"
         "<li>本サイトの内容を改変したうえで、本サイトまたは原典の記載であるかのように示す行為</li>"
         "<li>法令に違反する行為</li>"
         "</ol>"),
        ("第7条（免責）",
         "<ol>"
         "<li>運営者は、本サイトの内容の正確性、完全性および有用性について保証しません。</li>"
         "<li>本サイトの利用によって生じた損害について、運営者は責任を負いません。"
         "ただし、運営者の故意または重大な過失による場合はこの限りではありません。</li>"
         "<li>本サイトからリンクしている外部のサイトの内容について、運営者は責任を負いません。</li>"
         "</ol>"),
        ("第8条（サービスの変更・停止）",
         "<p>運営者は、予告なく本サイトの内容を変更し、または運営を停止することがあります。</p>"),
        ("第9条（規約の変更）",
         "<p>運営者は、必要に応じて本規約を変更することがあります。変更後の規約は、このページに掲載した時点から効力を生じます。</p>"),
        ("第10条（準拠法・管轄）",
         "<p>本規約は日本法に基づいて解釈されます。本サイトに関して紛争が生じた場合は、"
         "福岡地方裁判所を第一審の専属的合意管轄裁判所とします。</p>"),
    ]
    return legal_page(
        site, title="利用規約",
        lead="この利用規約（以下「本規約」）は、みらい議会＠遠賀町（以下「本サイト」）の利用について定めるものです。"
             "本サイトを利用された方は、本規約に同意したものとみなします。",
        sections=sections,
        description="本サイトの位置づけ、AI要約の扱い、著作権、免責など。",
        revised=TERMS_REVISED,
    )


# ---------------------------------------------------------------- まちの計画

PLAN_NOTE = (
    "点線の枠の中は、<b>AIが遠賀町の公開資料と法令から作った要約</b>です。"
    "町の公式の説明ではありません。項目ごとに原典へのリンクを付けています。正確な内容は原典でご確認ください。"
)


def plan_sources(site: Site, refs: list) -> str:
    """要約の根拠にした資料へのリンク。PDFはそのページを開く。"""
    out = []
    for sid, at in refs:
        src = site.plan["sources"][sid]
        # 表示するのは紙面に印刷されたページ番号、開くのはPDFの枚数で数えたページ
        is_page = isinstance(at, int)
        url = src["url"] + (f"#page={plan_pdf_page(src, at)}" if is_page else "")
        label = src["label"] + (f" {at}ページ" if is_page else f" {at}" if at else "")
        out.append(f'<a href="{html.escape(url)}">{esc_text(label)}</a>')
    return f'<p class="src"><span class="cap">原典</span>{"".join(out)}</p>'


def plan_box(site: Site, items: list[dict], *, refs: list | None = None) -> str:
    """見出し・文・原典の組を、AIが書いた印（点線の枠）の中に並べる。"""
    return '<div class="ai"><p class="tag">AI要約</p>' + "".join(
        f'<div class="qa"><h3>{esc_text(x["head"])}'
        + (f'<small>{esc_text(x["area"])}</small>' if x.get("area") else "")
        + ('<span class="focus">重点</span>' if x.get("focus") else "")
        + f'</h3><p>{esc_text(x["text"])}</p>{plan_sources(site, x.get("src") or refs)}</div>'
        for x in items) + "</div>"


def month_label(on: str) -> str:
    y, m, *d = on.split("-")
    return f"{y}年{int(m)}月" + (f"{int(d[0])}日" if d else "")


def plan_topics(site: Site) -> list[tuple[dict, dict]]:
    """計画に関わる質問事項。**選ぶ基準は、通告書の文言に決めた語があるかどうかだけ**にする。

    中身を読んで選ぶと、載せる・載せないの判断が入る。語は町の公式HPの都市計画のページにある
    用語だけにし、質問の題名を見て足さない（テーマ別ページを取りやめた理由と同じ。2026-09-24）。
    語の一覧と、これで漏れる質問があることをページにも書く。
    """
    words = site.plan["council_words"]
    found = [(t, x) for t in site.threads for x in t["topics"]
             if any(w in x["title"] for w in words)]
    return sorted(found, key=lambda p: (p[0]["on"], -p[0]["order"], -p[1]["no"]), reverse=True)


def plan_bills(site: Site) -> list[dict]:
    words = site.plan["council_words"]
    return sorted((b for b in site.bills if any(w in b["title"] for w in words)),
                  key=lambda b: (b["decided_on"] or b["submitted_on"], b["id"]), reverse=True)


def bill_origin(site: Site, bill: dict) -> str:
    """議案の原文へのリンク。議決した日の発言を開く。"""
    if not bill["utterances"]:
        return ""
    last = bill["utterances"][-1]
    url = site.voices_url(last["unid"], last["huid"])
    return f'<p class="src"><span class="cap">原典</span><a href="{url}">会議録</a></p>' if url else ""


def plan_note(site: Site, extra: str = "") -> str:
    on = month_label(site.plan["generated_at"])
    return (f'<div class="ai note"><p class="tag">{PLAN_NOTE}'
            f'{"<br>" + extra if extra else ""}<br>要約の作成：{on}時点の資料による</p></div>')


PLAN_PERIOD = (
    "2022年度から2026年度までの計画です。書かれているのは計画を作った時点の内容で、"
    "その後に進んだものや変わったものもあります。"
)


def plan_period(plan: dict, today: date | None = None) -> str:
    """計画の期間の断り。期間が過ぎたら、古い計画であることを自動で書き足す。"""
    end = date.fromisoformat(plan["town_plan"]["until"])
    if (today or datetime.now(timezone(timedelta(hours=9))).date()) <= end:
        return PLAN_PERIOD
    return (f"<b>この計画の期間は{end.year}年{end.month}月で終わりました。"
            "次の計画の内容は、まだこのページに反映していません。</b><br>" + PLAN_PERIOD)


def plan_goals(plan: dict) -> list[tuple[str, list[dict]]]:
    """分野を、町の計画の基本目標ごとにまとめる。順番も計画のとおり。"""
    out: list[tuple[str, list[dict]]] = []
    for f in plan["fields"]:
        if not out or out[-1][0] != f["goal"]:
            out.append((f["goal"], []))
        out[-1][1].append(f)
    return out


def plan_search(name: str, texts: list[str]) -> str:
    """「議会での発言をさがす」リンク。

    質問を分野に振り分けることはしない（分類が編集行為になるため）。施策の名前を「・」で
    区切った言葉をそのまま検索にかけるだけで、言葉はこちらで選ばない。
    """
    words = name.split("・")
    hit = [w for w in words if any(unicodedata.normalize("NFKC", w).lower() in t for t in texts)]
    none = [w for w in words if w not in hit]
    out = '<div class="find"><p class="cap">議会での発言をさがす</p>'
    if hit:
        out += '<p class="chips">' + "".join(
            f'<a class="chip" href="../../search/#q={quote(w)}">「{esc_text(w)}」で検索</a>' for w in hit) + "</p>"
    if none:
        out += ('<p class="meta">' + "".join(f"「{esc_text(w)}」" for w in none)
                + 'を含む一般質問・議案は見つかりませんでした。<a href="../../search/">別のことばで検索</a></p>')
    return out + "</div>"


def render_plan_top(site: Site) -> str:
    """まちの計画の入口。分け方も名前も順番も、町の総合計画のとおりにする。"""
    p = site.plan
    goals = plan_goals(p)
    body = (
        crumb(1, ("まちの計画", ""))
        + "<h1>まちの計画</h1>"
        + '<p class="lead">町が何を課題とし、何に取り組むとしているかを、町の計画から分野ごとにまとめています。</p>'
        + plan_note(site, plan_period(site.plan))
        + comment_list(site)
        + '<div class="gap"></div>'
        + '<div class="ai"><p class="tag">AI要約</p>'
        f'<p>{esc_text(p["town_plan"]["text"])}</p>{plan_sources(site, p["town_plan"]["src"])}</div>'
        + '<p class="meta mt-14">分野の分け方・名前・順番は、町の総合計画のとおりです。このサイトで分類したものではありません。</p>'
    )
    for n, (goal, fields) in enumerate(goals, 1):
        label = f"基本目標{n}" if n < len(goals) else "横断的目標"
        body += f'<h2>{label}</h2><p class="lead">{esc_text(goal)}</p><div class="stack">'
        for f in fields:
            body += (
                f'<div class="card"><a class="t" href="{f["slug"]}/">{esc_text(f["name"])}</a>'
                f'<span class="s">{esc_text(f["aim"])}</span><p class="chips">'
                + "".join(f'<a class="chip" href="{f["slug"]}/#{x["slug"]}">{esc_text(x["name"])}</a>' for x in f["items"])
                + "</p></div>")
        body += "</div>"
    body += (
        "<h2>くわしく見る</h2>"
        '<a class="card" href="toshi/"><span class="t">都市計画</span>'
        '<span class="s">用途地域などの地図、都市計画マスタープラン、遠賀川駅南のまちづくり、地区計画、用途地域など</span></a>'
    )
    return page(site, title="まちの計画", body=body, depth=1, town_sources=True,
                description="遠賀町の総合計画を、防災・子育て・福祉・産業などの分野ごとにAIで要約し、原典へのリンクを付けた、非公式のページです。")


def render_plan_field(site: Site, field: dict, texts: list[str]) -> str:
    """分野のページ。町が挙げる課題と取組方針を、選ばずにすべて載せる。"""
    p = site.plan
    items = field["items"]
    body = (
        crumb(2, ("まちの計画", "plan/"), (field["name"], ""))
        + f'<h1>{esc_text(field["name"])}</h1>'
        + f'<p class="lead">町の計画が挙げる目標は「{esc_text(field["aim"])}」です。</p>'
        + plan_note(site, plan_period(site.plan))
    )
    if any(q.get("focus") for x in items for q in x["policies"]):
        body += ('<p class="meta mt-12"><span class="focus first">重点</span> '
                 "は、町が計画の中で重点テーマに当たるとしている取り組みです。</p>")
    if len(items) > 1:
        body += '<nav class="chips toc" aria-label="このページの内容">' + "".join(
            f'<a class="chip" href="#{x["slug"]}">{esc_text(x["name"])}</a>' for x in items) + "</nav>"
    for x in items:
        body += (
            f'<h2 id="{x["slug"]}">{esc_text(x["name"])}</h2>'
            + '<h3 class="sub">町が挙げている課題</h3>'
            + f'<div class="ai"><p class="tag">AI要約</p><p>{esc_text(x["issues"])}</p>'
            + plan_sources(site, [["kihon", x["page"]]]) + "</div>"
            + '<h3 class="sub">町が挙げている取り組み</h3>'
            + plan_box(site, x["policies"], refs=[["kihon", x["page"] + 1]])
        )
        if field["slug"] == "toshi-kiban" and x["slug"] == "kaihatsu":
            body += ('<a class="card mt-10" href="../toshi/"><span class="t">都市計画のページ</span>'
                     '<span class="s">都市計画マスタープランや遠賀川駅南のまちづくりを、もう少しくわしくまとめています</span></a>')
        body += plan_search(x["name"], texts)
    body += ('<p class="meta mt-26">検索の結果は、そのことばを含む一般質問と議案（AI要約を含む）です。'
             "別の書き方をしたものは出ません。</p>"
             '<h2>ほかの分野</h2><nav class="chips" aria-label="ほかの分野">'
             + "".join(f'<a class="chip" href="../{f["slug"]}/">{esc_text(f["name"])}</a>'
                       for f in p["fields"] if f is not field) + "</nav>")
    return page(site, title=f'{field["name"]}｜まちの計画', body=body, depth=2, town_sources=True,
                description=f'遠賀町の総合計画のうち「{field["name"]}」の課題と取り組みを、町の公開資料からAIで要約した、非公式のページです。')


def plan_map_section(site: Site) -> str:
    """地図。国の公開データから作る。町の図は使わない。"""
    m, p = site.plan_map, site.plan
    if not m:
        return ""
    gaps = "".join(
        f"<li>{esc_text(name)}の地区計画は、町の計画書では{esc_text(town)}ですが、このデータの範囲を測ると"
        f"約{ha}ヘクタールになり、合っていません。</li>" for name, town, ha in PM.area_gaps(m, p["districts"]))
    return (
        '<h2 id="map">地図で見る</h2>'
        '<div class="referral"><b>おおよその位置を示す参考図です。土地ごとの確認には使えません。</b><br>'
        "実際に決められている範囲と違うことがあります。正確な内容は、必ず町の窓口（都市計画課 都市計画係）でご確認ください。</div>"
        + PM.render(m, esc)
        + f'<p class="map-src">出典：<a href="{m["source"]}" target="_blank" rel="noopener">'
        "「国土数値情報（都市計画決定情報データ）」（国土交通省）</a>をもとに当サイトが作成</p>"
        '<div class="prose"><ul>'
        "<li>色は種類を見分けるためのもので、良し悪しを表すものではありません。</li>"
        "<li>色のない所は、このデータに用途地域が入っていない所です。</li>"
        "<li>2024年度版のデータです。遠賀町の分がいつの時点のものかは、国土交通省の一覧に書かれていません。</li>"
        "<li>道路と公園は、データに入っているものだけです。整備が済んでいるかどうかは、データからは分かりません。</li>"
        f"{gaps}"
        "<li>駅、国道、運動公園の文字は目印です。町の都市計画マスタープランの図を見て、おおよその位置に置きました。</li>"
        "</ul></div>"
        '<h3 class="sub">地図に出てくる地域の種類</h3>' + plan_box(site, p["zones"])
    )


def render_plan_toshi(site: Site) -> str:
    """都市計画。町の計画の要点と、議会での扱いを1ページで読めるようにする。

    町の図や文章は転載しない（町HPの著作権方針）。区画整理は、進めるべきかどうかに
    触れず、公表された事実を日付順に並べるだけにする。
    """
    depth = 2
    p = site.plan
    nav = [("glance", "ひと目でわかる"), *([("map", "地図で見る")] if site.plan_map else []), ("goals", "8つの目標"), ("relations", "計画どうしの関係"),
           ("north", "遠賀北地域"), ("south", "遠賀南地域"), ("ekiminami", "遠賀川駅南"),
           ("districts", "地区計画"), ("ricchi", "誘導する区域"), ("council", "議会での質問と議案"),
           ("words", "ことばの説明"), ("ask", "土地のことを調べるには")]

    levels = '<div class="arrow" aria-hidden="true">↓</div>'.join(
        f'<div class="level"><p class="cap">{esc_text(lv["level"])}</p><div class="boxes">'
        + "".join(
            f'<div class="box"><h3>{esc_text(x["head"])}<small>{esc_text(x["by"])}</small></h3>'
            f'<p>{esc_text(x["text"])}</p>{plan_sources(site, x["src"])}</div>' for x in lv["items"])
        + "</div></div>" for lv in p["relations"])

    regions = "".join(
        f'<h2 id="{r["id"]}">{esc_text(r["name"])}の方針</h2>'
        f'<p class="lead">マスタープランが挙げる将来像は「{esc_text(r["motto"])}」です。'
        "下は、計画に書かれている方針をすべて並べたものです。</p>"
        '<p class="places"><span>図に名前がある地区</span>'
        + "".join(f"<b>{esc_text(x)}</b>" for x in r["places"]) + "</p>"
        + plan_box(site, r["items"], refs=[["mp", r["page"]]])
        for r in p["regions"])

    # 駅南のあゆみ。町の資料の出来事と、題名に「駅南」がある議案を日付順に並べる
    rows = [(e["on"], f'<p>{esc_text(e["text"])}</p>{plan_sources(site, e["src"])}')
            for e in p["ekiminami"]["events"]]
    for b in site.bills:
        if "駅南" in b["title"] and b["decided_on"]:
            rows.append((b["decided_on"],
                         f'<p>町議会：<a href="../../bills/{bill_slug(b["id"])}/">{esc_text(b["title"])}</a>'
                         f'（{esc_text(b["result"])}）</p>{bill_origin(site, b)}'))
    timeline = "".join(f'<li><span class="when">{month_label(on)}</span>{h}</li>'
                       for on, h in sorted(rows, key=lambda r: r[0]))

    topics = ""
    for t, x in plan_topics(site):
        anchor = f'#t{x["no"]}' if x["no"] in summarized_topics(site, t) else ""
        url = site.voices_url(t["unid"], t["turns"][0]["huid"] if t["turns"] else None)
        topics += (
            f'<div class="card"><a class="t" href="../../questions/{thread_slug(t)}/{anchor}">{esc_text(x["title"])}</a>'
            f'<span class="s"><span class="mark">◆</span>{esc(t["questioner"])} 議員 ／ {esc(t["on"])}</span>'
            + (f'<p class="src"><span class="cap">原典</span><a href="{url}">会議録</a></p>' if url else "")
            + "</div>")
    bills = "".join(
        f'<div class="card"><a class="t" href="../../bills/{bill_slug(b["id"])}/">{esc_text(b["title"])}</a>'
        f'<span class="s">{esc_text(b["number"])} ／ {esc(b["decided_on"] or b["submitted_on"])}'
        f'{" ／ " + esc_text(b["result"]) if b["result"] else ""}</span>{bill_origin(site, b)}</div>'
        for b in plan_bills(site))

    words = "、".join(f"「{w}」" for w in p["council_words"])
    body = (
        crumb(depth, ("まちの計画", "plan/"), ("都市計画", ""))
        + "<h1>都市計画</h1>"
        + '<p class="lead">遠賀町の都市計画の要点と、議会での質問や議案をまとめたページです。</p>'
        + plan_note(site)
        + '<nav class="chips toc" aria-label="このページの内容">'
        + "".join(f'<a class="chip" href="#{i}">{esc_text(label)}</a>' for i, label in nav) + "</nav>"
        + '<h2 id="glance">ひと目でわかる遠賀町の都市計画</h2>' + plan_box(site, p["glance"])
        + plan_map_section(site)
        + '<h2 id="goals">まちづくりの8つの目標</h2>'
        + f'<div class="ai"><p class="tag">AI要約</p><p>{esc_text(p["goals"]["text"])}</p><ol class="goals">'
        + "".join(f"<li>{esc_text(x)}</li>" for x in p["goals"]["items"])
        + f'</ol>{plan_sources(site, p["goals"]["src"])}</div>'
        + '<h2 id="relations">計画どうしの関係</h2>'
        + f'<div class="ai levels"><p class="tag">AI要約</p>{levels}</div>'
        + regions
        + '<h2 id="ekiminami">遠賀川駅南のまちづくり</h2>'
        + plan_box(site, p["ekiminami"]["facts"])
        + '<h3 class="sub">これまでの経過</h3>'
        '<p class="meta">町の資料にある主な出来事と、題名に「駅南」がある議案を、日付順に並べています。</p>'
        + f'<div class="ai"><p class="tag">AI要約（議案は題名と結果をそのまま載せています）</p><ol class="timeline">{timeline}</ol></div>'
        + '<h2 id="districts">地区計画がある地区</h2>' + plan_box(site, p["districts"])
        + '<h2 id="ricchi">施設や住まいを誘導する区域</h2>'
        '<p class="lead">立地適正化計画で定められている区域です。</p>' + plan_box(site, p["ricchi"])
        + '<h2 id="council">議会での質問と議案</h2>'
        f'<p class="lead">{esc_text(coverage_label(site))}からの会議録から、質問事項や議案名に'
        "次のことばを含むものを、新しい順にすべて並べています。</p>"
        f'<div class="referral">{esc_text(words)}<br>'
        "町の公式HPの都市計画のページに出てくる用語です。別のことばで書かれた質問や議案は、"
        '関係があってもここには出ません。<a href="../../search/">ことばで検索</a>もお使いください。</div>'
        + '<h3 class="sub">一般質問</h3>' + (f'<div class="stack">{topics}</div>' if topics else "<p>ありません。</p>")
        + '<h3 class="sub">議案</h3>' + (f'<div class="stack">{bills}</div>' if bills else "<p>ありません。</p>")
        + '<h2 id="words">ことばの説明</h2>' + plan_box(site, p["words"])
        + '<h2 id="ask">土地のことを調べるには</h2>'
        '<div class="referral"><b>このページでは、個別の土地の用途地域や建築の条件は調べられません。</b><br>'
        "必ず町の窓口（都市計画課 都市計画係）でご確認ください。</div>"
        + '<div class="gap"></div>' + plan_box(site, p["ask"])
        + '<h2>使った資料</h2><div class="prose"><ul>'
        + "".join(f'<li><a href="{html.escape(x["url"])}">{esc_text(x["label"])}</a></li>' for x in p["sources"].values())
        + (f'<li><a href="{site.plan_map["source"]}" target="_blank" rel="noopener">国土数値情報 都市計画決定情報データ 2024年度版（国土交通省）</a></li>'
           if site.plan_map else "")
        + f'</ul><p>町の資料の一覧は<a href="{TOWN_PLAN_URL}">遠賀町公式ホームページの都市計画のページ</a>にあります。</p></div>'
    )
    return page(site, title="都市計画｜まちの計画", body=body, depth=depth, town_sources=True,
                description="遠賀町の都市計画の要点を町の公開資料からAIで要約し、議会での質問と議案へのリンクをまとめた、非公式のページです。")


# ---------------------------------------------------------------- ことばで検索

SEARCH_JS = Path(__file__).resolve().parents[2] / "site" / "assets" / "search.js"
VOICES_SEARCH = VOICES_TOP


def ai_text(summary: dict) -> str:
    """AI要約の本文を1つの文字列にする。検索の照合と抜粋に使う。"""
    out: list[str] = []
    for topic in summary.get("topics", []):
        for pt in topic.get("points", []):
            out += [pt.get("question", ""), pt.get("answer", "")]
    out += [pt.get("text", "") for pt in summary.get("points", [])]
    return "　".join(x for x in out if x)


def bill_speakers(site: Site, bill: dict) -> list[str]:
    """議案の質疑・討論で発言した議員。発言者での絞り込みに使う。"""
    names: list[str] = []
    for ref in bill["utterances"]:
        tr = site.transcripts.get(ref["unid"])
        if tr is None:
            continue
        u = next((x for x in tr.utterances if x.seq == ref["seq"]), None)
        if u and u.kind == "質問者" and u.name and u.name not in names:
            names.append(u.name)
    return names


def build_search_index(site: Site) -> list[dict]:
    """検索の索引。ブラウザが1回だけ取ってきて、その中で探す。

    `o` は公式の文言（通告書の質問事項・議案名・発言者名）、`s` はAI要約の本文。
    分けて持つのは、AI要約にだけ一致した結果にそう表示するため。
    会議録の原文は入れない（令和分だけで7MBを超え、町の会議録検索システムが
    すでに全文検索を提供している）。
    """
    out: list[dict] = []
    for t in site.threads:
        if t["meeting_id"] not in site.meetings:
            continue
        s = site.summaries.get(t["id"])
        topics = [x["title"] for x in t["topics"]]
        out.append({
            "k": "q",
            "u": f"questions/{thread_slug(t)}/",
            "t": thread_heading(t),
            "m": site.meetings[t["meeting_id"]]["name"],
            "d": t["on"],
            "y": t["on"][:4],
            "w": [t["questioner"]],
            "o": " ".join([t["questioner"]] + topics),
            "s": ai_text(s["summary"]) if s else "",
            "tp": topics,
        })
    for b in site.bills:
        if b["meeting_id"] not in site.meetings:
            continue
        s = site.summaries.get(b["id"])
        who = bill_speakers(site, b)
        on = b["decided_on"] or b["submitted_on"]
        out.append({
            "k": "b",
            "u": f"bills/{bill_slug(b['id'])}/",
            "t": f'{b["number"]}　{b["title"]}',
            "m": site.meetings[b["meeting_id"]]["name"],
            "d": on,
            "y": on[:4],
            "w": who,
            "o": " ".join([b["number"], b["title"]] + who),
            "s": ai_text(s["summary"]) if s else "",
        })
    return out


def render_search(site: Site, index: list[dict]) -> str:
    depth = 1
    who = sorted({w for e in index for w in e["w"]})
    years = sorted({e["y"] for e in index}, reverse=True)
    opt = lambda v, label: f'<option value="{esc(v)}">{esc(label)}</option>'
    v = css_version(str(SEARCH_JS))
    body = (
        crumb(depth, ("ことばで検索", ""))
        + "<h1>ことばで検索</h1>"
        + '<p class="lead">一般質問の質問事項・議案名・発言者と、AI要約の本文から探します。'
        "新しい順に並びます。</p>"
        + '<form id="search-form" class="search" data-root="../" role="search">'
        '<label class="sr" for="q">さがすことば</label>'
        '<div class="search-row"><input id="q" name="q" type="search" autocomplete="off" '
        'placeholder="例：給食　デマンドバス" enterkeyhint="search">'
        '<button type="submit">検索</button></div>'
        '<div class="search-filters">'
        '<label>発言者<select id="w"><option value="">すべて</option>'
        + "".join(opt(w, w) for w in who) + "</select></label>"
        '<label>年<select id="y"><option value="">すべて</option>'
        + "".join(opt(y, f"{y}年") for y in years) + "</select></label>"
        '<label>種類<select id="k"><option value="">すべて</option>'
        + opt("q", "一般質問") + opt("b", "議案") + "</select></label>"
        "</div></form>"
        + '<p id="search-status" class="meta" role="status" aria-live="polite"></p>'
        + '<div id="search-results" class="stack"></div>'
        + '<noscript><div class="referral">この検索はJavaScriptを使います。'
        "お使いのブラウザでJavaScriptが無効になっているため、検索できません。"
        '<a href="../meetings/">会議一覧</a>から探すこともできます。</div></noscript>'
        + '<h2>会議録の本文から探す</h2>'
        '<div class="referral">発言の本文すべてから探す場合は、遠賀町議会の'
        f'<a href="{VOICES_SEARCH}">会議録検索システム</a>をお使いください（外部サイト）。</div>'
        + '<h2>検索について</h2><div class="prose"><ul>'
        "<li>検索は<b>お使いの端末の中だけ</b>で行います。検索したことばは、本サイトのサーバーを含め、どこにも送られません。</li>"
        "<li><b>「AI要約に一致」</b>と表示された結果は、AIが書いた要約の中にことばが見つかったものです。"
        "AIの言い換えに一致しただけで、発言の原文にそのことばがあるとは限りません。</li>"
        "<li>複数のことばを空白で区切ると、すべてを含むものを探します。</li>"
        "</ul></div>"
        + f'<script src="../assets/search.js?v={v}" defer></script>'
    )
    return page(site, title="ことばで検索", body=body, depth=depth,
                description="一般質問の質問事項・議案名・発言者と、AI要約の本文から探します。")


def render_about(site: Site) -> str:
    depth = 1
    body = (
        crumb(depth)
        + "<h1>このサイトについて</h1>"
        + '<p class="lead">遠賀町議会の会議録をもとに、議事の流れと「誰が何を言い、町がどう答えたか」を'
        "わかりやすく見せる、<b>個人が運営する非公式サイト</b>です。</p>"
        "<h2>立場</h2><div class=\"stack\">"
        '<div class="card"><span class="t">町・議会の公式サイトではありません</span>'
        '<span class="s">遠賀町・遠賀町議会が公式に提供しているWEBサイトではありません。'
        "運営しているのは個人で、遠賀町・遠賀町議会とは関係がありません。</span></div>"
        f'<div class="card"><span class="t">{FOOTER_PARTY_HEAD}</span>'
        '<span class="s">「みらい議会」という名前は、チームみらいが公開しているソフトウェアの名称を、'
        "同団体の定める形式（みらい議会＠地域名）に従って借りているものです。"
        "見た目と言葉づかいは参考にしていますが、プログラムは独自に作成しており、運営にも内容にも同団体は関わっていません。"
        "このサイトは特定の政党・政治団体の立場に立つものではなく、チームみらいを含む"
        "いずれの政党の主張や政策を支持・宣伝するものでもありません。</span></div>"
        "</div>"
        "<h2>守っていること</h2><div class=\"stack\">"
        '<div class="card"><span class="t">評価や順位づけをしません</span>'
        '<span class="s">議員・会派・町に対する評価、点数付け、ランキング、賛否の色分けはしません。'
        "並べ順は日付・議案番号・通告順といった機械的なものだけです。</span></div>"
        '<div class="card"><span class="t">個人別の賛否は扱いません</span>'
        '<span class="s">どの議員が賛成・反対したかは公表されていません。'
        "会議録に記載があるのは起立採決の人数までで、このサイトでは推測しません。</span></div>"
        '<div class="card"><span class="t">原文へのリンクを必ず付けます</span>'
        '<span class="s">各発言から、遠賀町議会 会議録検索システムの該当箇所へ移動できます。'
        "正確な内容は必ず原典をご確認ください。</span></div>"
        '<div class="card"><span class="t">委員会の会議録はありません</span>'
        '<span class="s">議案が常任委員会に付託された場合、委員会の会議録はHPに公開されていません。'
        "付託されたという事実と委員会名だけを表示します。</span></div>"
        "</div>"
        "<h2>AI要約について</h2><div class=\"stack\">"
        '<div class="card"><span class="t">AIが書いた部分は点線の枠で囲みます</span>'
        '<span class="s">一般質問は通告書の質問事項ごとに、議案は質疑・討論があったものだけを要約しています。'
        "会議全体や定例会全体のまとめにはAIを使いません。要約の要約は原文から遠くなり、誤りが増えるためです。</span></div>"
        '<div class="card"><span class="t">要点ごとに原文へのリンクを付けます</span>'
        '<span class="s">どの発言をもとにした要点なのかが分かるようにしています。'
        "リンクの文字は発言した人の名前です。</span></div>"
        '<div class="card"><span class="t">機械で確かめてから載せています</span>'
        '<span class="s">要約に出てくる数字が原文にあるか、引用した発言が実在するかを、'
        "公開前に1件ずつ突き合わせています。合わないものは人が確認するまで載せません。</span></div>"
        + ('<div class="card"><span class="t">「まちの計画」は町の資料をもとにしています</span>'
           '<span class="s">「まちの計画」のページは、会議録ではなく、遠賀町が公開している計画書やHPと法令をもとに、'
           f'AI（{esc(site.plan["model"])}）が要約したものです。項目ごとに原典へのリンクを付け、数字と引用を原典と突き合わせています。</span></div>'
           if site.plan else "")
        +         '<div class="card"><span class="t">それでも誤りは残ります</span>'
        '<span class="s">AIの要約は完全ではありません。おかしいと思われた箇所は、'
        "必ず原文をご確認ください。お気づきの点はご連絡いただけると助かります。</span></div>"
        "</div>"
        + f'<div class="referral">使用しているモデルは <b>{esc(ai_model(site))}</b>、'
        f'要約の指示の版は <b>{esc(ai_prompt_version(site))}</b> です。'
        f'いま載せている要約は{len(site.summaries)}件です。</div>'
        + "<h2>ふりがなについて</h2><div class=\"stack\">"
        '<div class="card"><span class="t">ふりがなは自動で付けています</span>'
        '<span class="s">ページ上部の「ふりがな」ボタンで、表示と非表示を切り替えられます。'
        "読みは、このサイトが書いた文とAI要約に、読みの辞書（Sudachi）を使って自動で付けています。"
        "誤った読みが付いていることがあります。お気づきの点はご連絡ください。</span></div>"
        '<div class="card"><span class="t">会議録の発言と人の名前には付けません</span>'
        '<span class="s">会議録の発言と人の名前にはふりがなを付けていません。'
        "自動で付けた読みの誤りが、原文の誤りのように見えないようにするためです。"
        "一般質問通告書の質問事項、議案名、会議名は、見出しとして読みやすいようにふりがなを付けています。"
        "ふりがなは原典にはないもので、自動で付けた読みです。"
        "地名などの固有名詞は、読みを確かめたものにだけ付けています。</span></div>"
        "</div>"
        + "<h2>載せている期間</h2><div class=\"referral\">"
        f"このサイトが載せているのは<b>{esc_text(coverage_label(site))}以降</b>の会議録です。"
        "それより前の会議録は、下記の遠賀町議会 会議録検索システムでご覧になれます。</div>"
        "<h2>ソースコード</h2>"
        '<div class="referral">このサイトのプログラムは、'
        f'<a href="{SOURCE_URL}">GitHub</a>でMITライセンスのもとに公開しています。'
        "要約に使っている指示文（プロンプト）や、原文との照合の仕組みも読めます。"
        "会議録検索システムは全国の議会で使われているため、他の自治体でも転用できます。</div>"
        + "<h2>お問い合わせ</h2>"
        '<p class="lead">内容の誤りのご指摘や、掲載についてのご相談は、こちらまでお寄せください。</p>'
        + contact_block()
        + "<h2>データの出典</h2><div class=\"stack\">"
        f'<a class="card" href="{VOICES_TOP}">'
        '<span class="t">遠賀町議会 会議録検索システム（VOICES）</span>'
        '<span class="s">会議録の原文</span></a>'
        '<a class="card" href="https://www.town.onga.lg.jp/site/gikai/list20-62.html">'
        '<span class="t">一般質問通告書（遠賀町公式ホームページ）</span>'
        '<span class="s">質問事項・質問の要旨・質問の相手</span></a>'
        + (f'<a class="card" href="{site.plan["sources"]["sougou"]["url"]}">'
           '<span class="t">総合計画（遠賀町公式ホームページ）</span>'
           '<span class="s">まちの計画の分野別のページで使っている資料</span></a>'
           f'<a class="card" href="{TOWN_PLAN_URL}">'
           '<span class="t">都市計画（遠賀町公式ホームページ）</span>'
           '<span class="s">まちの計画のページで使っている資料。資料ごとのリンクはそのページにあります</span></a>'
           if site.plan else "")
        + (f'<a class="card" href="{site.plan_map["source"]}" target="_blank" rel="noopener">'
           '<span class="t">国土数値情報 都市計画決定情報データ（国土交通省）</span>'
           '<span class="s">都市計画のページの地図のもとになっているデータ</span></a>' if site.plan and site.plan_map else "")
        +         "</div>"
    )
    return page(site, title="このサイトについて", body=body, depth=depth,
                description="個人運営の非公式サイトであること、守っているルール、データの出典。")


_MEMBER_TITLE_RE = re.compile(r"^[０-９0-9]+番議員$")


def is_member_role(title: str) -> bool:
    """その発言が**議員としての発言**か。

    議員から町長になる人がいる（古野修）。町長・執行部としての発言まで議員ページに
    並べると、答弁が膨大で索引として使えなくなる。議員時代の発言だけを載せる。
    議長・副議長・委員長は議員が務めるので含める。
    """
    return bool(
        _MEMBER_TITLE_RE.match(title)
        or title in ("議長", "副議長", "臨時議長")
        or "委員長" in title
    )


def member_slug(site: Site, name: str) -> str:
    """議員ページのURLに使う名前。

    `masters/speakers.json` の `slugs` にローマ字があればそれを使う。
    無ければ氏名をそのまま使う（URLとしては動くが、共有するとパーセント符号化されて
    読みにくくなる。氏名の読みはこちらでは決められないので、人が入れる）。

    この名前はURLにも、書き出すフォルダの名前にもなる。区切り（/ \\）、引用符や <>、
    URLで意味を持つ記号、空白、先頭のドットが入っていたら、ビルドを止める（2026-10-23）。
    黙って書き換えると別人のページと重なりうるので、人が masters で直す。
    """
    slug = site.slugs.get(name, name)
    if not slug or _UNSAFE_SLUG_RE.search(slug) or slug.startswith("."):
        raise ValueError(f"議員ページのURLに使えない文字が入っています: {slug!r}"
                         "（masters/speakers.json の slugs で別名を指定してください）")
    return slug


_UNSAFE_SLUG_RE = re.compile(r'[/\\\x00-\x20"\'<>&%?#\s]')


def members_in_scope(site: Site) -> list[dict]:
    """議席を持ったことがある人。町長になった元議員も含む。"""
    return sorted(
        (s for s in site.speakers.values() if s["seats"]),
        key=lambda s: (s["last"], s["name"]), reverse=True,
    )


def render_member_index(site: Site) -> str:
    depth = 1
    members = members_in_scope(site)
    current = [m for m in members if m["name"] in site.current_members]
    past = [m for m in members if m["name"] not in site.current_members]

    def cards(group: list[dict]) -> str:
        return "".join(
            f'<a class="card" href="../members/{esc(member_slug(site, m["name"]))}/">'
            f'<span class="t">{esc(m["name"])}</span>'
            f'<span class="s">{esc("・".join(m["seats"]))}'
            f' ／ {esc(m["first"])} 〜 {esc(m["last"])}'
            + (f' ／ {esc(m["kind"])}' if m["kind"] != "議員" else "")
            + "</span></a>"
            for m in group
        )

    body = (
        crumb(depth)
        + "<h1>議員の発言</h1>"
        + '<p class="lead">このサイトが載せている会議録に発言のある議員です。'
        "現職かどうかは、いちばん新しい会議の出欠表に載っているかで分けています。"
        "並び順は最後に発言した日の新しい順で、順位づけではありません。</p>"
        + '<div class="referral">議員から町長になった人も載せていますが、'
        "<b>載せているのは議員だったときの発言だけ</b>です。"
        "町長・執行部としての答弁は量が膨大で、索引として使えなくなるため含めていません。</div>"
        + (f'<h2>現職議員</h2><div class="stack">{cards(current)}</div>' if current else "")
        + (f'<h2>過去の議員</h2><div class="stack">{cards(past)}</div>' if past else "")
    )
    return page(site, title="議員の発言", body=body, depth=depth,
                description="遠賀町議会の議員の一覧。発言した一般質問と議案への索引です。")


def render_member(site: Site, m: dict) -> str:
    depth = 2
    name = m["name"]
    threads = sorted((t for t in site.threads if t["questioner"] == name),
                     key=lambda t: t["on"], reverse=True)
    bills = site.member_bills.get(name, [])

    # 年別の件数。**その人のページの中だけ**で示し、議員間で並べた順位表は作らない。
    per_year = collections.Counter()
    for t in threads:
        per_year[t["on"][:4]] += len(t["topics"]) or 1
    counts = "".join(
        f'<div class="card"><span class="t">{esc(y)}年</span>'
        f'<span class="s">質問事項 {c}件</span></div>'
        for y, c in sorted(per_year.items(), reverse=True)[:6]
    )

    q_cards = "".join(
        f'<a class="card" href="../../questions/{thread_slug(t)}/">'
        f'<span class="t">{thread_heading_html(t, with_name=False)}</span>'
        f'<span class="s">{esc_text(site.meetings[t["meeting_id"]]["name"])} ／ {esc_text(t["on"])}'
        + (f' ／ 質問事項 {len(t["topics"])}件' if len(t["topics"]) > 1 else "")
        + "</span>" + topic_lines(t) + "</a>"
        for t in threads
    )

    b_cards = "".join(
        f'<a class="card" href="../../bills/{bill_slug(b["id"])}/">'
        f'<span class="t">{esc_text(b["number"])}　{esc_text(b["title"])}</span>'
        f'<span class="s">{esc_text(b["meeting"])} ／ {esc_text(b["decided_on"] or b["submitted_on"])}</span></a>'
        for b in bills[:40]
    )

    roles = "".join(
        f'<div class="row"><span>{esc(r["title"])}</span>'
        f'<span>{esc(r["first"])} 〜 {esc(r["last"])}</span></div>'
        for r in sorted(m["roles"], key=lambda r: r["first"])
    )

    non_member = [r["title"] for r in m["roles"] if not is_member_role(r["title"])]
    note_index = (
        (f'<div class="referral">この方は{esc("・".join(sorted(set(non_member))))}'
         "も務めています。ここに載せているのは<b>議員だったときの発言だけ</b>です。</div>"
         if non_member else "")
        + '<div class="referral">このページは索引です。発言の内容は各ページでご覧ください。'
        "賛否の記録は公表されていないため、このサイトでは扱っていません。</div>"
    )
    note_counts = (
        '<div class="referral">この数は一般質問の質問事項の件数です。'
        "ほかの議員と並べた順位づけはしていません。"
        "回数の多い少ないは、議員の仕事ぶりを表すものではありません。</div>"
    )

    body = (
        crumb(depth, ("議員", "members/"))
        + f"<h1>{esc(name)}</h1>"
        + f'<p class="meta">{esc("・".join(m["seats"]))} ／ {esc(m["first"])} 〜 {esc(m["last"])}'
        + (f' ／ 現在は{esc(m["kind"])}' if m["kind"] != "議員" else "") + "</p>"
        + (f'<h2>役職の記録</h2><div class="tally">{roles}</div>' if roles else "")
        + (f'<h2>質問した回数</h2><div class="stack">{counts}</div>{note_counts}' if counts else "")
        + (f'<h2>一般質問</h2><div class="stack">{q_cards}</div>' if q_cards else "")
        + (f'<h2>議案での発言</h2><div class="stack">{b_cards}</div>' if b_cards else "")
        + note_index
    )
    return page(site, title=name, body=body, depth=depth,
                description=f'{name}議員の一般質問と議案での発言の索引。')


# ---------------------------------------------------------------- 生成

def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def load_summaries(root: Path) -> tuple[dict[str, dict], int]:
    """AI要約を読む。**検証を通らなかったものは載せない。**

    原文にない数字や実在しない発言IDを含む要約を出すと、
    中立性・正確性の約束（CLAUDE.md）を破ることになる。
    人が確認して直すまでは、そのページに要約を出さないだけにする。
    """
    out: dict[str, dict] = {}
    held = 0
    for sub in ("threads", "bills"):
        for f in sorted((root / "data" / "summaries" / sub).glob("*.json")):
            s = json.loads(f.read_text(encoding="utf-8"))
            if not s.get("verified"):
                held += 1
                continue
            out[s["id"]] = s
    return out, held


def load_kekka(root: Path) -> dict[str, dict]:
    """町HP「審議案件・結果」から読んだ議決結果（`pipeline.verify.results --emit`）。"""
    path = root / "data" / "verify" / "kekka.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_plan(root: Path) -> dict | None:
    """「まちの計画」の説明文。**原典との照合を通っていなければ載せない**（議会のAI要約と同じ扱い）。"""
    path = root / "masters" / "plan.json"
    if not path.exists():
        return None
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not plan_is_verified(plan, root / "masters" / "plan.verified.json"):
        print("  ⚠ masters/plan.json が原典と照合されていません。「まちの計画」は載せません。"
              "python -m pipeline.verify.plan を実行してください")
        return None
    return plan


def load_furigana(root: Path, speakers: dict[str, dict], aliases: dict[str, str]) -> FG.Furigana:
    """ふりがなの設定を読む。

    `masters/furigana.json` の `readings` は人が確かめた読み（地名・元号など、
    自動では付けない固有名詞もこれで付く）、`skip` は読みを付けない語。
    発言者マスタの氏名と姓も付けない語に加える。AI要約に「古野町長」とあると、
    解析器が「古野町（地名）＋長」と切ってしまうため、先に氏名として取り除く。
    """
    path = root / "masters" / "furigana.json"
    conf = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    names = set(speakers) | set(aliases) | set(aliases.values())
    skip = set(conf.get("skip", [])) | names
    for name in names:
        first = next(iter(FG.tokenizer().tokenize(name)), None)
        if first is not None and first.part_of_speech()[2:4] == ("人名", "姓") and len(first.surface()) >= 2:
            skip.add(first.surface())
    return FG.Furigana(conf.get("readings", {}), skip)


def load_fino(root: Path) -> dict[str, int]:
    """state.json から UNID → FINO を作る。原文リンクの組み立てに使う。"""
    state_path = root / "state.json"
    if not state_path.exists():
        return {}
    out: dict[str, int] = {}
    for e in json.loads(state_path.read_text(encoding="utf-8")).get("fetched", []):
        m = re.search(r"data/raw/voices/(K_[A-Z0-9]+)\.html$", e["path"])
        f = re.search(r"FINO=(\d+)", e["url"])
        if m and f:
            out[m.group(1)] = int(f.group(1))
    return out


def build(root: Path, out: Path, since: date, limit_meetings: int | None) -> Site:
    from pipeline.parse.bills import meeting_id

    norm = root / "data" / "normalized"
    threads = json.loads((norm / "threads.json").read_text(encoding="utf-8"))
    bills = json.loads((norm / "bills.json").read_text(encoding="utf-8"))
    speakers = {s["name"]: s for s in json.loads((norm / "speakers.json").read_text(encoding="utf-8"))}

    transcripts: dict[str, T.Transcript] = {}
    meetings: dict[str, dict] = {}
    fino = load_fino(root)

    for f in sorted((root / "data" / "raw" / "voices").glob("K_*.html")):
        on = unid_to_date(f.stem)
        if on < since:
            continue
        tr = T.parse(decode_cp932(f.read_bytes()), f.stem)
        transcripts[f.stem] = tr
        mid, name = meeting_id(tr.title_raw)
        m = meetings.setdefault(mid, {"name": name, "days": [], "first": str(on), "last": str(on)})
        issue = int(re.sub(r"\D", "", f.stem[-5:-1]) or 0)
        m["days"].append({"on": str(on), "issue": issue, "count": len(tr.utterances),
                          "url": VOICES_BODY.format(fino=fino[f.stem]) if f.stem in fino else ""})
        m["first"] = min(m["first"], str(on))
        m["last"] = max(m["last"], str(on))

    if limit_meetings:
        keep = sorted(meetings, key=lambda k: meetings[k]["first"], reverse=True)[:limit_meetings]
        meetings = {k: meetings[k] for k in keep}
        transcripts = {k: v for k, v in transcripts.items()
                       if any(d["on"] in {x["on"] for x in meetings[mk]["days"]}
                              for mk in meetings for d in meetings[mk]["days"]
                              if d["on"] == str(unid_to_date(k)))}

    for m in meetings.values():
        m["days"].sort(key=lambda d: d["on"])

    threads = [t for t in threads if t["meeting_id"] in meetings and t["unid"] in transcripts]
    bills = [b for b in bills if b["meeting_id"] in meetings]

    # 議案での発言を、氏名から引けるようにする
    member_bills: dict[str, list[dict]] = collections.defaultdict(list)
    for b in bills:
        seen: set[str] = set()
        for ref in b["utterances"]:
            tr = transcripts.get(ref["unid"])
            if tr is None:
                continue
            u = next((x for x in tr.utterances if x.seq == ref["seq"]), None)
            if u is None or u.kind not in ("質問者", "答弁者") or not u.name:
                continue
            if not is_member_role(u.title):
                continue  # 町長・執行部としての答弁は議員ページに載せない
            if u.name not in seen:
                seen.add(u.name)
                member_bills[u.name].append(b)
    for v in member_bills.values():
        v.sort(key=lambda b: b["decided_on"] or b["submitted_on"], reverse=True)

    # 現職＝いちばん新しい会議の出欠表に載っている議員。日付の当て推量をしない。
    current_members: set[str] = set()
    if transcripts:
        newest = max(transcripts, key=lambda k: unid_to_date(k))
        aliases = {}
        mp = root / "masters" / "speakers.json"
        if mp.exists():
            aliases = json.loads(mp.read_text(encoding="utf-8")).get("aliases", {})
        current_members = {
            aliases.get(a.name, a.name) for a in transcripts[newest].attendance
            if a.status in ("出席", "欠席", "記載なし")
        }

    overrides = json.loads((root / "masters" / "speakers.json").read_text(encoding="utf-8")) \
        if (root / "masters" / "speakers.json").exists() else {}
    kekka = load_kekka(root)
    furigana = load_furigana(root, speakers, overrides.get("aliases", {}))
    summaries, held = load_summaries(root)
    print(f"  AI要約 {len(summaries)}件を読みました"
          + (f"（検証が通らず保留 {held}件）" if held else ""))
    return Site(out=out, transcripts=transcripts, fino=fino, threads=threads,
                bills=bills, speakers=speakers, meetings=meetings,
                slugs=overrides.get("slugs", {}), member_bills=dict(member_bills),
                current_members=current_members, summaries=summaries, kekka=kekka,
                furigana=furigana, plan=load_plan(root),
                plan_map=PM.load(root / "masters" / "plan_map.json"),
                updates=U.load(root / "masters" / "updates.json"),
                notices=N.load(root / "masters" / "notices.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="静的サイトを生成する")
    parser.add_argument("--all", action="store_true", help="平成17年から全部生成する")
    parser.add_argument("--limit-meetings", type=int, help="新しい順にこの会議数だけ生成する")
    parser.add_argument("--out", default="dist")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[2]
    out = root / args.out
    since = date(2005, 1, 1) if args.all else DEFAULT_FROM

    if not (root / "data" / "normalized" / "threads.json").exists():
        print("data/normalized が空です。先に pipeline.parse.* を実行してください。", file=sys.stderr)
        return 1

    site = build(root, out, since, args.limit_meetings)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(root / "site" / "assets", out / "assets")

    write(out / "index.html", render_index(site))
    write(out / "about" / "index.html", render_about(site))
    write(out / "privacy" / "index.html", render_privacy(site))
    index = build_search_index(site)
    write(out / "search" / "index.html", render_search(site, index))
    # 区切りを詰めて小さくする。エックスサーバーが圧縮して送るので、さらに小さくなる。
    write(out / "search" / "index.json",
          json.dumps(index, ensure_ascii=False, separators=(",", ":")))
    write(out / "terms" / "index.html", render_terms(site))
    write(out / "updates" / "index.html", render_updates(site))
    if site.plan:
        write(out / "plan" / "index.html", render_plan_top(site))
        write(out / "plan" / "toshi" / "index.html", render_plan_toshi(site))
        texts = [unicodedata.normalize("NFKC", e["o"] + " " + e["s"]).lower() for e in index]
        for field in site.plan["fields"]:
            write(out / "plan" / field["slug"] / "index.html", render_plan_field(site, field, texts))
    write(out / "meetings" / "index.html", render_meeting_index(site))
    for mid, m in site.meetings.items():
        write(out / "meetings" / mid / "index.html", render_meeting(site, mid, m))
    for t in site.threads:
        write(out / "questions" / thread_slug(t) / "index.html", render_thread(site, t))
    for b in site.bills:
        write(out / "bills" / bill_slug(b["id"]) / "index.html", render_bill(site, b))
    write(out / "members" / "index.html", render_member_index(site))
    for m in members_in_scope(site):
        write(out / "members" / member_slug(site, m["name"]) / "index.html", render_member(site, m))

    pages = sum(1 for _ in out.rglob("index.html"))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"会議 {len(site.meetings)} / 一般質問 {len(site.threads)} / 議案 {len(site.bills)}"
          f" / 議員 {len(members_in_scope(site))}")
    print(f"→ {out.relative_to(root)} に {pages}ページ（{size / 1_048_576:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
