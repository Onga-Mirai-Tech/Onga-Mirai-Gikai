"""「まちの計画」ページの説明文（masters/plan.json）を、原典と照合する。

AIが書いた要約なので、公開の前に次の3つを機械で確かめる。

1. すべての項目に原典へのリンクがある
2. 文の中の数字が、その項目が挙げた原典の中にある
   （2045年度のような西暦は、原典が「令和27年」と書いていてもよい）
3. 「」で囲んだ引用が、その原典の中にそのままある

どれか1つでも合わなければ印を付けない。印のない内容は公開ページに出ない
（pipeline/build/site.py の load_plan）。図の中の文字のように機械で読めないものは、
目で見て写したことを `seen: true` で示し、2と3の結果を「要目視」として報告する。

原典の写しは data/raw/plan/ に置く（町の著作物なので private のデータリポジトリ）。

    python -m pipeline.verify.plan             照合して、通れば印を付ける
    python -m pipeline.verify.plan --refresh   原典を取り直し、変わった資料を知らせる
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "masters" / "plan.json"
# 照合の印。plan.json とは別に置き、説明文を書き換えたら指紋が合わなくなるようにする
STAMP = ROOT / "masters" / "plan.verified.json"
RAW = ROOT / "data" / "raw" / "plan"


def fingerprint(plan: dict) -> str:
    """内容の指紋。1文字でも書き換えると変わるので、照合をやり直すまで公開されない。"""
    body = {k: v for k, v in plan.items() if k != "_readme"}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_verified(plan: dict, stamp: Path = STAMP) -> bool:
    if not stamp.exists():
        return False
    return json.loads(stamp.read_text(encoding="utf-8")).get("fingerprint") == fingerprint(plan)


def iter_items(plan: dict):
    """（場所の名前, 文, 原典, seen）を順に出す。"""
    for key in ("glance", "districts", "ricchi", "ask", "words", "zones"):
        for x in plan[key]:
            yield f'{key}/{x["head"]}', x["text"] + " " + x.get("area", ""), x.get("src"), x.get("seen", False)
    t = plan["town_plan"]
    yield "town_plan", t["text"], t["src"], t.get("seen", False)
    for f in plan["fields"]:
        # 分野の名前と目指す姿は目次に、施策の名前は施策体系図（1ページ）にある
        yield f'fields/{f["slug"]}', f'「【{f["name"]}】」', [["kihon", 0]], False
        yield f'fields/{f["slug"]}/目指す姿', "「" + re.sub("[「」]", "", f["aim"]) + "」", [["kihon", 1]], False
        yield f'fields/{f["slug"]}/基本目標', f'「{f["goal"]}」', [["kihon", 0]], True
        for x in f["items"]:
            where, src = f'fields/{f["slug"]}/{x["name"]}', [["kihon", x["page"]]]
            yield where, f'「{x["name"]}」', [["kihon", 1]], False
            yield f"{where}/課題", x["issues"], src, False
            for q in x["policies"]:
                yield f'{where}/{q["head"][:12]}', f'「{q["head"]}」', src, True  # 見出しは字の情報が壊れている
                yield f'{where}/{q["head"][:12]}/文', q["text"], src, False
    g = plan["goals"]
    for item in g["items"]:
        yield f"goals/{item[:12]}", f"「{item}」", g.get("src"), g.get("seen", False)
    for lv in plan["relations"]:
        for x in lv["items"]:
            yield f'relations/{x["head"]}', x["text"], x.get("src"), x.get("seen", False)
    for r in plan["regions"]:
        src = [["mp", r["page"]]]
        yield f'regions/{r["name"]}/将来像', f'「{r["motto"]}」', src, True
        for p in r["places"]:
            yield f'regions/{r["name"]}/{p}', f"「{p}」", src, False
        for x in r["items"]:
            yield f'regions/{r["name"]}/{x["head"]}', x["text"], src, False
    for x in plan["ekiminami"]["facts"]:
        yield f'ekiminami/{x["head"]}', x["text"], x.get("src"), x.get("seen", False)
    for x in plan["ekiminami"]["events"]:
        y, m, *d = x["on"].split("-")
        when = f"{y}年{int(m)}月" + (f"{int(d[0])}日" if d else "")
        yield f'ekiminami/{x["on"]}', f'{when} {x["text"]}', x.get("src"), x.get("seen", False)


def squash(text: str) -> str:
    """照合のために、全角半角と空白・桁区切りの違いをならす。"""
    text = re.sub(r"[\s*]+", "", unicodedata.normalize("NFKC", text))  # * は用語の注の印
    return re.sub(r"(?<=\d),(?=\d{3})", "", text)


def _era(year: int) -> list[str]:
    out = [f"{year}年", f"{year})年"]
    if year >= 2019:
        out.append(f"令和{year - 2018}" if year > 2019 else "令和元")
    if 1989 <= year <= 2019:
        out.append(f"平成{year - 1988}")
    return out


def check(text: str, source: str) -> list[str]:
    """原典にない数字と引用を返す。source は squash 済み。"""
    missing: list[str] = []
    t = squash(text)
    for q in re.findall(r"「([^」]+)」", t):
        if q not in source and q not in re.sub("[「」]", "", source):
            missing.append(f"引用「{q}」")
    for y in re.findall(r"((?:19|20)\d\d)年", t):
        if not any(e in source for e in _era(int(y))):
            missing.append(f"{y}年")
    rest = re.sub(r"(?:19|20)\d\d年", "", t)
    for n in re.findall(r"\d+(?:\.\d+)?", rest):
        if not re.search(rf"(?<![\d.]){re.escape(n)}(?![\d]|\.\d)", source):
            missing.append(n)
    return missing


def pdf_page(src: dict, at) -> str:
    """資料に印刷されたページ番号 → PDFの何枚目か。"""
    return str(at + src.get("offset", 0)) if isinstance(at, int) else str(at)


def _raw_path(sid: str, src: dict) -> Path:
    ext = ".xml" if src.get("law") else Path(src["url"]).suffix
    return RAW / f"{sid}{ext}"


def _raw_url(src: dict) -> str:
    return f'https://laws.e-gov.go.jp/api/1/lawdata/{src["law"]}' if src.get("law") else src["url"]


def _strip(s: str) -> str:
    return squash(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", s, flags=re.S))))


def law_articles(raw: str) -> dict[str, str]:
    """法令XML → {"第9条": 本文}。"""
    out: dict[str, str] = {}
    for num, body in re.findall(r'<Article [^>]*Num="([\d_]+)"[^>]*>(.*?)</Article>', raw, re.S):
        head, *sub = num.split("_")
        out.setdefault(f"第{head}条" + "".join(f"の{s}" for s in sub), _strip(body))
    return out


def read_source(path: Path) -> dict[str, str]:
    """ページや条の番号 → 本文。空の番号に全文を入れる。"""
    if path.suffix == ".pdf":
        from pypdf import PdfReader
        pages = [p.extract_text() or "" for p in PdfReader(path).pages]
        out = {str(i): squash(p) for i, p in enumerate(pages, 1)}
        out[""] = "".join(out.values())
        return out
    raw = path.read_text(encoding="utf-8")
    out = {"": _strip(raw)}
    if path.suffix == ".xml":
        out.update(law_articles(raw))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="「まちの計画」の説明文を原典と照合する")
    parser.add_argument("--refresh", action="store_true", help="原典を取り直して、変わった資料を知らせる")
    args = parser.parse_args(argv)

    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    RAW.mkdir(parents=True, exist_ok=True)
    sources: dict[str, dict[str, str]] = {}
    fetcher = None
    for sid, src in plan["sources"].items():
        path = _raw_path(sid, src)
        old = read_source(path) if path.exists() else None
        if old is None or args.refresh:
            from pipeline.common.http import Fetcher
            fetcher = fetcher or Fetcher()
            path.write_bytes(fetcher.get(_raw_url(src)).body)
        sources[sid] = read_source(path)
        if old is not None and old != sources[sid]:
            print(f'  ⚠ 前と中身が変わった: {src["label"]}　{src["url"]}')

    failed = eyes = total = 0
    for where, text, refs, seen in iter_items(plan):
        total += 1
        if not refs:
            print(f"  ✗ {where}: 原典へのリンクがない")
            failed += 1
            continue
        at = lambda sid, p: pdf_page(plan["sources"][sid], p)
        unknown = [r for r in refs if r[0] not in sources or at(*r) not in sources[r[0]]]
        if unknown:
            print(f"  ✗ {where}: 原典の指定が見つからない {unknown}")
            failed += 1
            continue
        missing = check(text, "".join(sources[s][at(s, p)] for s, p in refs))
        if missing and seen:
            eyes += 1
            print(f"  ・{where}: 図からの転記なので要目視 {missing}")
        elif missing:
            failed += 1
            print(f"  ✗ {where}: 原典に見つからない {missing}")

    print(f"{total}項目を照合: 一致 {total - failed - eyes} / 要目視 {eyes} / 不一致 {failed}")
    if failed:
        STAMP.unlink(missing_ok=True)
    else:
        STAMP.write_text(json.dumps(
            {"fingerprint": fingerprint(plan), "items": total, "by_eye": eyes},
            ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
