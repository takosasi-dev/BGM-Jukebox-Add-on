# -*- coding: utf-8 -*-
"""保存先とバンドルリソースの場所解決。

A-2 の「実行ファイルと同じフォルダまたは %LOCALAPPDATA% 配下」は
`%LOCALAPPDATA%\\BgmJukeboxAddonTool` に確定した。exe と同じ場所に書くと
Program Files 配下へ置かれた場合に書き込めないため。

環境変数 `BGMJB_TOOL_DATA_DIR` で上書きできる（テストと持ち運び運用のため）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "BgmJukeboxAddonTool"
DATA_DIR_ENV = "BGMJB_TOOL_DATA_DIR"


def is_frozen() -> bool:
    """PyInstaller でバンドルされた exe として動いているか。"""
    return getattr(sys, "frozen", False)


def resource_root() -> Path:
    """バンドルされたリソース（テンプレート・ffmpeg）の親フォルダ。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def template_dir() -> Path:
    """固定テンプレート（ブロック定義・スクリプト・モデル・テクスチャ）の置き場。"""
    return resource_root() / "templates"


def bundled_ffmpeg_dirs() -> list[Path]:
    """ffmpeg / ffprobe を探す候補フォルダ（優先順）。

    ビルド済みの exe では、ffmpeg 一式はバンドルのルート（= resource_root）に置く。
    サブフォルダに入れると PyInstaller が DLL をルートにも複製して容量が倍になるため
    （build.spec に理由を書いてある）。
    """
    candidates = [resource_root(), resource_root() / "ffmpeg"]
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([exe_dir, exe_dir / "ffmpeg"])
    # 開発時はリポジトリの tool/vendor/ffmpeg を見る
    candidates.append(Path(__file__).resolve().parent.parent / "vendor" / "ffmpeg")
    return candidates


def data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / APP_DIR_NAME
    return Path.home() / f".{APP_DIR_NAME}"


def db_path() -> Path:
    return data_dir() / "projects.db"


def projects_dir() -> Path:
    """プロジェクトごとの作業フォルダ（変換済み音声の保管先）の親。"""
    return data_dir() / "projects"


def project_dir(addon_id: int, slug: str) -> Path:
    return projects_dir() / f"{slug}_{addon_id}"


def project_audio_dir(addon_id: int, slug: str) -> Path:
    return project_dir(addon_id, slug) / "audio"


def project_build_dir(addon_id: int, slug: str) -> Path:
    """加工済み .ogg（パックへ入れるのと同じもの）の置き場。

    `audio/` が「加工なしの保管ファイル」なのに対し、こちらは音量・正規化・
    モノラル化・区間・フェードまで掛け終わったもの。差分再生成はここを使い回して
    「編集していない曲は ffmpeg を通さない」を実現する。
    中身は再現できるので、消えても作り直されるだけ。
    """
    return project_dir(addon_id, slug) / "build"


def preview_dir() -> Path:
    """試聴用に作り直した .ogg の置き場所。使い捨てなので消えても困らない。"""
    return data_dir() / "preview"


def wavecache_dir() -> Path:
    """波形 PNG のキャッシュ。使い捨てなので消えても困らない。"""
    return data_dir() / "wavecache"


def editor_temp_dir() -> Path:
    """音源エディタが再生用に切り出す WAV の置き場所。"""
    return data_dir() / "editor"


def ensure_data_dirs() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    projects_dir().mkdir(parents=True, exist_ok=True)


def default_output_dir() -> Path:
    """既定の出力先。デスクトップが無ければホーム直下。"""
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        return desktop / "BGMアドオン出力"
    return Path.home() / "BGMアドオン出力"
