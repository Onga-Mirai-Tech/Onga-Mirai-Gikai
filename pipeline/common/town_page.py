"""町公式HPのページから、本文とリンクを取り出す。"""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin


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
