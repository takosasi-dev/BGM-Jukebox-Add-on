# -*- coding: utf-8 -*-
"""波形の事前読み込み（先読み）。

**なぜ効くか。** 波形 1 枚は冷たい状態で 217ms、キャッシュに当たれば **1ms**
（2026-08-12 に 3.5 分の曲で実測）。曲を開くたびに 0.2 秒待つのは、1 回なら
気にならないが、50 曲を順に見ていくと積み上がる。しかも待ちの間は
**画面が空のまま**なので、開いた直後に「壊れているのか」と思う。

**まとめて描くと安い。** 16 曲ぶんの実測:

    1 本 3.49 秒 / 2 本 1.88 / 4 本 1.06 / 8 本 0.61 / 16 本 0.60

8 本で頭打ちになるのは生成の並列化（`builder.MAX_BUILD_WORKERS`）と同じ理由。
つまり **50 曲ぶんでも裏で 2 秒**あれば揃う。

## 設計上いちばん大事なこと

**先読みは急がない仕事。** 手を動かしている人の描画より必ず後ろに下がる:

* 既定の本数を絞ってある（`prefetch_workers`）。全部のコアを先読みに使うと、
  **いま見ている曲の波形が遅くなる**（本末転倒）
* `pause()` / `resume()` で止められる。音源エディタは自分が描いている間これを掛ける。
  仕事の**途中**では降りない（ffmpeg は止められない）が、次の 1 本には進まない
* 例外は握って数えるだけ。**先読みが失敗しても本来の描画は普通に動く**
  （壊れたファイルが 1 つ混ざっていても、その曲を開いたときに改めて出る）

## キャッシュの枠を食い潰さない

波形の置き場は LRU で枚数を切ってある（既定 50 枚）。**先読みする曲数が
枠より多いと、先に描いたものから押し出されて意味が無くなる**。
`plan()` が枠から逆算して曲数を絞る（絞ったことは呼び出し側で言える）。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from . import preferences, waveform

#: 枠のうち先読みに使わないぶん（今開いている曲の上段・下段や、直前に見た曲のため）。
CACHE_HEADROOM = 6


@dataclass(frozen=True)
class Job:
    """先読み 1 枚ぶん。`waveform.render` に渡す引数そのもの。"""

    source: Path
    start: float
    duration: Optional[float]
    width: int
    height: int
    filter_chain: str = ""

    def is_ready(self) -> bool:
        """もう描いてあるか。ffmpeg を起こさずに判ずる。"""
        return (
            waveform.cached_png(
                self.source, self.start, self.duration, self.width, self.height,
                filter_chain=self.filter_chain,
            )
            is not None
        )

    def run(self) -> Path:
        return waveform.render(
            self.source, self.start, self.duration, self.width, self.height,
            filter_chain=self.filter_chain,
        )


@dataclass
class Progress:
    """今どこまで進んだか。画面に出す用。"""

    total: int = 0
    done: int = 0
    skipped: int = 0
    failed: int = 0

    @property
    def finished(self) -> bool:
        return self.done + self.skipped + self.failed >= self.total


def plan(jobs: Sequence[Job], limit: Optional[int] = None) -> List[Job]:
    """実際に走らせるぶんだけ残す。

    * **もう描いてあるものは外す**（ffmpeg を起こす前に判ずる）
    * **キャッシュの枠を超えるぶんは外す**。入れても先に描いたものが押し出される

    `limit` を渡さなければ設定の枚数から決める。
    """
    if limit is None:
        limit = waveform.cache_limit()
    room = max(1, limit - CACHE_HEADROOM)
    pending = []
    for job in jobs:
        if len(pending) >= room:
            break
        try:
            if job.is_ready():
                continue
        except OSError:  # pragma: no cover - 置き場を読めない
            continue
        pending.append(job)
    return pending


class Prefetcher:
    """裏で波形を描いておく。**いつでも降ろせる急がない仕事。**

    1 つのアプリで 1 つあれば足りる（`shared()`）。
    """

    def __init__(self, workers: Optional[int] = None):
        self._workers = workers
        self._lock = threading.RLock()
        self._pool: Optional[ThreadPoolExecutor] = None
        #: 世代。新しい依頼が来たら、走っている古い仕事は結果を捨てる。
        self._generation = 0
        self._paused = threading.Event()
        self._paused.set()  # set = 動いてよい
        self._progress = Progress()
        self._closed = False

    # --- 状態 ---------------------------------------------------------------

    @property
    def progress(self) -> Progress:
        with self._lock:
            return Progress(
                self._progress.total, self._progress.done,
                self._progress.skipped, self._progress.failed,
            )

    def pause(self) -> None:
        """次の 1 本へ進ませない。**走っている ffmpeg は止めない**（止められない）。"""
        self._paused.clear()

    def resume(self) -> None:
        self._paused.set()

    # --- 依頼 ---------------------------------------------------------------

    def submit(self, jobs: Sequence[Job], on_done: Optional[Callable] = None) -> int:
        """先読みを始める。**前の依頼は捨てる**（世代を進める）。実際に投げた本数を返す。

        既に描いてあるものと、枠に入らないものはここで落とす。
        """
        pending = plan(jobs)
        with self._lock:
            if self._closed:
                return 0
            self._generation += 1
            generation = self._generation
            self._progress = Progress(total=len(pending))
            if not pending:
                if on_done is not None:
                    on_done(self.progress)
                return 0
            pool = self._ensure_pool()

        def work(job: Job) -> None:
            # **古い依頼なら何もしない。** 曲を切り替えるたびに前のぶんが
            # 走り続けると、いま要るものが後回しになる。
            with self._lock:
                if generation != self._generation or self._closed:
                    return
            # 手を動かしている人の描画に道を譲る。降りるのは仕事の切れ目だけ。
            self._paused.wait()
            with self._lock:
                if generation != self._generation or self._closed:
                    return
            try:
                job.run()
            except Exception:  # noqa: BLE001 - 先読みの失敗で本体を止めない
                self._count("failed", generation)
            else:
                self._count("done", generation)
            if on_done is not None and self.progress.finished:
                on_done(self.progress)

        for job in pending:
            pool.submit(work, job)
        return len(pending)

    def cancel(self) -> None:
        """走っているぶんの結果を捨てる（次の 1 本には進まなくなる）。"""
        with self._lock:
            self._generation += 1
            self._progress = Progress()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            pool, self._pool = self._pool, None
        self._paused.set()
        if pool is not None:
            pool.shutdown(wait=False)

    # --- 内部 ---------------------------------------------------------------

    def _ensure_pool(self) -> ThreadPoolExecutor:
        if self._pool is None:
            workers = self._workers or preferences.get("prefetch_workers")
            self._pool = ThreadPoolExecutor(
                max_workers=max(1, int(workers)), thread_name_prefix="bgmjb-prefetch"
            )
        return self._pool

    def _count(self, field_name: str, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            setattr(self._progress, field_name, getattr(self._progress, field_name) + 1)


_SHARED: Optional[Prefetcher] = None
_SHARED_LOCK = threading.Lock()


def shared() -> Prefetcher:
    """アプリ全体で 1 つの先読み係。"""
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None or _SHARED._closed:
            _SHARED = Prefetcher()
        return _SHARED


def shutdown() -> None:
    """アプリを閉じるときに呼ぶ。"""
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is not None:
            _SHARED.close()
            _SHARED = None


# --- 曲から仕事を組み立てる ---------------------------------------------------


def overview_job(addon, song, width: int, height: int) -> Optional[Job]:
    """その曲の「全体波形」1 枚。開けない曲なら None。

    **エディタが描くのとまったく同じ条件で作る。** ここがずれると
    「先読みしたのに開いたら描き直し」になり、遅くなったうえに枠だけ食う。
    エディタは上段を `render(source, 0.0, duration, 幅, 高さ, filter_chain=EQ)`
    で描いている（`_request_render`）。
    """
    from . import builder  # 循環 import を避けるため中で読む

    source = builder.managed_audio_path(addon, song)
    duration = float(song.duration_seconds or 0.0)
    if duration <= 0 or not source.is_file():
        return None
    chain = song.equalizer.filter_chain() if song.has_equalizer() else ""
    return Job(source, 0.0, duration, int(width), int(height), chain)


def order_songs(addon, focus_song_id: Optional[int] = None) -> list:
    """先読みする順。**次に見そうなものから**。

    1. 今選んでいる曲
    2. 同じカテゴリの残り（上から）
    3. 他のカテゴリ

    枠に限りがあるので、**順番がそのまま「どれが間に合うか」**になる。
    """
    ordered = []
    focus = None
    same_category = []
    others = []
    for category in addon.categories:
        holds_focus = any(song.id == focus_song_id for song in category.songs)
        for song in category.songs:
            if song.id == focus_song_id:
                focus = song
            elif holds_focus:
                same_category.append(song)
            else:
                others.append(song)
    if focus is not None:
        ordered.append(focus)
    ordered.extend(same_category)
    ordered.extend(others)
    return ordered


def jobs_for(addon, width: int, height: int, focus_song_id: Optional[int] = None) -> List[Job]:
    """プロジェクト 1 つぶんの先読み仕事。曲数の上限は設定から。"""
    songs = order_songs(addon, focus_song_id)
    wanted = preferences.get("prefetch_songs")
    if wanted > 0:
        songs = songs[:wanted]
    jobs = []
    for song in songs:
        job = overview_job(addon, song, width, height)
        if job is not None:
            jobs.append(job)
    return jobs
