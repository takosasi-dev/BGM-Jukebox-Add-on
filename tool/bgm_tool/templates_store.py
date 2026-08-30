# -*- coding: utf-8 -*-
"""プロジェクトの雛形（テンプレート）。

**曲は入れない。** 入れるのは「毎回同じように組み直しているもの」だけ:

* カテゴリの構成（名前と並び）
* プロジェクト全体の音声設定（正規化・モノラル・音質・無音カット・音量の刻み）
* よく使うタグの候補

曲そのものを入れないのは、素材はプロジェクトごとに違うから。
雛形に音源を抱えさせると、置き場所と容量の話が一気に増える
（`audio/` の保管ファイルと二重に持つことになる）。

**アプリ側に持つ**（`settings.json` と同じ `%LOCALAPPDATA%` 配下）。
「うちはいつもこの構成」はプロジェクトを跨いで持ち越したいもの。

名前は `bgm_tool/templates/`（アドオン本体の写し）と紛らわしいので、
モジュール名を `templates_store` にしてある。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from . import paths
from . import tags as tags_module
from .limits import MAX_CATEGORIES
from .models import Addon

#: 保存できる雛形の数。これ以上並べると選ぶほうが手間になる（EQ プリセットと同じ理由）。
MAX_TEMPLATES = 20

#: ファイル名に使えない文字。雛形の名前をそのままファイル名にはしない
#: （日本語の名前を付けたいので、実体は連番 + JSON の中に名前を持つ）。
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def templates_dir() -> Path:
    return paths.data_dir() / "project_templates"


@dataclass
class ProjectTemplate:
    name: str
    categories: Tuple[str, ...] = ()
    #: 音声設定。`Addon` のフィールド名に合わせてある（そのまま渡せるように）。
    normalize_loudness: bool = False
    mono: bool = True
    audio_quality: str = "standard"
    trim_silence: bool = False
    volume_step: str = "fine"
    #: よく使うタグの候補（曲には付けない。入力の補助に使う）。
    tags: Tuple[str, ...] = ()
    created_at: str = ""
    #: 読み込み元（保存済みのものだけ）。
    path: Optional[Path] = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "name": self.name,
                "categories": list(self.categories),
                "normalize_loudness": self.normalize_loudness,
                "mono": self.mono,
                "audio_quality": self.audio_quality,
                "trim_silence": self.trim_silence,
                "volume_step": self.volume_step,
                "tags": list(self.tags),
                "created_at": self.created_at or datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=1,
        )

    @staticmethod
    def from_dict(raw: dict, path: Optional[Path] = None) -> "ProjectTemplate":
        """壊れた値でも落ちない。読めない項目は既定に倒す。"""
        if not isinstance(raw, dict):
            raw = {}
        # **並びかどうかを確かめてから回す。** 文字列を渡されると 1 文字ずつの
        # カテゴリになってしまう（"文字列" → 文 / 字 / 列）。
        raw_categories = raw.get("categories")
        if not isinstance(raw_categories, (list, tuple)):
            raw_categories = []
        categories = [
            str(name).strip() for name in raw_categories if str(name).strip()
        ][:MAX_CATEGORIES]
        raw_tags = raw.get("tags")
        if not isinstance(raw_tags, (list, tuple)):
            raw_tags = []
        return ProjectTemplate(
            name=str(raw.get("name") or "名前のない雛形").strip(),
            categories=tuple(categories),
            normalize_loudness=bool(raw.get("normalize_loudness", False)),
            mono=bool(raw.get("mono", True)),
            audio_quality=str(raw.get("audio_quality") or "standard"),
            trim_silence=bool(raw.get("trim_silence", False)),
            volume_step=str(raw.get("volume_step") or "fine"),
            tags=tags_module.parse(",".join(str(t) for t in raw_tags)),
            created_at=str(raw.get("created_at") or ""),
            path=path,
        )


def from_addon(addon: Addon, name: str, include_tags: bool = True) -> ProjectTemplate:
    """今のプロジェクトを雛形にする（曲は入れない）。"""
    songs = [song for category in addon.categories for song in category.songs]
    tags = tuple(tag for tag, _count in tags_module.collect(songs)) if include_tags else ()
    return ProjectTemplate(
        name=str(name or "").strip(),
        categories=tuple(category.name for category in addon.categories),
        normalize_loudness=bool(addon.normalize_loudness),
        mono=bool(addon.mono),
        audio_quality=addon.audio_quality,
        trim_silence=bool(addon.trim_silence),
        volume_step=addon.volume_step,
        tags=tags,
        created_at=datetime.now().isoformat(timespec="seconds"),
    )


def listing() -> List[ProjectTemplate]:
    """保存済みの雛形（名前順）。読めないものは黙って飛ばす。"""
    folder = templates_dir()
    if not folder.is_dir():
        return []
    items = []
    for path in sorted(folder.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items.append(ProjectTemplate.from_dict(raw, path=path))
    items.sort(key=lambda item: item.name)
    return items


def save(template: ProjectTemplate) -> Path:
    """名前を付けて保存する。**同じ名前は上書き**（増やさない）。"""
    name = (template.name or "").strip()
    if not name:
        raise ValueError("雛形の名前を入力してください。")

    existing = listing()
    for item in existing:
        if item.name == name and item.path is not None:
            item.path.write_text(template.to_json(), encoding="utf-8")
            return item.path

    if len(existing) >= MAX_TEMPLATES:
        raise ValueError(
            f"雛形は {MAX_TEMPLATES} 個までです。要らないものを削除してください。"
        )

    folder = templates_dir()
    folder.mkdir(parents=True, exist_ok=True)
    # 実体のファイル名は連番。名前は JSON の中に持つ（日本語の名前を許すため）。
    index = 1
    while (folder / f"template{index}.json").exists():
        index += 1
    path = folder / f"template{index}.json"
    path.write_text(template.to_json(), encoding="utf-8")
    return path


def delete(name: str) -> bool:
    for item in listing():
        if item.name == name and item.path is not None:
            try:
                item.path.unlink()
                return True
            except OSError:  # pragma: no cover - 掴まれている場合
                return False
    return False


@dataclass
class ApplyReport:
    created_categories: List[str] = field(default_factory=list)
    skipped_categories: List[str] = field(default_factory=list)
    applied_audio: bool = False


def apply(db, addon: Addon, template: ProjectTemplate) -> ApplyReport:
    """雛形をプロジェクトへ適用する。

    **既にあるカテゴリは作り直さない**（同じ名前のカテゴリが 2 つできると、
    どちらに曲を入れたか分からなくなる）。曲は一切触らない。
    """
    report = ApplyReport()
    existing = {category.name for category in addon.categories}
    for name in template.categories:
        if name in existing:
            report.skipped_categories.append(name)
            continue
        try:
            db.add_category(addon.id, name)
        except Exception:  # noqa: BLE001 - 上限に当たっても残りは続ける
            report.skipped_categories.append(name)
            continue
        report.created_categories.append(name)

    db.set_audio_options(
        addon.id,
        template.normalize_loudness,
        template.mono,
        audio_quality=template.audio_quality,
        trim_silence=template.trim_silence,
        volume_step=template.volume_step,
    )
    report.applied_audio = True
    return report
