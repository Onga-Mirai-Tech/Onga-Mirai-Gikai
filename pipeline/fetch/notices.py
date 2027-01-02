"""町のお知らせ（議会日程・意見募集）を町公式HPから読み、masters/notices.json に書く。

週2回、GitHub Actions（notices.yml）が動かす。変わったときだけ確認用の Pull Request を作り、
人がマージしたら公開する。載せるのは名前・日付・町のページへのリンクだけ。

見るページ:
  - 議会日程の一覧 → それぞれの会期のページ（議事日程の日付）
  - 議会Live中継（全日程と開始時刻。会期のページより先に全部の日が載る）
  - パブリックコメントの一覧 → 募集中のもののページ（提出期限）

日程に年が書かれていない所があるので、曜日と合う年だけを使う。合わなければ失敗にする。

    python -m pipeline.fetch.notices
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pipeline.common.http import Fetcher
from pipeline.common.town_page import page_main

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "masters" / "notices.json"
TOWN = "https://www.town.onga.lg.jp"
SESSIONS = f"{TOWN}/site/gikai/list20-61.html"
LIVE = f"{TOWN}/site/gikai/14556.html"
GUIDE = f"{TOWN}/site/gikai/1579.html"
COMMENTS = f"{TOWN}/life/5/19/160/"
JST = timezone(timedelta(hours=9))
WEEK = "月火水木金土日"
README = "町公式HPの議会日程と意見募集。pipeline/fetch/notices.py が書く。手で直しても、次の確認で町のページの内容に戻る。"

_ZEN = str.maketrans("０１２３４５６７８９", "0123456789")
_DAY_RE = re.compile(r"(?:令和\s*(\d+)年\s*)?(\d{1,2})月\s*(\d{1,2})日\s*[（(]([月火水木金土日])(?:曜日?)?[）)]")
_TIME_RE = re.compile(r"\s*(?:午前)?\s*(\d{1,2})時(?:\s*(\d{1,2})分)?")


def read_days(text: str, today: date) -> list[tuple[date, str]]:
    """「12月 15日（火曜日） 9時30分から」を [(日付, "9時30分")] にする。"""
    out = []
    text = text.translate(_ZEN)
    for m in _DAY_RE.finditer(text):
        era, mon, day, week = m.groups()
        years = [2018 + int(era)] if era else sorted((today.year - 1, today.year, today.year + 1),
                                                     key=lambda y: abs((date(y, int(mon), 1) - today).days))
        fit = [d for d in (date(y, int(mon), int(day)) for y in years) if WEEK[d.weekday()] == week]
        if not fit:
            raise ValueError(f"日付と曜日が合わない: {m[0]}")
        t = _TIME_RE.match(text, m.end())
        out.append((fit[0], f"{t[1]}時{t[2] + '分' if t[2] else ''}" if t else ""))
    return out


def read_sessions(fetcher, today: date) -> list[dict]:
    """町の「議会日程」に載っている会期。終わったものも、次が載るまでは残る。"""
    _, links = page_main(fetcher.get(SESSIONS).body.decode("utf-8", "replace"), SESSIONS)
    found = {u: t for u, t in links.items() if re.search("定例会|臨時会", t)}
    if not found:
        return []
    live, _ = page_main(fetcher.get(LIVE).body.decode("utf-8", "replace"), LIVE)
    # 中継のページは「お知らせ 遠賀町議会12月定例会 Live中継 12月15日…」。注意書きより前だけを読む
    head = re.search(r"(\d{1,2}月(?:定例会|臨時会))(.*?)(?:議会\s*Live中継\s|※|$)", live.translate(_ZEN))
    out = []
    for url, title in found.items():
        text, _ = page_main(fetcher.get(url).body.decode("utf-8", "replace"), url)
        days = {d: t for d, t in read_days(text, today)}
        name = re.search(r"\d{1,2}月(?:定例会|臨時会)", title.translate(_ZEN))
        if head and name and head[1] == name[0]:
            days.update(read_days(head[2], today))
        out.append({"name": name[0] if name else title, "url": url,
                    "days": [{"on": d.isoformat(), **({"time": t} if t else {})} for d, t in sorted(days.items())]})
    return out


def read_comments(fetcher, today: date) -> list[dict]:
    """意見募集。提出期限を過ぎたものは外す。期限の変更に気づけるよう、毎回読み直す。"""
    _, links = page_main(fetcher.get(COMMENTS).body.decode("utf-8", "replace"), COMMENTS)
    out = []
    for url, title in links.items():
        m = re.fullmatch(r"(.+?)(?:に対する|についての|の)パブリックコメントを(?:実施|募集)し(?:ます|ています)", title)
        if not m:
            continue
        text, _ = page_main(fetcher.get(url).body.decode("utf-8", "replace"), url)
        part = re.search(r"提出期限(.{0,60})", text.translate(_ZEN))
        days = read_days(part[1], today) if part else []
        if not days:
            raise ValueError(f"提出期限を読み取れない: {url}")
        item = {"name": m[1], "url": url, "until": days[-1][0].isoformat(), "time": days[-1][1]}
        if item["until"] >= today.isoformat():
            out.append(item)
    return sorted(out, key=lambda c: (c["until"], c["url"]))


def update(old: dict, fetcher, today: date) -> dict:
    """中身が変わらないときは、確認した日も動かさずに前のものを返す（毎回 PR にならないように）。"""
    new = {"sessions": read_sessions(fetcher, today),
           "comments": read_comments(fetcher, today)}
    # 期限を過ぎた意見募集は、画面では自動で消える。それだけのために PR は作らない
    live = [c for c in old.get("comments", []) if c["until"] >= today.isoformat()]
    if new["sessions"] == old.get("sessions") and new["comments"] == live:
        return old
    return {"_readme": README, "checked_on": today.isoformat(), **new}


def load(path: Path = PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="町のお知らせ（議会日程・意見募集）を読む").parse_args(argv)
    old, fetcher = load(), Fetcher()
    new = update(old, fetcher, datetime.now(JST).date())
    print(f"リクエスト {fetcher.request_count}回。" + ("変更なし" if new is old else "変更あり"))
    if new is not old:
        PATH.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for s in new["sessions"]:
            print(f"- 議会日程：{s['name']}　" + "、".join(d["on"] + (f" {d['time']}" if "time" in d else "") for d in s["days"]) + f"　{s['url']}")
        for c in new["comments"]:
            print(f"- 意見募集：{c['name']}　{c['until']} {c['time']}まで　{c['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
