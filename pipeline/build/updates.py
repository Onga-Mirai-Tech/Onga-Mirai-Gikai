"""更新履歴（masters/updates.json）を読む。会議録が増えたときの記録もここで足す。

機能の追加やページの更新は、変えた人が masters/updates.json の `entries` に手で書く。
会議録の追加だけは決まった形なので、月次更新（summarize-collect.yml）が次のコマンドで足す。

    python -m pipeline.build.updates             増えた会議録があれば履歴に足す
    python -m pipeline.build.updates --baseline  いま載っている会議を「記録済み」にするだけ

`recorded` は、履歴に反映済みの会議と日数。これと比べて増えたぶんだけを足す。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UPDATES = ROOT / "masters" / "updates.json"
KINDS = ("公開", "新機能", "ページの更新", "会議録の追加", "訂正", "規約の改訂")
JST = timezone(timedelta(hours=9))


def load(path: Path = UPDATES) -> list[dict]:
    """新しい順。同じ日のものは、ファイルに書いた順のまま。"""
    if not path.exists():
        return []
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    return sorted(entries, key=lambda e: e["on"], reverse=True)


def add_meetings(data: dict, meetings: dict[str, dict], today: str) -> list[dict]:
    """まだ記録していない会議と、日程が増えた会議を履歴の先頭に足す。足したものを返す。"""
    added = []
    for mid, m in sorted(meetings.items(), key=lambda kv: kv[1]["first"], reverse=True):
        days, before = len(m["days"]), data["recorded"].get(mid, 0)
        if days <= before:
            continue
        title = f'{m["name"]}を追加' if not before else f'{m["name"]}の日程を追加'
        added.append({"on": today, "kind": "会議録の追加", "title": title,
                      "text": f"会議録{days - before}日分を読めるようにしました。", "href": f"meetings/{mid}/"})
        data["recorded"][mid] = days
    data["entries"][:0] = added
    return added


def main(argv: list[str] | None = None) -> int:
    from pipeline.build import site as S

    parser = argparse.ArgumentParser(description="増えた会議録を更新履歴に足す")
    parser.add_argument("--baseline", action="store_true", help="履歴には足さず、記録済みにするだけ")
    args = parser.parse_args(argv)

    data = json.loads(UPDATES.read_text(encoding="utf-8"))
    meetings = S.build(ROOT, ROOT / "dist", S.DEFAULT_FROM, None).meetings
    if args.baseline:
        data["recorded"] = {mid: len(m["days"]) for mid, m in sorted(meetings.items())}
        added = []
    else:
        added = add_meetings(data, meetings, datetime.now(JST).strftime("%Y-%m-%d"))
    UPDATES.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"更新履歴に{len(added)}件を足しました" + "".join(f'\n  {e["on"]}  {e["title"]}：{e["text"]}' for e in added))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
