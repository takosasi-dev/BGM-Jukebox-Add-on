# -*- coding: utf-8 -*-
"""ウィンドウを跨いで覚えておきたい小さな設定（出力先など）。

プロジェクトそのものは SQLite（7-3）に入れる。ここはアプリの状態だけで、
消えても作り直せるものしか置かない。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import paths

#: ここに置くのは**状態**だけ（前回どこを開いたか、窓がどうだったか）。
#:
#: 「どう振る舞ってほしいか」の**設定**は `preferences.py` が表で持っていて、
#: 既定値もあちらが正本。このファイルは中身の意味を知らず、入出力だけを持つ
#: （`preferences` がこちらを呼ぶので、逆向きに import してはいけない）。
_DEFAULTS = {
    "output_dir": "",
    "last_source_dir": "",
    #: 音源エディタの窓の大きさと位置（Tk の geometry 文字列）。空なら既定の大きさ。
    "editor_geometry": "",
    #: 最大化して閉じたか。次も最大化で開く。
    "editor_zoomed": False,
    #: 波形とイコライザの仕切りの位置（px）。0 なら既定（全体の 55%）。
    "editor_sash": 0,
    #: スペクトルアナライザーの窓を開いたままにしていたか・その大きさ。
    "analyzer_open": False,
    "analyzer_geometry": "",
    #: 上段（曲全体）を最後に描いた幅。**先読みが同じ幅で描くために要る**
    #: （幅はキャッシュの鍵に入っているので、違う幅で描いても 1 枚も当たらない）。
    "editor_overview_width": 0,
    #: 自分で作ったイコライザのプリセット `[{"name": ..., "eq": <json>}]`。
    "eq_presets": [],
    #: 音源エディタでコピーした音づくり（貼り付けの元）。
    #:
    #: **アプリを閉じても残す。** 「昨日詰めた曲と同じにしたい」は普通にあるし、
    #: 消えていても気づけない（貼り付けたつもりで何も起きない）。
    #: プロジェクトを跨いでも使える — 同じ素材から複数のアドオンを作ることがある。
    "edit_clipboard": {},
    #: 書き出しで最後に選んだフォルダと形式。
    "export_dir": "",
    "export_format": ".ogg",
    #: 「フォルダから選んで追加」でサブフォルダも見るか。次に開いたときも覚えておく。
    "scan_folder_recursive": True,
}

#: 自分で作れるプリセットの数。これ以上並べると選ぶほうが手間になる。
MAX_USER_PRESETS = 20


def _settings_path() -> Path:
    return paths.data_dir() / "settings.json"


def load() -> dict:
    settings = dict(_DEFAULTS)
    path = _settings_path()
    if path.is_file():
        try:
            settings.update(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    if not settings.get("output_dir"):
        settings["output_dir"] = str(paths.default_output_dir())
    return settings


def save(settings: dict) -> None:
    try:
        paths.ensure_data_dirs()
        _settings_path().write_text(
            json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


def update(**values) -> dict:
    """いくつかの項目だけ書き換える。読んで直して書くまでを 1 回で。

    エディタは閉じるたびに窓の大きさなど数項目を書くだけなので、
    呼ぶ側で毎回 `load` → 代入 → `save` を並べるとそこだけで散らかる。
    """
    settings = load()
    settings.update(values)
    save(settings)
    return settings


# --- イコライザのプリセット（自分で作ったもの） --------------------------------
#
# **プロジェクトではなくアプリ側に置く。** 「うちの環境ではこの EQ」という
# 好みは作るアドオンが変わっても持ち越したいもので、プロジェクトに閉じ込めると
# 新しく作るたびに組み直すことになる。
#
# 中身は `Equalizer.to_json()` の文字列をそのまま持つ。ここで EQ の形を知って
# しまうと、バンドを増やすたびにこのファイルも直すことになる。


def load_eq_presets() -> list:
    """`[(名前, EQ の JSON), ...]`。壊れている項目は黙って落とす。"""
    raw = load().get("eq_presets") or []
    presets = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        payload = item.get("eq")
        if not name or not isinstance(payload, str):
            continue
        presets.append((name, payload))
    return presets


def save_eq_preset(name: str, eq_json: str) -> list:
    """名前を付けて保存する。**同じ名前は上書き**（増やさない）。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("プリセットの名前を入力してください。")
    presets = [item for item in load_eq_presets() if item[0] != name]
    presets.append((name, str(eq_json)))
    # 古いものから落とす。上限に当たったことは呼ぶ側で伝える。
    presets = presets[-MAX_USER_PRESETS:]
    update(eq_presets=[{"name": item[0], "eq": item[1]} for item in presets])
    return presets


def delete_eq_preset(name: str) -> list:
    presets = [item for item in load_eq_presets() if item[0] != name]
    update(eq_presets=[{"name": item[0], "eq": item[1]} for item in presets])
    return presets
