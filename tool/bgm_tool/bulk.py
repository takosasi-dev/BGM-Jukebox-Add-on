# -*- coding: utf-8 -*-
"""曲の一括追加。

50 曲をダイアログで 1 曲ずつ入れるのは現実的ではないので、
複数選択とドラッグ&ドロップの両方からここを呼ぶ。GUI から切り離してあるのは、
上限・非対応形式・壊れたファイルの扱いをテストで固定したいため。
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from . import audio, builder
from .limits import SUPPORTED_AUDIO_EXTENSIONS, LimitError
from .models import Song


def add_songs(
    db,
    addon,
    category_id: int,
    paths: Sequence[Path],
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[List[Song], List[str]]:
    """複数の音声ファイルをまとめて登録する。

    表示名はファイル名から取る（あとから編集できる）。ループと音量は既定値。
    1 件ずつ独立して扱い、駄目だったものは警告に積んで次へ進む（FR-8 と同じ方針）。
    ただし曲数の上限に達した場合は、それ以降も必ず失敗するのでそこで止める。

    @returns (登録できた曲, 警告)
    """
    added: List[Song] = []
    warnings: List[str] = []
    total = len(paths)

    for index, raw_path in enumerate(paths):
        path = Path(raw_path)
        if progress:
            progress(index + 1, total, path.name)

        if path.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
            warnings.append(f"{path.name}: 対応していない形式です（mp3 / wav / ogg / flac）")
            continue
        if not path.is_file():
            warnings.append(f"{path.name}: ファイルが見つかりません")
            continue

        try:
            duration = audio.probe_duration(path)
        except audio.AudioError as err:
            warnings.append(f"{path.name}: {err}")
            continue

        try:
            song = db.add_song(
                category_id=category_id,
                display_name=path.stem,
                source_file_path=str(path),
                duration_seconds=duration,
            )
        except LimitError as err:
            warnings.append(f"{err} 残り {total - index} 件は追加していません。")
            break
        except ValueError as err:
            warnings.append(f"{path.name}: {err}")
            continue

        try:
            actual = builder.import_song_audio(db.load_addon(addon.id), song.slug, path)
        except (audio.AudioError, OSError) as err:
            db.delete_song(song.id)
            warnings.append(f"{path.name}: {err}")
            continue

        db.conn.execute(
            "UPDATE songs SET duration_seconds = ? WHERE id = ?", (actual, song.id)
        )
        db.conn.commit()
        added.append(db.get_song(song.id))

    return added, warnings


def scan_folder(folder: Path) -> List[Tuple[str, List[Path]]]:
    """フォルダを見て「カテゴリ名 -> 音声ファイル」に振り分ける。

    **サブフォルダをカテゴリと見なす。** 素材は普通
    `BGM/戦闘/`, `BGM/街/` のように分けて置いてあるので、その形をそのまま使う。
    直下に置かれたファイルは、フォルダ自身の名前のカテゴリにまとめる。

    孫より深いフォルダは、直上のサブフォルダにまとめる（階層をそのまま
    持ち込むと、カテゴリ数の上限にすぐ当たるため）。

    @returns [(カテゴリ名, [ファイル, ...]), ...]。名前順。中身が無いものは含めない。
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"フォルダがありません: {folder}")

    groups: dict = {}

    def collect(target: Path) -> List[Path]:
        found = []
        for path in sorted(target.rglob("*")):
            if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
                found.append(path)
        return found

    loose = sorted(
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
    )
    if loose:
        groups[folder.name] = list(loose)

    for child in sorted(folder.iterdir()):
        if not child.is_dir():
            continue
        found = collect(child)
        if found:
            groups.setdefault(child.name, []).extend(found)

    return [(name, groups[name]) for name in sorted(groups)]


def scan_folder_files(folder: Path, recursive: bool = True) -> List[Path]:
    """フォルダの中の音声ファイルをそのまま列挙する（`scan_folder` と違いカテゴリ分けしない）。

    チェックリスト式の取り込み画面で使う。名前順。
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"フォルダがありません: {folder}")

    pattern = folder.rglob("*") if recursive else folder.glob("*")
    return sorted(
        path
        for path in pattern
        if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
    )


def existing_source_paths(addon) -> set:
    """登録済みの曲が指す元ファイルのパス（比較用に正規化・小文字化したもの）。

    「このフォルダの中で、もう追加済みなのはどれか」を照合するために使う。
    """
    return {
        str(Path(song.source_file_path).resolve()).lower()
        for category in addon.categories
        for song in category.songs
    }


def add_folder(
    db,
    addon,
    folder: Path,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[int, int, List[str]]:
    """フォルダを丸ごと取り込む。サブフォルダごとにカテゴリを作る。

    既に同じ名前のカテゴリがあれば、そこへ足す（作り直さない）。
    1 つのカテゴリで上限に当たっても、**残りのカテゴリは続ける**
    （そこで全部止めると、どこまで入ったのか分からなくなる）。

    @returns (作ったカテゴリ数, 入れた曲数, 警告)
    """
    groups = scan_folder(folder)
    if not groups:
        raise ValueError(
            "音声ファイルが見つかりません（mp3 / wav / ogg / flac）。\n"
            f"探した場所: {folder}"
        )

    total = sum(len(files) for _name, files in groups)
    done = 0
    created = 0
    added_songs = 0
    warnings: List[str] = []

    for name, files in groups:
        current = db.load_addon(addon.id)
        existing = next(
            (category for category in current.categories if category.name == name), None
        )
        if existing is not None:
            category_id = existing.id
        else:
            try:
                category_id = db.add_category(addon.id, name)
                created += 1
            except (LimitError, ValueError) as err:
                warnings.append(f"カテゴリ「{name}」を作れません: {err}")
                done += len(files)
                continue

        def report(index: int, _total: int, label: str, base=done) -> None:
            if progress:
                progress(base + index, total, f"{name} / {label}")

        songs, group_warnings = add_songs(db, addon, category_id, files, report)
        added_songs += len(songs)
        warnings.extend(f"[{name}] {line}" for line in group_warnings)
        done += len(files)

    return created, added_songs, warnings
