# -*- coding: utf-8 -*-
"""出力済みの .mcaddon からプロジェクトを復元する。

プロジェクト DB を失うと、同じアドオンとして「更新」を出せなくなる
（UUID が分からないため新規アドオン扱いになり、Minecraft 側で別物になる）。
配布した .mcaddon さえ残っていれば、そこから UUID・バージョン・曲構成・音声を
まとめて取り戻せるようにしておく。

取り込んだ音声は「配布時点の音」そのものなので、曲ごとの音量はすでに
焼き込まれた状態になる（builder.build_catalog_dict の説明を参照）。
そのため取り込み後の volume は 1.0 から始まる。
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


class ImportError_(Exception):
    """.mcaddon を読み取れなかった。メッセージはそのままダイアログに出す。"""


@dataclass
class ImportedSong:
    slug: str
    display_name: str
    sound_event_id: str
    duration_seconds: float
    loop: bool
    volume: float
    audio_member: Optional[str]  # zip 内のパス。音声が見つからなければ None


@dataclass
class ImportedCategory:
    slug: str
    name: str
    songs: List[ImportedSong] = field(default_factory=list)


@dataclass
class ImportedAddon:
    name: str
    version: tuple
    bp_header_uuid: str
    bp_module_uuid: str
    bp_script_uuid: str
    rp_header_uuid: str
    rp_module_uuid: str
    categories: List[ImportedCategory] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def song_count(self) -> int:
        return sum(len(c.songs) for c in self.categories)


def _read_json(archive: zipfile.ZipFile, member: str) -> dict:
    try:
        return json.loads(archive.read(member).decode("utf-8"))
    except KeyError:
        raise ImportError_(f"{member} が入っていません。") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as err:
        raise ImportError_(f"{member} を読み取れません（{err}）。") from None


def _find_manifests(archive: zipfile.ZipFile) -> Dict[str, str]:
    """BP / RP の manifest.json の位置を、フォルダ名ではなく中身から判定する。"""
    found = {}
    for member in archive.namelist():
        if not member.endswith("manifest.json") or member.count("/") != 1:
            continue
        manifest = _read_json(archive, member)
        types = {m.get("type") for m in manifest.get("modules", [])}
        if "script" in types or "data" in types:
            found["bp"] = member
        elif "resources" in types:
            found["rp"] = member
    return found


def _module_uuid(manifest: dict, module_type: str) -> Optional[str]:
    for module in manifest.get("modules", []):
        if module.get("type") == module_type:
            return module.get("uuid")
    return None


def _pack_name(archive: zipfile.ZipFile, bp_root: str) -> Optional[str]:
    """lang の pack.name から「BP vX.Y.Z」を取り除いてアドオン名を推測する。"""
    for lang in ("ja_JP", "en_US"):
        member = f"{bp_root}texts/{lang}.lang"
        try:
            text = archive.read(member).decode("utf-8")
        except KeyError:
            continue
        for line in text.splitlines():
            if not line.startswith("pack.name="):
                continue
            value = line.split("=", 1)[1].strip()
            for suffix in (" BP v", " RP v"):
                if suffix in value:
                    value = value.split(suffix)[0]
                    break
            if value:
                return value
    return None


def read_mcaddon(path: Path) -> ImportedAddon:
    """.mcaddon を読み、復元に必要な情報を取り出す。ファイルは書き換えない。"""
    path = Path(path)
    if not path.is_file():
        raise ImportError_(f"ファイルが見つかりません: {path}")

    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as err:
        raise ImportError_(f".mcaddon として開けません: {path.name}（{err}）") from None

    with archive:
        manifests = _find_manifests(archive)
        if "bp" not in manifests or "rp" not in manifests:
            raise ImportError_(
                "ビヘイビアパックとリソースパックの両方が入った .mcaddon が必要です。"
            )

        bp_root = manifests["bp"][: -len("manifest.json")]
        rp_root = manifests["rp"][: -len("manifest.json")]
        bp = _read_json(archive, manifests["bp"])
        rp = _read_json(archive, manifests["rp"])

        version = tuple(bp.get("header", {}).get("version", [1, 0, 0]))
        if len(version) != 3:
            version = (1, 0, 0)

        bp_script_uuid = _module_uuid(bp, "script")
        bp_module_uuid = _module_uuid(bp, "data")
        rp_module_uuid = _module_uuid(rp, "resources")
        if not (bp.get("header", {}).get("uuid") and rp.get("header", {}).get("uuid")):
            raise ImportError_("manifest.json に header.uuid がありません。")

        imported = ImportedAddon(
            name=_pack_name(archive, bp_root) or path.stem,
            version=version,
            bp_header_uuid=bp["header"]["uuid"],
            bp_module_uuid=bp_module_uuid or bp["header"]["uuid"],
            bp_script_uuid=bp_script_uuid or bp["header"]["uuid"],
            rp_header_uuid=rp["header"]["uuid"],
            rp_module_uuid=rp_module_uuid or rp["header"]["uuid"],
        )

        try:
            catalog = _read_json(archive, f"{bp_root}data/bgm_catalog.json")
        except ImportError_:
            imported.warnings.append(
                "bgm_catalog.json が入っていないため、曲の構成は復元できませんでした。"
                "UUID とバージョンだけ取り込みます。"
            )
            return imported

        members = set(archive.namelist())
        for raw_category in catalog.get("categories", []):
            category = ImportedCategory(
                slug=str(raw_category.get("id") or "category"),
                name=str(raw_category.get("display_name") or raw_category.get("id") or "カテゴリ"),
            )
            for raw_song in raw_category.get("songs", []):
                slug = str(raw_song.get("id") or "")
                if not slug:
                    imported.warnings.append("id の無い曲が入っていたので飛ばしました。")
                    continue
                member = f"{rp_root}sounds/bgm/{slug}.ogg"
                if member not in members:
                    member = None
                    imported.warnings.append(
                        f"「{raw_song.get('display_name', slug)}」の音声が入っていません。"
                        "曲の情報だけ取り込みます。"
                    )
                category.songs.append(
                    ImportedSong(
                        slug=slug,
                        display_name=str(raw_song.get("display_name") or slug),
                        sound_event_id=str(raw_song.get("sound_event") or f"bgmjb.{slug}"),
                        duration_seconds=float(raw_song.get("duration_seconds") or 0),
                        loop=bool(raw_song.get("loop")),
                        volume=float(raw_song.get("volume", 1.0)),
                        audio_member=member,
                    )
                )
            imported.categories.append(category)

    return imported


def extract_audio(path: Path, imported: ImportedAddon, destination: Path) -> int:
    """取り込んだ曲の .ogg をプロジェクトフォルダへ取り出す。取り出せた数を返す。"""
    destination.mkdir(parents=True, exist_ok=True)
    extracted = 0
    with zipfile.ZipFile(path) as archive:
        for category in imported.categories:
            for song in category.songs:
                if not song.audio_member:
                    continue
                target = destination / f"{song.slug}.ogg"
                target.write_bytes(archive.read(song.audio_member))
                extracted += 1
    return extracted
