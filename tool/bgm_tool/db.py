# -*- coding: utf-8 -*-
"""SQLite によるプロジェクト永続化（7-3）。

スキーマは仕様書 6.1 の表に準拠する。表に無い列を 3 つ足してある:

* `addons.bp_script_uuid`
    BP にはデータモジュールとスクリプトモジュールの 2 つがあり、
    スクリプト側の UUID も固定しないと更新のたびに別モジュール扱いになる。
* `categories.slug` / `songs.slug`
    生成物の `bgm_catalog.json` に書く id。FR-10 の「曲の id は初回登録時に確定し、
    以降の編集では変更しない」を守るには、表示名とは別に保存しておく必要がある。
* `addons.generated`
    一度も生成していないアドオンは 1.0.0 のまま出し、2 回目以降だけ patch を
    +1 する（7-2 / AC-2）ための判定に使う。
"""

from __future__ import annotations

import functools
import dataclasses
import json
import re
import shutil
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional

from .effects import Effects
from .equalizer import Equalizer
from .limits import LimitError, check_can_add_category, check_can_add_song
from .models import Addon, Category, Song
from .slug import category_slug, song_slug
from . import paths
from . import tags as tags_module

#: スナップショットの置き場（DB と同じフォルダの下）。
BACKUP_DIR_NAME = "backups"

#: ファイル名に使う日時の形。**マイクロ秒まで入れる**（`backup` の説明を参照）。
#: 文字列のまま並べ替えれば時刻順になる形にしてある。
BACKUP_STAMP_FORMAT = "%Y%m%d-%H%M%S-%f"

#: 残す世代の数。
#:
#: **1 世代では足りない。** 消したことに数日後に気づくこともあり、
#: 気づくまでに何度か生成すれば 1 世代しかない控えは上書きされている。
#: DB は曲数 50 でも数百 KB なので、20 世代持っても数 MB にしかならない。
BACKUP_KEEP = 20


def _natural_key(text: str):
    """「曲2」が「曲10」より前に来る並べ方の鍵。

    素直に文字列で並べると 曲1, 曲10, 曲2 になり、
    **並べ替えたのに直っていない**ように見える。
    """
    parts = re.split(r"(\d+)", text or "")
    return [(1, int(part)) if part.isdigit() else (0, part.lower()) for part in parts]


def _prune_backups(directory: Path) -> None:
    """古いスナップショットを捨てる。新しいものから `BACKUP_KEEP` 個残す。"""
    try:
        files = sorted(
            (path for path in directory.glob("*.db") if path.is_file()),
            key=lambda path: path.name,
            reverse=True,
        )
    except OSError:
        return
    for path in files[BACKUP_KEEP:]:
        try:
            path.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class BackupEntry:
    """1 つのスナップショット。"""

    path: Path
    taken_at: datetime
    label: str
    size: int

    @property
    def reason(self) -> str:
        """何をする前に取ったものか。"""
        return {
            "generate": "生成の前",
            "delete-category": "カテゴリを消す前",
            "delete-song": "曲を消す前",
            "delete-addon": "プロジェクトを消す前",
            "restore": "復元の前",
            "manual": "手動",
        }.get(self.label, self.label)


def list_backups(db_path: Path) -> List[BackupEntry]:
    """新しい順にスナップショットを返す。"""
    directory = Path(db_path).parent / BACKUP_DIR_NAME
    entries = []
    if not directory.is_dir():
        return entries
    for path in directory.glob("*.db"):
        name = path.stem
        stamp, _, label = name.partition("_")
        try:
            taken_at = datetime.strptime(stamp, BACKUP_STAMP_FORMAT)
        except ValueError:
            # 秒までしか持っていなかった頃の控えも読めるようにしておく。
            try:
                taken_at = datetime.strptime(stamp, "%Y%m%d-%H%M%S")
            except ValueError:
                continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        entries.append(BackupEntry(path, taken_at, label or "backup", size))
    entries.sort(key=lambda entry: entry.taken_at, reverse=True)
    return entries


