"""都市計画のページの地図。

国土数値情報「都市計画決定情報データ」（国土交通省、CC BY 4.0）の遠賀町分を、
SVGの線に直して masters/plan_map.json に置く。サイトのビルドはこの JSON だけを読む。

    python -m pipeline.build.plan_map    data/raw/plan/ の zip から JSON を作り直す

- 約2.5m刻みに丸める。元のデータが「概ねの位置」を示すもので、土地ごとの判定に使えないため。
- 外部の地図サービスは使わない。見る人の情報を外に送らないため。
- 切り替えは HTML の input と CSS だけでする。JavaScript が動かなくても使える。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import zipfile
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "plan" / "map_A55-24_40384.zip"
MAP = ROOT / "masters" / "plan_map.json"
SOURCE_PAGE = "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A55-2024.html"
WIDTH = 2000  # 町の東西の幅をこの数にする（1あたり約2.5m）
M_LAT = 110940.0  # 緯度1度の長さ（m）。経度は町の緯度で縮める
LAT = 33.85

# 地図に重ねるもの。(id, 名前, 最初から出すか)。データに入っている種類はすべて出す
# （都市計画区域と立地適正化計画区域は町の全域なので、町の形として描く）。
LAYERS = (
    ("youto", "用途地域", True), ("douro", "都市計画道路", True), ("kouen", "公園", True),
    ("chikukei", "地区計画", False), ("tochiku", "土地区画整理事業", False),
    ("kyoju", "居住誘導区域", False), ("kinou", "都市機能誘導区域", False), ("bouka", "準防火地域", False),
)


# ---------------------------------------------------------------- データを作る

def _rings(geom: dict) -> list[list]:
    c = geom["coordinates"]
    return {"Polygon": lambda: c, "MultiPolygon": lambda: [r for p in c for r in p],
            "LineString": lambda: [c], "MultiLineString": lambda: c}[geom["type"]]()


def convert(raw: Path = RAW) -> dict:
    z = zipfile.ZipFile(raw)

    def load(name: str) -> list[dict]:
        file = next(n for n in z.namelist() if n.endswith(f"_{name}.geojson"))
        return json.loads(z.read(file).decode("utf-8-sig"))["features"]

    town = load("tokei")[0]["geometry"]
    xs, ys = zip(*[p[:2] for r in _rings(town) for p in r])
    m_lon = 111320.0 * math.cos(math.radians(LAT))
    unit = (max(xs) - min(xs)) * m_lon / WIDTH

    def xy(p) -> tuple[int, int]:
        return round((p[0] - min(xs)) * m_lon / unit), round((max(ys) - p[1]) * M_LAT / unit)

    def path(features: list[dict]) -> str:
        out = ""
        for f in features:
            for ring in _rings(f["geometry"]):
                pts = [xy(p) for p in ring]
                pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
                out += f"M{pts[0][0]} {pts[0][1]}l" + " ".join(
                    f"{b[0] - a[0]} {b[1] - a[1]}" for a, b in zip(pts, pts[1:]))
                out += "z" if ring[0] == ring[-1] else ""
        return out.replace(" -", "-")

    def named(name: str) -> list[dict]:
        out = []
        for f in load(name):
            pts = [xy(p) for p in _rings(f["geometry"])[0]]
            area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:]))) / 2 * unit * unit / 1e4
            out.append({"name": f["properties"]["DistName"], "ha": round(area, 1), "d": path([f]),
                        "x": round((min(p[0] for p in pts) + max(p[0] for p in pts)) / 2),
                        "y": round((min(p[1] for p in pts) + max(p[1] for p in pts)) / 2)})
        return out

    youto = load("youto")
    ritteki = load("ritteki")
    area = lambda kind: path([f for f in ritteki if f["properties"]["AreaType"] == kind])
    zones = sorted({(f["properties"]["YoutoCode"], f["properties"]["YoutoName"]) for f in youto})
    return {
        "_readme": "pipeline/build/plan_map.py が作る。手で書き換えない。"
                   "国土数値情報（都市計画決定情報データ）2024年度版（国土交通省、CC BY 4.0）を加工したもの。",
        "source": SOURCE_PAGE, "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
        "unit_m": round(unit, 4), "w": WIDTH, "h": max(xy(p)[1] for r in _rings(town) for p in r),
        "town": path([{"geometry": town}]),
        "zones": [{"code": c, "name": n.translate(str.maketrans("１２", "一二")),
                   "d": path([f for f in youto if f["properties"]["YoutoCode"] == c])} for c, n in zones],
        "douro": path(load("douro")), "kouen": path(load("kouen")), "bouka": path(load("bouka")),
        "kyoju": area("居住誘導区域"), "kinou": area("都市機能誘導区域"),
        "chikukei": named("chikukei"), "tochiku": named("tochiku"),
    }


def load(path: Path = MAP) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ---------------------------------------------------------------- 描く

# 目印。位置は、町の都市計画マスタープラン概要版3ページの図と重ねて読み取ったおおよそのもの。
# (名前, x, y, 点を打つか, 町全体の図にも出すか)
LANDMARKS = (("遠賀川駅", 1354, 1930, True, True), ("遠賀総合運動公園", 1580, 1950, False, False),
             ("国道3号", 800, 1690, False, False))
VIEW = (1240, 1590)            # 図の大きさ
CENTER = (-515, -1325)         # 「中心部」で見せる場所
SCALE_ALL = 0.44               # 「町全体」の縮尺


def _short(name: str) -> str:
    return re.sub(r"(地区)?地区計画$|土地区画整理事業$", "", name)


def area_gaps(m: dict, districts: list[dict]) -> list[tuple[str, str, float]]:
    """町の計画書の面積と、データの範囲の広さが1割より大きく違う地区計画。隠さずに注記する。"""
    out = []
    for d in districts:
        for x in m["chikukei"]:
            ha = float(re.search(r"[\d.]+", d["area"])[0])
            if _short(x["name"]) == d["head"].removesuffix("地区") and abs(x["ha"] / ha - 1) > 0.1:
                out.append((d["head"], d["area"], x["ha"]))
    return out


def render(m: dict, esc: Callable[[str], str]) -> str:
    """切り替えのボタンと図。input と図を兄弟に並べ、CSS の ~ で出し入れする。"""
    def pick(kind: str, group: str, key: str, label: str, on: bool, mark: str = "") -> str:
        name = f' name="{group}"' if kind == "radio" else ""
        return (f'<input type="{kind}" id="{group}-{key}"{name}{" checked" if on else ""}>'
                f'<label for="{group}-{key}">{mark}{label}</label>')

    key = lambda cls: f'<i class="key {cls}" aria-hidden="true"></i>'
    controls = (
        '<p class="cap">見る範囲</p>' + pick("radio", "mv", "center", "中心部", True) + pick("radio", "mv", "all", "町全体", False)
        + '<p class="cap">重ねるもの</p>'
        + "".join(pick("checkbox", "ml", i, name, on, "" if i == "youto" else key(i)) for i, name, on in LAYERS)
        + '<p class="cap">用途地域の色（押すと、その種類だけが濃くなります）</p>'
        + pick("radio", "mz", "0", "すべて", True)
        + "".join(pick("radio", "mz", str(z["code"]), z["name"], False, key(f'z{z["code"]}')) for z in m["zones"])
    )

    def text(x: int, y: int, name: str, cls: str = "") -> str:
        return f'<text x="{x}" y="{y}" class="{cls}">{esc(name)}</text>'

    def names(items: list[dict]) -> str:
        return "".join(text(x["x"], x["y"], _short(x["name"])) for x in items)

    marks = "".join(
        f'<g class="{"" if wide else "near"}">' + (f'<circle cx="{x}" cy="{y}" r="13"/>' if dot else "")
        + text(x, y - (26 if dot else 0), name) + "</g>"
        for name, x, y, dot, wide in LANDMARKS)

    def bar(cls: str, scale: float) -> str:
        w = round(1000 / m["unit_m"] * scale)
        return (f'<g class="bar {cls}"><path d="M40 {VIEW[1] - 40}h{w}m0-12v24m{-w}-24v24"/>'
                f'<text x="{40 + w // 2}" y="{VIEW[1] - 62}">1km</text></g>')

    svg = (
        f'<svg class="fig" viewBox="0 0 {VIEW[0]} {VIEW[1]}" role="img" '
        f'aria-label="{esc("遠賀町の用途地域、都市計画道路、公園などのおおよその位置を示した図")}"><g class="world">'
        f'<path class="town" d="{m["town"]}"/>'
        + '<g class="youto">' + "".join(
            f'<path class="zone z{z["code"]}" d="{z["d"]}"><title>{esc(z["name"])}</title></path>' for z in m["zones"]) + "</g>"
        + "".join(f'<path class="{i}" d="{m[i]}"/>' for i in ("kouen", "douro", "bouka", "kyoju", "kinou"))
        + "".join(f'<g class="{i}"><path d="{"".join(x["d"] for x in m[i])}"/>{names(m[i])}</g>' for i in ("tochiku", "chikukei"))
        + f'<g class="marks">{marks}</g></g>'
        + bar("center", 1) + bar("all", SCALE_ALL)
        + f'<g class="north"><path d="M{VIEW[0] - 60} 100V40m-16 24 16-24 16 24"/><text x="{VIEW[0] - 60}" y="140">北</text></g></svg>'
    )
    return f'<div class="map">{controls}{svg}</div>'


def main() -> int:
    if not RAW.exists():
        print(f"{RAW.relative_to(ROOT)} がありません。配布元: {SOURCE_PAGE}", file=sys.stderr)
        return 1
    m = convert()
    MAP.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"→ {MAP.relative_to(ROOT)}（{MAP.stat().st_size / 1024:.0f} KB）")
    for x in m["chikukei"] + m["tochiku"]:
        print(f'  {x["name"]} {x["ha"]}ha')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
