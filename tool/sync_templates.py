# -*- coding: utf-8 -*-
"""addon/ の固定部分を生成ツールのテンプレートへ同期する。

A-4 のとおり、ツールが .mcaddon に詰めるブロック定義・スクリプト・モデル・
テクスチャは「曲データに依存しない固定テンプレート」で、正本は addon/ 側にある。
アドオン本体を直したら必ずこれを実行してツール側へ反映すること。

曲データから生成されるファイルは同期対象から外す（builder が毎回書き出すため）:
    BP/data/bgm_catalog.json
    BP/scripts/data/catalog_data.js
    RP/sounds/sound_definitions.json
    RP/sounds/bgm/           （フォルダごと。生成時に builder が作る）

manifest.json と texts/*.lang は同期する。builder が UUID・バージョン・
pack.name だけを差し替えるので、min_engine_version や依存モジュールの版は
addon/ 側を直せばツールの出力にも自動で追従する。

使い方: python tool/sync_templates.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "addon"
TEMPLATES = ROOT / "tool" / "bgm_tool" / "templates"

PACKS = ("BgmJukeboxBP", "BgmJukeboxRP")

#: パックのルートからの相対パスで、同期しないもの。
EXCLUDED = {
    "BgmJukeboxBP": {"data/bgm_catalog.json", "scripts/data/catalog_data.js"},
    "BgmJukeboxRP": {"sounds/sound_definitions.json"},
}

#: RP/sounds/bgm/ はテンプレートには作らない。
#: 空フォルダを保持するためのダミーファイルを置くと .mcaddon にそのまま混入するので、
#: 生成時に builder が必要なぶんだけ mkdir する。


def sync() -> int:
    if not ADDON.is_dir():
        print(f"addon フォルダが見つかりません: {ADDON}", file=sys.stderr)
        return 1

    copied = 0
    for pack in PACKS:
        source_root = ADDON / pack
        target_root = TEMPLATES / pack
        if target_root.exists():
            shutil.rmtree(target_root)
        target_root.mkdir(parents=True)

        excluded = EXCLUDED.get(pack, set())
        for source in sorted(source_root.rglob("*")):
            if not source.is_file():
                continue
            relative = source.relative_to(source_root).as_posix()
            if relative in excluded:
                continue
            if relative.startswith("sounds/bgm/"):
                continue
            target = target_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            copied += 1

    print(f"テンプレートを同期しました: {copied} ファイル -> {TEMPLATES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(sync())