def restore_backup(db_path: Path, backup: Path) -> None:
    """スナップショットで DB を置き換える。**呼ぶ前に接続を閉じておくこと。**

    中身が本当に読める DB かを先に確かめる。壊れたファイルで上書きすると、
    元の DB ごと失って取り返しがつかない。
    """
    db_path = Path(db_path)
    backup = Path(backup)
    if not backup.is_file():
        raise FileNotFoundError(f"控えが見つかりません: {backup}")

    # 開けること・中身があることを確かめてから触る。
    probe = sqlite3.connect(str(backup))
    try:
        names = {
            row[0]
            for row in probe.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        probe.close()
    for required in ("addons", "categories", "songs"):
        if required not in names:
            raise ValueError(f"この控えは読めません（{required} がありません）: {backup.name}")

    shutil.copyfile(backup, db_path)


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS addons (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    slug            TEXT    NOT NULL,
    bp_header_uuid  TEXT    NOT NULL,
    bp_module_uuid  TEXT    NOT NULL,
    bp_script_uuid  TEXT    NOT NULL,
    rp_header_uuid  TEXT    NOT NULL,
    rp_module_uuid  TEXT    NOT NULL,
    version_major   INTEGER NOT NULL DEFAULT 1,
    version_minor   INTEGER NOT NULL DEFAULT 0,
    version_patch   INTEGER NOT NULL DEFAULT 0,
    generated       INTEGER NOT NULL DEFAULT 0,
    normalize_loudness INTEGER NOT NULL DEFAULT 0,
    -- 既定 ON。Minecraft は距離減衰と定位をモノラル音源にしか適用せず、
    -- ステレオのままだとジュークボックス型が「どこでも同じ音量」になってしまう
    -- （仕様書 6-1 / AC-3 の距離減衰が成立しない）。
    mono            INTEGER NOT NULL DEFAULT 1,
    pending_bump    TEXT    NOT NULL DEFAULT 'patch',
    -- 音質。マルチプレイではパックの配信待ちで音が鳴らないことがあるので、
    -- 配る相手が多い場合に軽くできるようにしてある。
    audio_quality   TEXT    NOT NULL DEFAULT 'standard',
    -- 前後の無音を切る。既定 OFF（曲の長さが変わる唯一の加工なので、
    -- 意図せず掛かると「ループの繋ぎ目がずれた」形で出る）。
    trim_silence    INTEGER NOT NULL DEFAULT 0,
    -- ゲーム内の音量の刻み。細かくするほど sound_definitions.json が太る
    -- （曲数 × 2 モード × 段階数）。実機で重ければ粗くできるようにしてある。
    volume_step     TEXT    NOT NULL DEFAULT 'fine',
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    addon_id    INTEGER NOT NULL REFERENCES addons(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    slug        TEXT    NOT NULL,
    sort_order  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS songs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id      INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    display_name     TEXT    NOT NULL,
    source_file_path TEXT    NOT NULL,
    slug             TEXT    NOT NULL,
    sound_event_id   TEXT    NOT NULL,
    duration_seconds REAL    NOT NULL DEFAULT 0,
    loop             INTEGER NOT NULL DEFAULT 0,
    volume           REAL    NOT NULL DEFAULT 1.0,
    sort_order       INTEGER NOT NULL,
    -- 音源エディタの編集内容（非破壊。保管ファイルは加工なしのまま）。
    -- edit_end だけ NULL 可にしてある。「最後まで」を 0 で表すと長さ 0 と
    -- 区別が付かないため。
    edit_start       REAL    NOT NULL DEFAULT 0,
    edit_end         REAL,
    fade_in          REAL    NOT NULL DEFAULT 0,
    fade_out         REAL    NOT NULL DEFAULT 0,
    -- 元ファイルが外で差し替えられたかを判断するための控え。
    source_mtime     REAL,
    source_size      INTEGER,
    -- 差分再生成用。加工済み .ogg を作ったときの条件のハッシュと、その実尺。
    build_key        TEXT    NOT NULL DEFAULT '',
    build_duration   REAL,
    -- 統合ラウドネス（LUFS）と、測ったときの保管ファイルの姿。
    -- 測るのに曲を丸ごと復号するので、変わっていなければ測り直さない。
    loudness_lufs    REAL,
    loudness_key     TEXT    NOT NULL DEFAULT '',
    -- イコライザ（JSON）。区間やフェードと同じく非破壊で、生成のたびに掛け直す。
    eq_settings      TEXT    NOT NULL DEFAULT '',
    -- 途中から取り除く区間（JSON の [[開始, 終了], ...]）。残りは繋ぎ合わせる。
    cuts             TEXT    NOT NULL DEFAULT '',
    -- エフェクト（残響・音圧・速さ・高さ）の JSON。これも非破壊。
    fx_settings      TEXT    NOT NULL DEFAULT '',
    -- 曲を絞り込むためのタグ。カンマ区切りで持つ（正規化した別表にはしない。
    -- 50曲規模で結合を増やすより、1列に入れて Python 側で絞るほうが読みやすい）。
    tags             TEXT    NOT NULL DEFAULT '',
    -- イントロの終わり（秒）。イントロ = [edit_start, intro_end)、
    -- 本体 = [intro_end, edit_end)。**NULL はイントロ無し**（edit_end と同じ理由で
    -- NULL 可。0 で表すと「0 秒で終わるイントロ」と区別が付かない）。
    intro_end        REAL,
    -- 歌詞。打ち込んだ LRC の文字列をそのまま持つ（カタログへ出すときだけ秒と行に直す）。
    lyrics           TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_categories_addon ON categories(addon_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_songs_category ON songs(category_id, sort_order);
"""

#: サウンドイベント名の名前空間。アドオン本体の namespace と揃える。
SOUND_NAMESPACE = "bgmjb"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def source_stat(path) -> tuple:
    """元ファイルの (更新時刻, サイズ)。無ければ (None, None)。

    取り込み直しの判定に使う。ハッシュを取らないのは、数十 MB のファイルを
    曲数ぶん読み直すのが「確認ボタンを押しただけ」の代償として重すぎるため。
    mtime とサイズの両方が一致していれば、実用上は同じ中身と見なしてよい。
    """
    try:
        stat = Path(path).stat()
    except OSError:
        return (None, None)
    return (float(stat.st_mtime), int(stat.st_size))


def _song_from_row(row: sqlite3.Row) -> Song:
    """songs の 1 行を Song にする。

    列を足したときにここだけ直せば済むよう、読み出しは 1 箇所にまとめてある
    （以前は load_addon と get_song に同じ組み立てが 2 つあった）。
    """
    return Song(
        id=row["id"],
        category_id=row["category_id"],
        display_name=row["display_name"],
        source_file_path=row["source_file_path"],
        slug=row["slug"],
        sound_event_id=row["sound_event_id"],
        duration_seconds=row["duration_seconds"],
        loop=bool(row["loop"]),
        volume=row["volume"],
        sort_order=row["sort_order"],
        edit_start=row["edit_start"] or 0.0,
        edit_end=row["edit_end"],
        fade_in=row["fade_in"] or 0.0,
        fade_out=row["fade_out"] or 0.0,
        source_mtime=row["source_mtime"],
        source_size=row["source_size"],
        build_key=row["build_key"] or "",
        build_duration=row["build_duration"],
        loudness_lufs=row["loudness_lufs"],
        loudness_key=row["loudness_key"] or "",
        equalizer=Equalizer.from_json(row["eq_settings"]),
        effects=Effects.from_json(_column(row, "fx_settings")),
        cuts=parse_cuts(row["cuts"]),
        tags=tags_module.parse(_column(row, "tags")),
        intro_end=_column(row, "intro_end", None),
        lyrics=_column(row, "lyrics", ""),
    )


def _column(row: sqlite3.Row, name: str, default=""):
    """列が無くても落ちない読み出し。

    `sqlite3.Row` は知らない名前を渡すと `IndexError` を投げる。移行で足した列は
    普通なら必ずあるが、**古い DB を読み取り専用で開いた**ような場合に
    ここで落とすと、曲の一覧すら出せなくなる。
    """
    try:
        value = row[name]
    except (IndexError, KeyError):
        return default
    return default if value is None else value


def parse_cuts(text) -> tuple:
    """カット区間の JSON を読む。壊れていれば「カット無し」に倒す。

    ここで例外を投げると、値が 1 つ壊れただけでプロジェクトが開けなくなる。
    """
    if not text:
        return ()
    try:
        raw = json.loads(text)
        if not isinstance(raw, list):
            return ()
        ranges = []
        for item in raw:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            begin, finish = float(item[0]), float(item[1])
            if finish - begin > 1e-6:
                ranges.append((round(begin, 3), round(finish, 3)))
        return tuple(sorted(ranges))
    except (TypeError, ValueError, json.JSONDecodeError):
        return ()


def dump_cuts(cuts) -> str:
    ranges = [
        [round(float(a), 3), round(float(b), 3)]
        for a, b in (cuts or ())
        if float(b) - float(a) > 1e-6
    ]
    return json.dumps(sorted(ranges)) if ranges else ""


def synchronized(method):
    """DB 操作を 1 本のロックで直列化する。

    生成と一括追加はワーカースレッドで走らせているので、接続を作ったスレッド以外
    からも触られる。sqlite3 は既定でそれを拒否し
    「SQLite objects created in a thread can only be used in that same thread」で
    落ちる（2026-08-02 に生成の最終段で発生し、.mcaddon は出来ているのに
    バージョンの記録だけが失われていた）。
    `check_same_thread=False` でその検査を外し、代わりにここで直列化する。
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connect()

    def _connect(self) -> None:
        # スレッドを跨ぐアクセスは synchronized で直列化する（上の説明を参照）。
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def reopen(self) -> None:
        """接続を張り直す。ファイルを差し替えたあとに呼ぶ。

        **この `Database` を持っている側を作り直させない**ための仕組み。
        画面のあちこちが同じ物を握っているので、新しいオブジェクトに
        差し替えると持ち替え忘れが必ず出る。
        """
        with self._lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self._connect()

    def restore(self, backup: Path) -> None:
        """控えで今の DB を置き換えて開き直す。

        **置き換える前に、今の状態も控えに取る。** 戻したあとで
        「やっぱり戻す前がよかった」となったときに帰れなくなるため。
        """
        with self._lock:
            self.backup("restore")
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            try:
                restore_backup(self.path, backup)
            finally:
                # 失敗しても接続は必ず戻す（開けない画面が残らないように）。
                self._connect()

    def _migrate(self) -> None:
        """既に作られている DB に、後から足した列を追加する。"""
        existing = {row["name"] for row in self.conn.execute("PRAGMA table_info(addons)")}
        for column, ddl in (
            ("normalize_loudness", "INTEGER NOT NULL DEFAULT 0"),
            ("mono", "INTEGER NOT NULL DEFAULT 1"),
            ("pending_bump", "TEXT NOT NULL DEFAULT 'patch'"),
            ("audio_quality", "TEXT NOT NULL DEFAULT 'standard'"),
            ("trim_silence", "INTEGER NOT NULL DEFAULT 0"),
            ("volume_step", "TEXT NOT NULL DEFAULT 'fine'"),
        ):
            if column not in existing:
                self.conn.execute(f"ALTER TABLE addons ADD COLUMN {column} {ddl}")

        # 音源エディタと差分再生成のぶん。`edit_end` は NULL 可のままにする
        # （NULL =「最後まで」で、0 とは意味が違う）。
        existing_songs = {row["name"] for row in self.conn.execute("PRAGMA table_info(songs)")}
        for column, ddl in (
            ("edit_start", "REAL NOT NULL DEFAULT 0"),
            ("edit_end", "REAL"),
            ("fade_in", "REAL NOT NULL DEFAULT 0"),
            ("fade_out", "REAL NOT NULL DEFAULT 0"),
            ("source_mtime", "REAL"),
            ("source_size", "INTEGER"),
            ("build_key", "TEXT NOT NULL DEFAULT ''"),
            ("build_duration", "REAL"),
            ("loudness_lufs", "REAL"),
            ("loudness_key", "TEXT NOT NULL DEFAULT ''"),
            ("eq_settings", "TEXT NOT NULL DEFAULT ''"),
            ("cuts", "TEXT NOT NULL DEFAULT ''"),
            ("fx_settings", "TEXT NOT NULL DEFAULT ''"),
            ("tags", "TEXT NOT NULL DEFAULT ''"),
            # イントロ→ループと歌詞。`intro_end` は NULL 可のまま
            # （`edit_end` と同じで、NULL =「イントロ無し」）。
            ("intro_end", "REAL"),
            ("lyrics", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in existing_songs:
                self.conn.execute(f"ALTER TABLE songs ADD COLUMN {column} {ddl}")

    def backup(self, label: str = "generate") -> Optional[Path]:
        """DB のスナップショットを残す。**複数世代を保つ。**

        カテゴリを誤って消すと中の曲ごと消えるので、危ない操作の前と
        生成のたびに「動く状態」を取っておく。失敗しても操作は止めない。

        **1 世代では足りない。** 消したことに数日後に気づくこともあるし、
        気づいてから何度か生成すれば 1 世代しかない控えは上書きされてしまう。
        `BACKUP_KEEP` 世代を日時付きで残し、古いものから捨てる。

        `projects.db.bak`（旧来の 1 世代）も引き続き更新する。
        既に手順を知っている人の手元を壊さないため。
        """
        # **マイクロ秒まで入れる。** 秒までだと、同じ秒に 2 つ取ったときに
        # 同じ名前になって**前のものを上書きしてしまう**。実際これで、
        # 「戻す → やっぱり戻す前へ」としたときに戻す直前の控えが消え、
        # 別の状態が復元された（テストで捕まえた）。
        stamp = datetime.now().strftime(BACKUP_STAMP_FORMAT)
        safe_label = re.sub(r"[^0-9a-zA-Z_-]+", "", label) or "backup"
        directory = self.path.parent / BACKUP_DIR_NAME
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            directory = None

        target = self.path.with_suffix(self.path.suffix + ".bak")
        try:
            self._write_snapshot(target)
        except (sqlite3.Error, OSError):
            target = None

        if directory is not None:
            history = directory / f"{stamp}_{safe_label}.db"
            try:
                self._write_snapshot(history)
                _prune_backups(directory)
                return history
            except (sqlite3.Error, OSError):
                pass
        return target

    def _write_snapshot(self, target: Path) -> None:
        """`target` へ今の DB を丸ごと書き出す。

        **接続は必ず閉じる。** `with sqlite3.connect(...)` はコミットするだけで
        閉じてくれない。開いたままだと Windows ではそのファイルを消せず、
        **古い控えの削除が黙って失敗し続ける**（世代が無限に増える）。
        ハンドルも漏れる。テストで捕まえた。
        """
        destination = sqlite3.connect(str(target))
        try:
            self.conn.backup(destination)
        finally:
            destination.close()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- アドオン ----------------------------------------------------------

    def list_addons(self) -> List[sqlite3.Row]:
        """FR-1: 「既存プロジェクトを開く」の一覧。更新の新しい順。"""
        return self.conn.execute(
            """
            SELECT a.*,
                   (SELECT COUNT(*) FROM categories c WHERE c.addon_id = a.id) AS category_count,
                   (SELECT COUNT(*) FROM songs s
                      JOIN categories c ON c.id = s.category_id
                     WHERE c.addon_id = a.id) AS song_count
              FROM addons a
             ORDER BY a.updated_at DESC, a.id DESC
            """
        ).fetchall()

    def addons_named(self, name: str) -> List[sqlite3.Row]:
        """FR-2: 同名の既存プロジェクトがあるかどうかの確認だけに使う。

        7-1 のとおり、ここで見つかっても自動で既存プロジェクト扱いにはしない。
        警告を出してユーザーに選ばせるための材料でしかない。
        """
        return self.conn.execute(
            "SELECT * FROM addons WHERE name = ? ORDER BY id", (name,)
        ).fetchall()

    def create_addon(self, name: str) -> Addon:
        name = name.strip()
        if not name:
            raise ValueError("アドオン名を入力してください。")
        now = _now()
        taken = {row["slug"] for row in self.conn.execute("SELECT slug FROM addons")}
        from .slug import unique_slug

        slug = unique_slug(name, taken, fallback="bgm_addon")
        cursor = self.conn.execute(
            """
            INSERT INTO addons (name, slug, bp_header_uuid, bp_module_uuid, bp_script_uuid,
                                rp_header_uuid, rp_module_uuid,
                                version_major, version_minor, version_patch,
                                generated, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 0, 0, ?, ?)
            """,
            (
                name,
                slug,
                str(uuid.uuid4()),
                str(uuid.uuid4()),
                str(uuid.uuid4()),
                str(uuid.uuid4()),
                str(uuid.uuid4()),
                now,
                now,
            ),
        )
        self.conn.commit()
        return self.load_addon(cursor.lastrowid)

    def addon_by_bp_uuid(self, bp_header_uuid: str) -> Optional[sqlite3.Row]:
        """同じ UUID のプロジェクトが既にあるか。取り込みの二重登録を防ぐのに使う。"""
        return self.conn.execute(
            "SELECT * FROM addons WHERE bp_header_uuid = ?", (bp_header_uuid,)
        ).fetchone()

    def import_addon(self, imported) -> Addon:
        """.mcaddon から読み取った内容でプロジェクトを作る。

        UUID・バージョン・スラッグを**そのまま**使う。ここで採番し直すと
        取り込む意味が無くなる（Minecraft 側で別アドオンになってしまう）。
        `generated` を立てるので、次の生成は patch +1 から始まる。
        """
        from .slug import unique_slug

        now = _now()
        taken = {row["slug"] for row in self.conn.execute("SELECT slug FROM addons")}
        slug = unique_slug(imported.name, taken, fallback="bgm_addon")

        cursor = self.conn.execute(
            """
            INSERT INTO addons (name, slug, bp_header_uuid, bp_module_uuid, bp_script_uuid,
                                rp_header_uuid, rp_module_uuid,
                                version_major, version_minor, version_patch,
                                generated, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                imported.name,
                slug,
                imported.bp_header_uuid,
                imported.bp_module_uuid,
                imported.bp_script_uuid,
                imported.rp_header_uuid,
                imported.rp_module_uuid,
                imported.version[0],
                imported.version[1],
                imported.version[2],
                now,
                now,
            ),
        )
        addon_id = cursor.lastrowid

        for category_order, category in enumerate(imported.categories):
            category_id = self.conn.execute(
                "INSERT INTO categories (addon_id, name, slug, sort_order) VALUES (?, ?, ?, ?)",
                (addon_id, category.name, category.slug, category_order),
            ).lastrowid
            for song_order, song in enumerate(category.songs):
                self.conn.execute(
                    """
                    INSERT INTO songs (category_id, display_name, source_file_path, slug,
                                       sound_event_id, duration_seconds, loop, volume, sort_order)
                    VALUES (?, ?, '', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        category_id,
                        song.display_name,
                        song.slug,
                        song.sound_event_id,
                        song.duration_seconds,
                        1 if song.loop else 0,
                        song.volume,
                        song_order,
                    ),
                )
        self.conn.commit()
        return self.load_addon(addon_id)

    def load_addon(self, addon_id: int) -> Addon:
        row = self.conn.execute("SELECT * FROM addons WHERE id = ?", (addon_id,)).fetchone()
        if row is None:
            raise KeyError(f"アドオン id={addon_id} が見つかりません。")
        addon = Addon(
            id=row["id"],
            name=row["name"],
            slug=row["slug"],
            bp_header_uuid=row["bp_header_uuid"],
            bp_module_uuid=row["bp_module_uuid"],
            bp_script_uuid=row["bp_script_uuid"],
            rp_header_uuid=row["rp_header_uuid"],
            rp_module_uuid=row["rp_module_uuid"],
            version_major=row["version_major"],
            version_minor=row["version_minor"],
            version_patch=row["version_patch"],
            generated=bool(row["generated"]),
            normalize_loudness=bool(row["normalize_loudness"]),
            mono=bool(row["mono"]),
            pending_bump=row["pending_bump"],
            audio_quality=row["audio_quality"],
            trim_silence=bool(row["trim_silence"]),
            volume_step=row["volume_step"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
        for category_row in self.conn.execute(
            "SELECT * FROM categories WHERE addon_id = ? ORDER BY sort_order, id", (addon_id,)
        ):
            category = Category(
                id=category_row["id"],
                addon_id=addon_id,
                name=category_row["name"],
                slug=category_row["slug"],
                sort_order=category_row["sort_order"],
            )
            for song_row in self.conn.execute(
                "SELECT * FROM songs WHERE category_id = ? ORDER BY sort_order, id",
                (category.id,),
            ):
                category.songs.append(_song_from_row(song_row))
            addon.categories.append(category)
        return addon

    def touch(self, addon_id: int) -> None:
        self.conn.execute("UPDATE addons SET updated_at = ? WHERE id = ?", (_now(), addon_id))
        self.conn.commit()

    def rename_addon(self, addon_id: int, name: str) -> None:
        name = name.strip()
        if not name:
            raise ValueError("アドオン名を入力してください。")
        self.conn.execute(
            "UPDATE addons SET name = ?, updated_at = ? WHERE id = ?", (name, _now(), addon_id)
        )
        self.conn.commit()

    def delete_addon(self, addon_id: int) -> None:
        # 消す前に控えを取る。取れなくても操作は止めない。
        self.backup("delete-addon")
        self.conn.execute("DELETE FROM addons WHERE id = ?", (addon_id,))
        self.conn.commit()

    def set_audio_options(
        self,
        addon_id: int,
        normalize_loudness: bool,
        mono: bool,
        audio_quality: Optional[str] = None,
        trim_silence: Optional[bool] = None,
        volume_step: Optional[str] = None,
    ) -> None:
        """プロジェクト全体にかかる音声加工の設定。"""
        from .audio import QUALITY_BY_KEY
        from .builder import VOLUME_STEP_BY_KEY

        current = self.load_addon(addon_id)
        if audio_quality is None:
            audio_quality = current.audio_quality
        if audio_quality not in QUALITY_BY_KEY:
            raise ValueError(f"不正な音質です: {audio_quality}")
        if trim_silence is None:
            trim_silence = current.trim_silence
        if volume_step is None:
            volume_step = current.volume_step
        if volume_step not in VOLUME_STEP_BY_KEY:
            raise ValueError(f"不正な音量の刻みです: {volume_step}")
        self.conn.execute(
            """
            UPDATE addons
               SET normalize_loudness = ?, mono = ?, audio_quality = ?,
                   trim_silence = ?, volume_step = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                1 if normalize_loudness else 0,
                1 if mono else 0,
                audio_quality,
                1 if trim_silence else 0,
                volume_step,
                _now(),
                addon_id,
            ),
        )
        self.conn.commit()

    def record_generation(self, addon_id: int, version: tuple) -> None:
        """FR-6: 生成が完了したときだけバージョンを確定させる。

        次回の上げ幅は patch に戻す。major / minor は「今回だけ上げたい」ことが
        ほとんどで、指定しっぱなしで上がり続けるのは事故のもとなので。
        """
        self.conn.execute(
            """
            UPDATE addons
               SET version_major = ?, version_minor = ?, version_patch = ?,
                   generated = 1, pending_bump = 'patch', updated_at = ?
             WHERE id = ?
            """,
            (version[0], version[1], version[2], _now(), addon_id),
        )
        self.conn.commit()

    def set_pending_bump(self, addon_id: int, part: str) -> None:
        """次の生成でどこを上げるか（patch / minor / major）。

        7-2 は「毎回手入力させる」案を却下したが、上げ幅を選べないと
        区切りのいい版数を付けられない。既定は patch のままなので、
        普段どおり使うぶんには何も入力しなくてよい。
        """
        if part not in ("patch", "minor", "major"):
            raise ValueError(f"不正なバージョンの上げ幅です: {part}")
        self.conn.execute(
            "UPDATE addons SET pending_bump = ?, updated_at = ? WHERE id = ?",
            (part, _now(), addon_id),
        )
        self.conn.commit()

    # --- カテゴリ ----------------------------------------------------------

    def _category_slugs(self, addon_id: int) -> Iterable[str]:
        return [
            row["slug"]
            for row in self.conn.execute(
                "SELECT slug FROM categories WHERE addon_id = ?", (addon_id,)
            )
        ]

    def add_category(self, addon_id: int, name: str) -> int:
        name = name.strip()
        if not name:
            raise ValueError("カテゴリ名を入力してください。")
        count = self.conn.execute(
            "SELECT COUNT(*) FROM categories WHERE addon_id = ?", (addon_id,)
        ).fetchone()[0]
        check_can_add_category(count)  # FR-7
        slug = category_slug(name, self._category_slugs(addon_id))
        cursor = self.conn.execute(
            "INSERT INTO categories (addon_id, name, slug, sort_order) VALUES (?, ?, ?, ?)",
            (addon_id, name, slug, count),
        )
        self.touch(addon_id)
        return cursor.lastrowid

    def rename_category(self, category_id: int, name: str) -> None:
        name = name.strip()
        if not name:
            raise ValueError("カテゴリ名を入力してください。")
        # slug は据え置き（既存の .mcaddon と id が食い違わないようにする）
        self.conn.execute("UPDATE categories SET name = ? WHERE id = ?", (name, category_id))
        self.conn.commit()

    def delete_category(self, category_id: int) -> None:
        row = self.conn.execute(
            "SELECT addon_id FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if row is None:
            return
        # **カテゴリを消すと中の曲ごと消える。** 一番取り返しがつかない操作なので、
        # ここは必ず控えを取ってから。
        self.backup("delete-category")
        self.conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        self._renumber_categories(row["addon_id"])
        self.touch(row["addon_id"])

    def move_category(self, category_id: int, delta: int) -> None:
        row = self.conn.execute(
            "SELECT addon_id, sort_order FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if row is None:
            return
        siblings = self.conn.execute(
            "SELECT id FROM categories WHERE addon_id = ? ORDER BY sort_order, id",
            (row["addon_id"],),
        ).fetchall()
        self._reorder([r["id"] for r in siblings], category_id, delta, "categories")
        self.touch(row["addon_id"])

    def _renumber_categories(self, addon_id: int) -> None:
        rows = self.conn.execute(
            "SELECT id FROM categories WHERE addon_id = ? ORDER BY sort_order, id", (addon_id,)
        ).fetchall()
        for index, row in enumerate(rows):
            self.conn.execute(
                "UPDATE categories SET sort_order = ? WHERE id = ?", (index, row["id"])
            )
        self.conn.commit()

    # --- 曲 ----------------------------------------------------------------

    def _song_slugs(self, addon_id: int) -> Iterable[str]:
        return [
            row["slug"]
            for row in self.conn.execute(
                """
                SELECT s.slug FROM songs s
                  JOIN categories c ON c.id = s.category_id
                 WHERE c.addon_id = ?
                """,
                (addon_id,),
            )
        ]

    def _addon_id_of_category(self, category_id: int) -> int:
        row = self.conn.execute(
            "SELECT addon_id FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"カテゴリ id={category_id} が見つかりません。")
        return row["addon_id"]

    def _category_name(self, category_id: int) -> str:
        row = self.conn.execute(
            "SELECT name FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        return row["name"] if row else str(category_id)

    def song_count_in_category(self, category_id: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM songs WHERE category_id = ?", (category_id,)
        ).fetchone()[0]

    def add_song(
        self,
        category_id: int,
        display_name: str,
        source_file_path: str,
        duration_seconds: float,
        loop: bool = False,
        volume: float = 1.0,
    ) -> Song:
        display_name = display_name.strip()
        if not display_name:
            raise ValueError("曲の表示名を入力してください。")
        if not 0.0 <= volume <= 1.0:
            raise ValueError("音量は 0.0〜1.0 で指定してください。")

        addon_id = self._addon_id_of_category(category_id)
        count = self.song_count_in_category(category_id)
        check_can_add_song(count, self._category_name(category_id))  # FR-7

        slug = song_slug(display_name, Path(source_file_path).stem, self._song_slugs(addon_id))
        sound_event_id = f"{SOUND_NAMESPACE}.{slug}"
        mtime, size = source_stat(source_file_path)
        cursor = self.conn.execute(
            """
            INSERT INTO songs (category_id, display_name, source_file_path, slug,
                               sound_event_id, duration_seconds, loop, volume, sort_order,
                               source_mtime, source_size)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                category_id,
                display_name,
                str(source_file_path),
                slug,
                sound_event_id,
                float(duration_seconds),
                1 if loop else 0,
                float(volume),
                count,
                mtime,
                size,
            ),
        )
        self.touch(addon_id)
        return self.get_song(cursor.lastrowid)

    def get_song(self, song_id: int) -> Song:
        row = self.conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
        if row is None:
            raise KeyError(f"曲 id={song_id} が見つかりません。")
        return _song_from_row(row)

    def update_song(
        self,
        song_id: int,
        display_name: Optional[str] = None,
        category_id: Optional[int] = None,
        loop: Optional[bool] = None,
        volume: Optional[float] = None,
    ) -> None:
        """FR-10: 表示名・所属カテゴリ・ループ・音量を編集する。

        slug と sound_event_id は初回登録時のまま変更しない。これを変えてしまうと
        アドオン側の「前回の曲」記憶（本体 FR-12・5.3）が編集のたびに切れる。
        """
        song = self.get_song(song_id)
        current_addon = self._addon_id_of_category(song.category_id)

        if category_id is not None and category_id != song.category_id:
            target_addon = self._addon_id_of_category(category_id)
            if target_addon != current_addon:
                raise ValueError("別のアドオンのカテゴリへは移動できません。")
            # FR-7: 移動によって上限を超える操作も拒否する。
            check_can_add_song(
                self.song_count_in_category(category_id), self._category_name(category_id)
            )
            new_order = self.song_count_in_category(category_id)
            self.conn.execute(
                "UPDATE songs SET category_id = ?, sort_order = ? WHERE id = ?",
                (category_id, new_order, song_id),
            )
            self._renumber_songs(song.category_id)

        if display_name is not None:
            display_name = display_name.strip()
            if not display_name:
                raise ValueError("曲の表示名を入力してください。")
            self.conn.execute(
                "UPDATE songs SET display_name = ? WHERE id = ?", (display_name, song_id)
            )
        if loop is not None:
            self.conn.execute("UPDATE songs SET loop = ? WHERE id = ?", (1 if loop else 0, song_id))
        if volume is not None:
            if not 0.0 <= volume <= 1.0:
                raise ValueError("音量は 0.0〜1.0 で指定してください。")
            self.conn.execute("UPDATE songs SET volume = ? WHERE id = ?", (float(volume), song_id))

        self.touch(current_addon)

    def set_song_edit(
        self,
        song_id: int,
        edit_start: float = 0.0,
        edit_end: Optional[float] = None,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        volume: Optional[float] = None,
        cuts=None,
    ) -> None:
        """音源エディタの編集内容を保存する（非破壊。保管ファイルは触らない）。

        値の正当性はここで弾く。壊れた値のまま保存すると、次の生成で ffmpeg が
        黙って妙な長さのファイルを吐き、アドオン側では「ループの繋ぎ目がおかしい」
        という遠い形でしか気づけなくなる。
        """
        song = self.get_song(song_id)
        source_duration = float(song.duration_seconds)

        edit_start = float(edit_start or 0.0)
        fade_in = float(fade_in or 0.0)
        fade_out = float(fade_out or 0.0)
        if edit_end is not None:
            edit_end = float(edit_end)

        if edit_start < 0:
            raise ValueError("開始位置は 0 秒以上で指定してください。")
        if fade_in < 0 or fade_out < 0:
            raise ValueError("フェードの長さは 0 秒以上で指定してください。")
        if edit_end is not None:
            if edit_end <= edit_start:
                raise ValueError("終了位置は開始位置より後にしてください。")
            # 測定誤差ぶんは見逃す。ぴったり末尾を指したいことのほうが多い。
            if source_duration > 0 and edit_end > source_duration + 0.05:
                raise ValueError(
                    f"終了位置が曲の長さ（{source_duration:.2f} 秒）を超えています。"
                )
        elif source_duration > 0 and edit_start >= source_duration:
            raise ValueError("開始位置が曲の終わりを超えています。")

        # **速さを変えていればそのぶんを掛ける。** フェードは速さのフィルタの
        # あとに掛かるので、1.5 倍速の曲では使える長さも 1/1.5 になる。
        scale = song.effects.duration_scale() if song.effects is not None else 1.0
        length = ((edit_end if edit_end is not None else source_duration) - edit_start) * scale
        if length > 0 and fade_in + fade_out > length + 1e-6:
            raise ValueError(
                f"フェードの合計（{fade_in + fade_out:.2f} 秒）が"
                f"編集後の長さ（{length:.2f} 秒）を超えています。"
            )

        # 末尾ちょうどを指しているだけなら「最後まで」に畳む。
        # そのほうが元ファイルを差し替えたときに素直に付いてくる。
        if edit_end is not None and source_duration > 0 and edit_end >= source_duration - 0.01:
            edit_end = None

        if cuts is not None:
            # 区間の外にはみ出したカットは持たない。区間を動かしたときに
            # 「見えないところに残っているカット」が効くのは説明が付かない。
            limit = edit_end if edit_end is not None else source_duration
            trimmed = []
            for begin, finish in cuts:
                low = max(edit_start, float(begin))
                high = min(limit, float(finish)) if limit else float(finish)
                if high - low > 1e-6:
                    trimmed.append((low, high))
            cuts = trimmed
            kept = (limit or 0) - edit_start - sum(b - a for a, b in cuts)
            if limit and kept < 0.1:
                raise ValueError("カットで曲が残りません。カットを減らしてください。")

        self.conn.execute(
            """
            UPDATE songs
               SET edit_start = ?, edit_end = ?, fade_in = ?, fade_out = ?
             WHERE id = ?
            """,
            (edit_start, edit_end, fade_in, fade_out, song_id),
        )
        if cuts is not None:
            self.conn.execute(
                "UPDATE songs SET cuts = ? WHERE id = ?", (dump_cuts(cuts), song_id)
            )
        if volume is not None:
            if not 0.0 <= volume <= 1.0:
                raise ValueError("音量は 0.0〜1.0 で指定してください。")
            self.conn.execute("UPDATE songs SET volume = ? WHERE id = ?", (float(volume), song_id))
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_source(
        self,
        song_id: int,
        source_file_path: str,
        duration_seconds: float,
        source_mtime: Optional[float] = None,
        source_size: Optional[int] = None,
    ) -> None:
        """元ファイルの差し替え・取り込み直しの結果を書く。

        `source_mtime` / `source_size` は「取り込んだ時点の元ファイルの姿」。
        次に更新を確認するときは、この 2 つと今の元ファイルを比べる。
        """
        song = self.get_song(song_id)
        self.conn.execute(
            """
            UPDATE songs
               SET source_file_path = ?, duration_seconds = ?,
                   source_mtime = ?, source_size = ?
             WHERE id = ?
            """,
            (str(source_file_path), float(duration_seconds), source_mtime, source_size, song_id),
        )
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_equalizer(self, song_id: int, settings) -> None:
        """イコライザを保存する（非破壊。保管ファイルは触らない）。

        値の丸めは `Equalizer.normalized()` に任せる。ここで弾かずに丸めるのは、
        スライダーの端で 12.0001 のような値が来ても保存できないと困るため。
        """
        song = self.get_song(song_id)
        self.conn.execute(
            "UPDATE songs SET eq_settings = ? WHERE id = ?",
            (settings.to_json() if settings is not None else "", song_id),
        )
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_effects(self, song_id: int, settings) -> None:
        """エフェクトを保存する（非破壊。保管ファイルは触らない）。

        丸めは `Effects.normalized()` に任せる（`set_song_equalizer` と同じ方針）。
        """
        song = self.get_song(song_id)
        self.conn.execute(
            "UPDATE songs SET fx_settings = ? WHERE id = ?",
            (settings.to_json() if settings is not None else "", song_id),
        )
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_intro(self, song_id: int, intro_end: Optional[float]) -> None:
        """イントロの終わり（秒）を保存する。`None` でイントロ無しに戻す。

        **ここでは弾く。** 読み出し側（`Song.has_intro`）は範囲外を
        「イントロ無し」に倒すが、それは元ファイルを差し替えたあとの救済で、
        画面から入れた値が黙って効かないのは「サイレントに無視」そのもの。
        `set_song_edit` と同じで、理由を返して直させる。
        """
        song = self.get_song(song_id)
        if intro_end is not None:
            intro_end = float(intro_end)
            start = float(song.edit_start or 0.0)
            end = float(
                song.edit_end if song.edit_end is not None else song.duration_seconds
            )
            if intro_end <= start:
                raise ValueError("イントロの終わりは、使う区間の開始位置より後ろにしてください。")
            if intro_end >= end:
                raise ValueError("イントロの終わりは、使う区間の終了位置より手前にしてください。")
        self.conn.execute(
            "UPDATE songs SET intro_end = ? WHERE id = ?", (intro_end, song_id)
        )
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_lyrics(self, song_id: int, lyrics_text: str) -> None:
        """歌詞（LRC の文字列）を保存する。**中身は弾かない。**

        時刻の無い行や実機で □ になる文字は `lyrics.warnings_for` が画面に
        出す。保存を断ると打ちかけの歌詞を置いて帰れなくなる（歌詞は数十行を
        何度も行き来しながら作るもの）。
        """
        song = self.get_song(song_id)
        self.conn.execute(
            "UPDATE songs SET lyrics = ? WHERE id = ?", (str(lyrics_text or ""), song_id)
        )
        self.touch(self._addon_id_of_category(song.category_id))

    def set_song_tags(self, song_id: int, tags) -> tuple:
        """曲のタグを保存する。丸めは `tags.parse` に任せる（弾かずに整える）。

        **カテゴリとは別物。** カテゴリはゲーム内のメニューの並びを決めるもので、
        作業のための分類に使うとそのままメニューが荒れる。タグはパックに出ない。
        """
        song = self.get_song(song_id)
        stored = tags_module.dump(tags)
        self.conn.execute("UPDATE songs SET tags = ? WHERE id = ?", (stored, song_id))
        self.touch(self._addon_id_of_category(song.category_id))
        return tags_module.parse(stored)

    def add_song_tag(self, song_id: int, tag: str) -> tuple:
        """タグを 1 つ足す（既にあれば何もしない）。"""
        current = list(self.get_song(song_id).tags)
        cleaned = tags_module.normalize(tag)
        if cleaned and cleaned.lower() not in {t.lower() for t in current}:
            current.append(cleaned)
        return self.set_song_tags(song_id, current)

    def remove_song_tag(self, song_id: int, tag: str) -> tuple:
        """タグを 1 つ外す。"""
        wanted = tags_module.normalize(tag).lower()
        current = [t for t in self.get_song(song_id).tags if t.lower() != wanted]
        return self.set_song_tags(song_id, current)

    def all_tags(self, addon_id: int) -> tuple:
        """そのアドオンで使われているタグと曲数（多い順）。絞り込みの候補に使う。"""
        addon = self.load_addon(addon_id)
        songs = [song for category in addon.categories for song in category.songs]
        return tags_module.collect(songs)

    def duplicate_song(self, song_id: int, display_name: Optional[str] = None) -> Song:
        """曲を丸ごと複製する（同じカテゴリの末尾へ）。

        **同じ素材から違う切り方をしたいときのため。** 「1 分のループ版」と
        「頭出し用の短い版」を作る、間奏を落とした版を並べる、といった作業は、
        元の曲を消さずに増やすことになる。取り込みからやり直させるのは
        （元ファイルを探し直す・保管ファイルがもう 1 本増える）割に合わない。

        **`source_file_path`（元ファイル）は共有する。** `slug` と
        `sound_event_id` だけは新しく採る（アドオン側はイベント名で曲を
        区別するので、被ると片方が鳴らない）。**保管済み .ogg は共有できない**
        — `audio/` の置き場は曲の `slug` ごとなので、新しい slug を採る以上
        コピーするしかない（コピーしないと複製した曲を開いた瞬間
        「保管済みの音声ファイルが見つかりません」になる）。

        **`build_key` は引き継がない。** 加工済み .ogg は slug ごとに置くので、
        複製したほうはまだ作られていない。引き継ぐと「作ってあることになっている
        のに無い」状態になる。
        """
        source = self.get_song(song_id)
        addon_id = self._addon_id_of_category(source.category_id)
        count = self.song_count_in_category(source.category_id)
        check_can_add_song(count, self._category_name(source.category_id))  # FR-7

        name = (display_name or f"{source.display_name} のコピー").strip()
        if not name:
            raise ValueError("曲の表示名を入力してください。")
        slug = song_slug(name, Path(source.source_file_path).stem, self._song_slugs(addon_id))
        cursor = self.conn.execute(
            """
            INSERT INTO songs (category_id, display_name, source_file_path, slug,
                               sound_event_id, duration_seconds, loop, volume, sort_order,
                               edit_start, edit_end, fade_in, fade_out,
                               source_mtime, source_size, eq_settings, cuts, fx_settings,
                               tags, intro_end, lyrics)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source.category_id,
                name,
                source.source_file_path,
                slug,
                f"{SOUND_NAMESPACE}.{slug}",
                float(source.duration_seconds),
                1 if source.loop else 0,
                float(source.volume),
                count,
                float(source.edit_start or 0.0),
                source.edit_end,
                float(source.fade_in or 0.0),
                float(source.fade_out or 0.0),
                source.source_mtime,
                source.source_size,
                source.equalizer.to_json() if source.equalizer is not None else "",
                dump_cuts(source.cuts),
                source.effects.to_json() if source.effects is not None else "",
                tags_module.dump(source.tags),
                # **イントロと歌詞は引き継ぐ。** 複製は同じ素材の違う切り方なので、
                # 秒で指した位置がそのまま通じる（`copy_song_settings` で別の曲へ
                # 配らないのとは事情が違う）。
                source.intro_end,
                source.lyrics or "",
            ),
        )
        self.touch(addon_id)
        new_song = self.get_song(cursor.lastrowid)
        self._copy_managed_audio(addon_id, source.slug, new_song.slug)
        return new_song

    def _copy_managed_audio(self, addon_id: int, old_slug: str, new_slug: str) -> None:
        """保管済み .ogg を新しい slug の場所へ複製する（`duplicate_song` 用）。

        置き場は曲の `slug` ごと（`paths.project_audio_dir`）なので、
        新しい `slug` を採る複製は元の場所をそのまま指せない。元の保管ファイルが
        無ければ何もしない（その場合は複製前の曲を開いても同じく見つからず、
        「更新」で取り込み直す状態は複製の前後で変わらない）。
        """
        row = self.conn.execute("SELECT slug FROM addons WHERE id = ?", (addon_id,)).fetchone()
        if row is None:
            return
        audio_dir = paths.project_audio_dir(addon_id, row["slug"])
        source_path = audio_dir / f"{old_slug}.ogg"
        if not source_path.is_file():
            return
        audio_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, audio_dir / f"{new_slug}.ogg")

    def copy_song_settings(self, source_song_id: int, target_song_ids) -> int:
        """1 曲の音づくりを他の曲へ配る。配った件数を返す。

        **配るのは EQ・エフェクト・フェード・音量だけ。区間とカットは配らない。**
        区間やカットは「その曲のどこか」を指しているので、別の曲に貼ると
        まったく違う場所が切られる。同じ素材から作った曲でも位置は揃わない。

        **イントロの終わりと歌詞も同じ理由で配らない。** イントロの切れ目は
        その曲の構成が決める位置で、別の曲では曲の途中を指してしまう。歌詞はそもそも
        曲ごとに違う言葉なので、配ると全曲が同じ歌詞になる。

        50 曲を同じ素材から作っている場合、1 曲で音を詰めて残りに配れると
        作業量が桁で変わる。差分再生成があるので、貼った曲だけ作り直される。
        """
        source = self.get_song(source_song_id)
        copied = 0
        for song_id in target_song_ids:
            if song_id == source_song_id:
                continue
            target = self.get_song(song_id)
            # **フェードは貼り先の長さに合わせて詰める。**
            # 貼り先が短いと「フェードの合計が曲より長い」状態になり、
            # 次にエディタで保存しようとしたときに弾かれて直せなくなる。
            #
            # **長さは「配ったあとの姿」で測る。** 速さも一緒に配るので、
            # 貼り先の今の速さで測ると、0.5 倍速の曲へ 2 倍速を配ったときに
            # 4 倍ずれる。
            length = dataclasses.replace(target, effects=source.effects).edited_duration()
            fade_in = min(float(source.fade_in or 0.0), length)
            fade_out = min(float(source.fade_out or 0.0), max(0.0, length - fade_in))
            self.conn.execute(
                """
                UPDATE songs
                   SET eq_settings = ?, fx_settings = ?,
                       fade_in = ?, fade_out = ?, volume = ?
                 WHERE id = ?
                """,
                (
                    source.equalizer.to_json(),
                    source.effects.to_json() if source.effects is not None else "",
                    fade_in,
                    fade_out,
                    float(source.volume),
                    song_id,
                ),
            )
            copied += 1
            self.touch(self._addon_id_of_category(target.category_id))
        self.conn.commit()
        return copied

    def set_song_loudness(
        self, song_id: int, loudness_lufs: Optional[float], loudness_key: str
    ) -> None:
        """測ったラウドネスを控える。`touch` は呼ばない（測っただけでは編集ではない）。"""
        self.conn.execute(
            "UPDATE songs SET loudness_lufs = ?, loudness_key = ? WHERE id = ?",
            (loudness_lufs, str(loudness_key or ""), song_id),
        )
        self.conn.commit()

    def set_song_build_state(
        self, song_id: int, build_key: str, build_duration: Optional[float]
    ) -> None:
        """差分再生成用のキャッシュの目印。

        `touch` は呼ばない。生成しただけで「編集した」ことにはならないので、
        プロジェクト一覧の並び（更新の新しい順）を動かしたくない。
        """
        self.conn.execute(
            "UPDATE songs SET build_key = ?, build_duration = ? WHERE id = ?",
            (str(build_key or ""), build_duration, song_id),
        )
        self.conn.commit()

    def delete_song(self, song_id: int) -> None:
        song = self.get_song(song_id)
        addon_id = self._addon_id_of_category(song.category_id)
        self.conn.execute("DELETE FROM songs WHERE id = ?", (song_id,))
        self._renumber_songs(song.category_id)
        self.touch(addon_id)

    def move_song(self, song_id: int, delta: int) -> None:
        song = self.get_song(song_id)
        siblings = self.conn.execute(
            "SELECT id FROM songs WHERE category_id = ? ORDER BY sort_order, id",
            (song.category_id,),
        ).fetchall()
        self._reorder([r["id"] for r in siblings], song_id, delta, "songs")
        self.touch(self._addon_id_of_category(song.category_id))

    def _renumber_songs(self, category_id: int) -> None:
        rows = self.conn.execute(
            "SELECT id FROM songs WHERE category_id = ? ORDER BY sort_order, id", (category_id,)
        ).fetchall()
        for index, row in enumerate(rows):
            self.conn.execute("UPDATE songs SET sort_order = ? WHERE id = ?", (index, row["id"]))
        self.conn.commit()

    def sort_songs(self, category_id: int, key: str = "name") -> int:
        """カテゴリの中の曲をまとめて並べ替える。

        50 曲を ↑↓ ボタンで並べるのは現実的ではないので用意した。

        `key` は `name`（表示名の順）/ `duration`（短い順）/ `reverse`（今の逆）。
        **カテゴリを跨いでは動かさない**（曲の所属を並べ替えで変えない）。

        @returns 並べ替えた曲数
        """
        rows = self.conn.execute(
            "SELECT id, display_name, duration_seconds FROM songs"
            " WHERE category_id = ? ORDER BY sort_order, id",
            (category_id,),
        ).fetchall()
        if not rows:
            return 0

        if key == "name":
            # 数字を数として見る（曲2 が 曲10 より前に来るように）。
            ordered = sorted(rows, key=lambda row: _natural_key(row["display_name"]))
        elif key == "duration":
            ordered = sorted(rows, key=lambda row: (row["duration_seconds"] or 0.0))
        elif key == "reverse":
            ordered = list(reversed(rows))
        else:
            raise ValueError(f"不明な並べ替えです: {key}")

        for index, row in enumerate(ordered):
            self.conn.execute(
                "UPDATE songs SET sort_order = ? WHERE id = ?", (index, row["id"])
            )
        self.conn.commit()
        addon_id = self._addon_id_of_category(category_id)
        self.touch(addon_id)
        return len(ordered)

    # --- 並び替えの共通処理 -------------------------------------------------

    def _reorder(self, ordered_ids: List[int], target_id: int, delta: int, table: str) -> None:
        if target_id not in ordered_ids:
            return
        index = ordered_ids.index(target_id)
        new_index = index + delta
        if new_index < 0 or new_index >= len(ordered_ids):
            return
        ordered_ids[index], ordered_ids[new_index] = ordered_ids[new_index], ordered_ids[index]
        for order, row_id in enumerate(ordered_ids):
            self.conn.execute(f"UPDATE {table} SET sort_order = ? WHERE id = ?", (order, row_id))
        self.conn.commit()


# Database のメソッドをまとめてロックで包む。
#
# 1 つずつデコレータを付けると、あとからメソッドを足したときに付け忘れて
# 同じスレッド跨ぎのバグを再発させる。ここでまとめて掛けておけば、
# 新しいメソッドも自動的に直列化される。RLock なので入れ子の呼び出しも安全。
for _name, _member in list(vars(Database).items()):
    if callable(_member) and not _name.startswith("__"):
        setattr(Database, _name, synchronized(_member))
del _name, _member

__all__ = ["Database", "LimitError", "SOUND_NAMESPACE", "source_stat", "synchronized"]
