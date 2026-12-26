"""HTML に style="" や <style> を直接書いていないか。

本番の CSP（style-src 'self'）に止められて効かないが、手元のプレビューでは効いてしまう。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class TestInlineStyle(unittest.TestCase):
    def test_templates_have_no_inline_style(self):
        files = [*(ROOT / "pipeline" / "build").glob("*.py"), *(ROOT / "site" / "assets").glob("*.js")]
        self.assertTrue(files)
        for f in files:
            with self.subTest(f.name):
                found = re.findall(r"<[a-z][^<>]*\sstyle=|<style\b|setAttribute\(.style", f.read_text(encoding="utf-8"))
                self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
