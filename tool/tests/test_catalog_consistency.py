# -*- coding: utf-8 -*-
"""カタログモジュールの生成が Python 側と JS 側で食い違わないことの確認。

`tools/build_catalog.cjs`（リポジトリの addon/ を直接いじる開発フロー用）と
`bgm_tool.builder.render_catalog_module`（.exe が .mcaddon を吐くとき用）は
同じ形の `scripts/data/catalog_data.js` を出さなければならない。
どちらか片方だけ直して食い違うと、ツール経由で作ったアドオンだけ壊れる。

node が無い環境ではスキップする。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOOL_ROOT

from bgm_tool.builder import render_catalog_module

REPO_ROOT = TOOL_ROOT.parent
BUILD_CATALOG_CJS = REPO_ROOT / "tools" / "build_catalog.cjs"

SAMPLE_CATEGORIES = [
    {
        "id": "battle",
        "display_name": "戦闘",
        "songs": [
            {
                "id": "boss",
                "display_name": "ボス戦 ～最終決戦～",
                "sound_event": "bgmjb.boss",
                "duration_seconds": 187.25,
                "loop": True,
                "volume": 0.75,
            }
        ],
    },
    {
        "id": "town",
        "display_name": "街",
        "songs": [
            {
                "id": "market",
                "display_name": "Market Day",
                "sound_event": "bgmjb.market",
                "duration_seconds": 96.0,
                "loop": False,
                "volume": 1.0,
            }
        ],
    },
]


def _body(module_text: str) -> str:
    """先頭のコメント（生成元の説明）を除いた本体だけを比べる。"""
    index = module_text.index("export const CATALOG")
    return module_text[index:]


class CatalogConsistencyTest(unittest.TestCase):
    def setUp(self):
        if shutil.which("node") is None:
            self.skipTest("node が見つからないためスキップします")
        if not BUILD_CATALOG_CJS.is_file():
            self.skipTest(f"{BUILD_CATALOG_CJS} が見つかりません")

    def _render_with_node(self, catalog: dict, sound_definitions: dict) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            catalog_file = tmp_path / "catalog.json"
            sounds_file = tmp_path / "sounds.json"
            catalog_file.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
            sounds_file.write_text(
                json.dumps(sound_definitions, ensure_ascii=False), encoding="utf-8"
            )

            script = (
                "const fs = require('fs');"
                f"const m = require({json.dumps(str(BUILD_CATALOG_CJS))});"
                f"const c = JSON.parse(fs.readFileSync({json.dumps(str(catalog_file))}, 'utf8'));"
                f"const s = JSON.parse(fs.readFileSync({json.dumps(str(sounds_file))}, 'utf8'));"
                "process.stdout.write(m.renderCatalogModule(c, s));"
            )
            result = subprocess.run(
                ["node", "-e", script], capture_output=True, timeout=60
            )
            self.assertEqual(
                result.returncode,
                0,
                result.stderr.decode("utf-8", errors="replace"),
            )
            return result.stdout.decode("utf-8")

    def test_python_and_node_render_the_same_module(self):
        catalog = {"categories": SAMPLE_CATEGORIES}
        sound_definitions = {
            "format_version": "1.14.0",
            "sound_definitions": {
                "bgmjb.boss": {"category": "music", "sounds": []},
                "bgmjb.market": {"category": "music", "sounds": []},
            },
        }

        from_node = self._render_with_node(catalog, sound_definitions)
        from_python = render_catalog_module(catalog, ["bgmjb.market", "bgmjb.boss"])

        self.assertEqual(_body(from_python), _body(from_node))

    def test_empty_catalog_matches_too(self):
        catalog = {"categories": []}
        sound_definitions = {"format_version": "1.14.0", "sound_definitions": {}}

        from_node = self._render_with_node(catalog, sound_definitions)
        from_python = render_catalog_module(catalog, [])

        self.assertEqual(_body(from_python), _body(from_node))


if __name__ == "__main__":
    unittest.main()
