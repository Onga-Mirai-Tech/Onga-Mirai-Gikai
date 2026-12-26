"""「まちの計画」のもとになっている資料の点検。月次更新のときに動く。

気づくところまでを自動にする。要約の作り直しと公開の判断は人がする
（総合計画のPDFは見出しの文字情報が壊れていて、画像を見て書き取る必要があるため）。

見るもの:
  1. 町のページ（plan.json の sources と、都市計画の一覧）の本文と、載っているリンク
  2. PDF が差し替えられていないか（ダウンロードはせず、更新日時と大きさだけを見る）
  3. 引いている法令の条文が変わっていないか
  4. 総合計画の期間の終わりが近いか、過ぎたか
  5. 国土数値情報（地図のデータ）に新しい年度版が出たか

前回の様子は watch.json にある。変わったものがあれば、GitHub の Issue に出す文面を書く。
Issue は誰でも見られるので、資料の名前・リンク・やることだけを書く。

    python -m pipeline.verify.watch --out /tmp/notice.md
        知らせることがあれば /tmp/notice.md を書く（1行目が題名）。なければ書かない
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from pipeline.build.plan_map import SOURCE_PAGE
from pipeline.build.site import TOWN_PLAN_URL
from pipeline.common.http import FetchError, Fetcher
from pipeline.verify import plan as V

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "watch.json"
JST = timezone(timedelta(hours=9))
INDEX = "都市計画の一覧（町の公式HP）"
MAP_NAME = "国土数値情報 都市計画決定情報データ"
RETRY_MONTHS = 2  # 続けてこの回数つながらなかったら知らせる（一時的な不調では知らせない）

TODO = {
    "plan": "総合計画のページに新しい資料が載りました。次の基本計画であれば、分野別のページの作り直しが必要です。",
    "period": "総合計画の前期基本計画の期間です。",
    "town": "内容を見て、要約に影響するかを確かめてください（docs/運用メモ.md「5-2. 「まちの計画」の見直し」）。",
    "map": "地図のデータの差し替えができます（docs/運用メモ.md「5-2」の6）。",
    "error": "リンク切れや、ページの作りの変更が考えられます。",
}
HEADS = {"plan": "総合計画", "period": "計画の期間", "town": "町の資料・法令", "map": "地図のデータ", "error": "確認できなかったもの"}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def page_main(raw: str, base: str) -> tuple[str, dict[str, str]]:
    """町のページの本文と、その中のリンク（URL → 名前）。更新日や関連情報は含めない。"""
    m = re.search(r'<div id="main_body"[^>]*>(.*?)<div id="(?:section_footer|content_footer|sidebar|footer)', raw, re.S)
    if not m:
        raise ValueError("本文が見つからない")
    body = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", m[1], flags=re.S)
    plain = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    links = {urljoin(base, html.unescape(u)): plain(t)
             for u, t in re.findall(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', body, re.S)}
    return plain(body), {u: t for u, t in links.items() if t}


def safe(text: str) -> str:
    """よそのページから取った文字を、Issue に書いても記号として働かないようにする。"""
    return re.sub(r"[\[\]<>`@#*_|\\]", " ", text)[:80].strip()


def link(name: str, url: str) -> str:
    return f"[{safe(name)}]({url})" if re.fullmatch(r"https?://[\w./?=&%~:+-]+", url) else safe(name)


def cited_articles(plan: dict) -> dict[str, list[str]]:
    out: dict[str, set[str]] = {}
    for _where, _text, refs, _seen in V.iter_items(plan):
        for sid, at in refs or []:
            if "law" in plan["sources"][sid]:
                out.setdefault(sid, set()).add(str(at))
    return {k: sorted(v) for k, v in out.items()}


def period_notice(until: str, today: date, done: list[str]) -> tuple[str, str] | None:
    """計画の期間の知らせ。終わる2か月前の月から1度、終わったあとに1度。"""
    end = date.fromisoformat(until)
    label = f"{end.year}年{end.month}月"
    if today > end:
        key, text = f"{until}:over", (
            f"期間が{label}で終わりました。次の公開作業のときに、分野別のページへ「期間は終わりました」という断りが自動で出ます。"
            "公開の予定がなければ、GitHub Actions の deploy を手動で実行してください。")
    elif (end.year - today.year) * 12 + end.month - today.month <= 2:
        key, text = f"{until}:near", f"期間が{label}で終わります。町のホームページに次の計画が出ていないか確かめてください。"
    else:
        return None
    return None if key in done else (key, text)


def run(plan: dict, state: dict, fetcher, today: date) -> tuple[dict, list[tuple[str, str]]]:
    """（新しい状態, [(種類, 1行の知らせ)]）。初めて見るURLは、記録するだけで知らせない。"""
    seen, errors = state.get("seen", {}), state.get("errors", {})
    new_seen: dict[str, dict] = {}
    new_errors: dict[str, int] = {}
    notes: list[tuple[str, str]] = []

    def failed(name: str, url: str, why: str) -> None:
        if url in seen:
            new_seen[url] = seen[url]
        new_errors[url] = errors.get(url, 0) + 1
        if new_errors[url] == RETRY_MONTHS:
            notes.append(("error", f"{link(name, url)}：{RETRY_MONTHS}回続けて確認できませんでした（{safe(why)}）"))

    def watch_page(name: str, url: str, kind: str, links_only: bool = False) -> None:
        text, links = page_main(fetcher.get(url).body.decode("utf-8", "replace"), url)
        now = {"links": links} if links_only else {"text": digest(text), "links": links}
        old = seen.get(url)
        new_seen[url] = now
        if old is None or old == now:
            return
        added = [link(t, u) for u, t in links.items() if u not in old["links"]]
        gone = [safe(t) for u, t in old["links"].items() if u not in links]
        detail = "".join([f"\n  - 増えたもの：{x}" for x in added] + [f"\n  - なくなったもの：{x}" for x in gone])
        if detail or old.get("text") != now.get("text"):
            is_plan = kind == "plan" and any(re.search("基本計画|基本構想|総合計画", t)
                                             for u, t in links.items() if u not in old["links"])
            notes.append(("plan" if is_plan else "town",
                          f"{link(name, url)}{'の内容が変わりました' if not detail else 'に載っているものが変わりました'}{detail}"))

    def watch_pdf(name: str, url: str) -> None:
        h = fetcher.head(url).headers
        get = lambda k: (re.search(rf"(?im)^{k}:\s*(.+?)\s*$", h) or ["", ""])[1]
        now = {"modified": get("last-modified"), "size": get("content-length")}
        if not any(now.values()):
            raise ValueError("更新日時と大きさが分からない")
        old = seen.get(url)
        new_seen[url] = now
        if old is not None and old != now:
            notes.append(("town", f"{link(name, url)} のファイルが差し替えられました"))

    def watch_law(name: str, url: str, src: dict, articles: list[str]) -> None:
        tmp = V.law_articles(fetcher.get(V._raw_url(src)).body.decode("utf-8"))
        now = {a: digest(tmp[a]) if a in tmp else "" for a in articles}
        old = seen.get(url)
        new_seen[url] = now
        changed = [a for a in articles if old is not None and a in old and old[a] != now[a]]
        if changed:
            notes.append(("town", f"{link(name, url)} の{'、'.join(changed)}が変わりました"))

    def guard(name: str, url: str, fn, *args) -> None:
        try:
            fn(*args)
        except (FetchError, ValueError, KeyError) as e:
            failed(name, url, str(e).split(":")[0])

    cited = cited_articles(plan)
    for sid, src in plan["sources"].items():
        name, url = src["label"], src["url"]
        if "law" in src:
            guard(name, url, watch_law, name, url, src, cited.get(sid, []))
        elif url.endswith(".pdf"):
            guard(name, url, watch_pdf, name, url)
        else:
            guard(name, url, watch_page, name, url, "plan" if sid == "sougou" else "town")
    guard(INDEX, TOWN_PLAN_URL, watch_page, INDEX, TOWN_PLAN_URL, "town", True)

    def watch_map() -> None:
        using = int(re.search(r"-(\d{4})\.html$", SOURCE_PAGE)[1])
        page = re.sub(r"<[^>]+>", "", fetcher.get(SOURCE_PAGE).body.decode("utf-8", "replace"))
        m = re.search(r"最新のデータは\s*(\d{4})年度", page)
        if not m:
            raise ValueError("最新の年度の記載が見つからない")
        latest = int(m[1])
        if latest > max(using, seen.get(SOURCE_PAGE, {}).get("year", using)):
            notes.append(("map", f"{link(MAP_NAME, SOURCE_PAGE)}に{latest}年度版が出ました（いま使っているのは{using}年度版）"))
        new_seen[SOURCE_PAGE] = {"year": latest}
    guard(MAP_NAME, SOURCE_PAGE, watch_map)

    done = list(state.get("period", []))
    p = period_notice(plan["town_plan"]["until"], today, done)
    if p:
        done.append(p[0])
        notes.append(("period", p[1]))
    return {"_readme": "pipeline/verify/watch.py の記録。手で書き換えない。", "checked_on": today.isoformat(),
            "seen": new_seen, "errors": new_errors, "period": done}, notes


def notice(notes: list[tuple[str, str]], today: date) -> str:
    """Issue の文面。1行目が題名。"""
    kinds = [k for k in HEADS if any(n[0] == k for n in notes)]
    out = [f"月次点検のお知らせ {today.isoformat()}：" + "、".join(HEADS[k] for k in kinds), "",
           "月次更新の自動点検で、確認が必要なものが見つかりました。サイトの内容はまだ変わっていません。"]
    for k in kinds:
        out += ["", f"## {HEADS[k]}", "", TODO[k], ""] + [f"- [ ] {t}" for kind, t in notes if kind == k]
    out += ["", "---", "確認が済んだら、この Issue を閉じてください。同じ内容では、あらためて知らせません。"]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="「まちの計画」のもとの資料を点検する")
    parser.add_argument("--out", type=Path, required=True, help="知らせることがあるときに文面を書くファイル")
    args = parser.parse_args(argv)
    plan = json.loads(V.PLAN.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    today = datetime.now(JST).date()
    fetcher = Fetcher()
    state, notes = run(plan, state, fetcher, today)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    args.out.unlink(missing_ok=True)
    if notes:
        args.out.write_text(notice(notes, today), encoding="utf-8")
    print(f"{len(state['seen'])}件を点検（リクエスト {fetcher.request_count}回）。知らせること {len(notes)}件、"
          f"確認できなかったもの {len(state['errors'])}件")
    for url in state["errors"]:
        print(f"  ⚠ {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
