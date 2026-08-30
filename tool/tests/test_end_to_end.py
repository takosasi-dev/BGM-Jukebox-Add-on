# -*- coding: utf-8 -*-
"""実物の ffmpeg を使った端から端までのテスト。

他のテストは変換をモックしているので「Bedrock が読める .ogg が本当に出来るか」までは
見ていない。ここだけは実ファイルを作って ffmpeg / ffprobe を実際に呼ぶ。

ffmpeg が無い環境ではスキップする（tool/vendor/ffmpeg か PATH に必要）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import IsolatedTestCase, TOOL_ROOT  # noqa: F401  sys.path を通すため

from bgm_tool import audio, builder, effects, paths
from bgm_tool.db import Database


def _make_tone(destination: Path, seconds: int, extension: str) -> Path:
    """ffmpeg でテスト用の音声を作る。"""
    path = destination / f"tone{extension}"
    result = subprocess.run(
        [
            str(audio.ffmpeg_path()),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(path),
        ],
        capture_output=True,
        timeout=120,
    )
    if result.returncode != 0 or not path.is_file():
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return path


def _mean_volume_db(path: Path, start: float = None, duration: float = None) -> float:
    """volumedetect の mean_volume（dB）。加工が効いたかどうかの実測に使う。

    区間を指定すると、その部分だけを測る（フェードが末尾に効いているかの確認用）。

    区間の切り出しに `-ss` ではなく `atrim` を使うのは、**Vorbis のシークが
    サンプル単位で正確ではない**ため。`-ss` で測ると数百 ms ずれて、
    フェードが効いているのに効いていないように見えることがある
    （実際にこれで測り方のほうを間違えた）。
    """
    chain = []
    if start is not None or duration is not None:
        begin = start or 0.0
        # atrim の start / end はどちらも「元の時刻」なので、1 つの atrim に
        # まとめて渡す（2 段に分けると 2 つ目が元時刻で判定されて何も残らない）。
        trim = f"atrim=start={begin}"
        if duration is not None:
            trim += f":end={begin + duration}"
        chain.append(trim)
    chain.append("volumedetect")
    result = subprocess.run(
        [
            str(audio.ffmpeg_path()),
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            ",".join(chain),
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        timeout=120,
    )
    text = result.stderr.decode("utf-8", errors="replace")
    for line in text.splitlines():
        if "mean_volume:" in line:
            return float(line.split("mean_volume:")[1].strip().split(" ")[0])
    raise RuntimeError(f"mean_volume を取得できません:\n{text}")


def _channels(path: Path) -> int:
    for stream in audio.probe(path).get("streams", []):
        if stream.get("codec_type") == "audio":
            return int(stream.get("channels", 0))
    raise RuntimeError(f"音声ストリームがありません: {path}")


class EndToEndTest(IsolatedTestCase):
    def setUp(self):
        if not audio.is_available():
            self.skipTest("ffmpeg / ffprobe が無いためスキップします")

        self.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_e2e_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self._env = mock.patch.dict(
            os.environ, {paths.DATA_DIR_ENV: str(self.tmp / "data")}, clear=False
        )
        self._env.start()
        self.addCleanup(self._env.stop)

        paths.ensure_data_dirs()
        self.db = Database(paths.db_path())
        self.addCleanup(self.db.close)

        self.sources = self.tmp / "sources"
        self.sources.mkdir()
        self.output = self.tmp / "out"

    def test_wav_and_mp3_are_compressed_to_ogg_in_the_pack(self):
        addon = self.db.create_addon("実物テスト")
        category = self.db.add_category(addon.id, "テスト")

        registered = {}
        for extension in (".wav", ".mp3", ".flac"):
            source = _make_tone(self.sources, 10, extension)
            renamed = source.with_name(f"tone_{extension.lstrip('.')}{extension}")
            source.rename(renamed)

            duration = audio.probe_duration(renamed)
            self.assertAlmostEqual(duration, 10.0, delta=0.5)

            song = self.db.add_song(
                category_id=category,
                display_name=f"サイン波 {extension}",
                source_file_path=str(renamed),
                duration_seconds=duration,
            )
            builder.import_song_audio(self.db.load_addon(addon.id), song.slug, renamed)
            registered[song.slug] = renamed

        result = builder.generate(self.db, self.db.load_addon(addon.id), self.output)
        self.assertEqual(result.included_songs, 3)
        self.assertEqual(result.warnings, [])

        extracted = self.tmp / "extracted"
        with zipfile.ZipFile(result.mcaddon_path) as archive:
            archive.extractall(extracted)

        catalog = json.loads(
            (extracted / "BgmJukeboxBP" / "data" / "bgm_catalog.json").read_text(encoding="utf-8")
        )
        definitions = json.loads(
            (extracted / "BgmJukeboxRP" / "sounds" / "sound_definitions.json").read_text(
                encoding="utf-8"
            )
        )["sound_definitions"]

        songs = catalog["categories"][0]["songs"]
        self.assertEqual(len(songs), 3)

        for song in songs:
            with self.subTest(song=song["id"]):
                # カタログの参照先が sound_definitions にある
                self.assertIn(song["sound_event"], definitions)
                reference = definitions[song["sound_event"]]["sounds"][0]["name"]

                packed = extracted / "BgmJukeboxRP" / f"{reference}.ogg"
                self.assertTrue(packed.is_file(), f"{packed} がありません")

                # 中身が本当に Vorbis の .ogg になっている
                self.assertTrue(
                    audio.is_bedrock_ready_ogg(packed),
                    f"{packed.name} が Vorbis の .ogg ではありません",
                )
                # 長さが保たれている
                self.assertAlmostEqual(audio.probe_duration(packed), 10.0, delta=0.5)
                # 元より小さくなっている（wav をそのまま入れていない）
                original = registered[song["id"]]
                self.assertLess(
                    packed.stat().st_size,
                    original.stat().st_size,
                    f"{original.name} より {packed.name} が小さくなっていません",
                )

        # wav は非圧縮なので、はっきり小さくなっていること
        wav_source = registered["tone_wav"]
        wav_packed = extracted / "BgmJukeboxRP" / "sounds" / "bgm" / "tone_wav.ogg"
        self.assertLess(wav_packed.stat().st_size, wav_source.stat().st_size / 4)

    def test_already_vorbis_ogg_is_not_re_encoded(self):
        """FR-5 手順 1: 条件を満たす .ogg は変換をスキップしてコピーで済ませる。"""
        source = _make_tone(self.sources, 5, ".ogg")
        self.assertTrue(audio.is_bedrock_ready_ogg(source))

        destination = self.tmp / "copied.ogg"
        audio.convert_to_ogg(source, destination)
        self.assertEqual(destination.read_bytes(), source.read_bytes())

    def test_volume_is_actually_baked_into_the_audio(self):
        """カタログではなく音声そのものが小さくなっていること。"""
        source = _make_tone(self.sources, 5, ".wav")

        loud = self.tmp / "loud.ogg"
        quiet = self.tmp / "quiet.ogg"
        audio.convert_to_ogg(source, loud)
        audio.convert_to_ogg(source, quiet, audio.AudioOptions(volume=0.5))

        loud_db = _mean_volume_db(loud)
        quiet_db = _mean_volume_db(quiet)
        # 0.5 倍はおよそ -6dB
        self.assertAlmostEqual(quiet_db - loud_db, -6.0, delta=1.0)

    def test_mono_option_produces_a_single_channel(self):
        source = _make_tone(self.sources, 5, ".wav")
        self.assertEqual(_channels(source), 2)

        mono = self.tmp / "mono.ogg"
        audio.convert_to_ogg(source, mono, audio.AudioOptions(mono=True))
        self.assertEqual(_channels(mono), 1)
        self.assertTrue(audio.is_bedrock_ready_ogg(mono))

    def test_loudness_normalization_runs_and_produces_valid_audio(self):
        source = _make_tone(self.sources, 5, ".wav")
        normalized = self.tmp / "normalized.ogg"
        audio.convert_to_ogg(source, normalized, audio.AudioOptions(normalize_loudness=True))

        self.assertTrue(audio.is_bedrock_ready_ogg(normalized))
        self.assertAlmostEqual(audio.probe_duration(normalized), 5.0, delta=0.5)

    def test_quality_settings_actually_change_the_bitrate(self):
        """-q:a の値が本当に効いていて、表示どおりの順に軽くなること。

        Vorbis の -q:a はビットレートの直接指定ではないので、
        「表示している目安どおりの並びになるか」を実物で確かめる。
        """
        source = _make_tone(self.sources, 10, ".wav")

        sizes = {}
        for key, label, quality, kbps in audio.QUALITY_CHOICES:
            out = self.tmp / f"q_{key}.ogg"
            audio.convert_to_ogg(source, out, audio.AudioOptions(quality=quality))
            self.assertTrue(audio.is_bedrock_ready_ogg(out), label)
            sizes[key] = out.stat().st_size

        ordered = [key for key, _label, _q, _kbps in audio.QUALITY_CHOICES]
        actual = [sizes[key] for key in ordered]
        self.assertEqual(
            actual,
            sorted(actual, reverse=True),
            f"表示の順（高音質→軽量）と実際のサイズが食い違う: {sizes}",
        )

    def test_medium_quality_lands_near_128kbps(self):
        source = _make_tone(self.sources, 10, ".wav")
        out = self.tmp / "medium.ogg"
        audio.convert_to_ogg(source, out, audio.AudioOptions(quality=audio.QUALITY_BY_KEY["medium"]))

        seconds = audio.probe_duration(out)
        kbps = out.stat().st_size * 8 / seconds / 1000
        # 正弦波は実素材より圧縮が効くので、上振れしないことだけ見る。
        self.assertLess(kbps, 160, f"128kbps の目安に対して高すぎる: {kbps:.0f}kbps")

    def test_trim_silence_actually_shortens_the_audio(self):
        """フィルタの綴りが違っても ffmpeg は「効かない」だけで通ることがある。

        silenceremove / areverse の組み合わせが本当に前後を落としているか、
        無音を足した素材の長さで確かめる。
        """
        tone = _make_tone(self.sources, 4, ".wav")
        padded = self.sources / "padded.wav"
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-t",
                "2",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-i",
                str(tone),
                "-filter_complex",
                "[0:a][1:a][0:a]concat=n=3:v=0:a=1",
                str(padded),
            ],
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertAlmostEqual(audio.probe_duration(padded), 8.0, delta=0.5)

        trimmed = self.tmp / "trimmed.ogg"
        audio.convert_to_ogg(padded, trimmed, audio.AudioOptions(trim_silence=True))

        self.assertTrue(audio.is_bedrock_ready_ogg(trimmed))
        self.assertAlmostEqual(
            audio.probe_duration(trimmed), 4.0, delta=1.0, msg="前後 2 秒ずつが落ちていない"
        )

    def test_trimmed_duration_is_what_lands_in_the_catalog(self):
        """カタログの長さが実尺とずれると、ループの繋ぎ目に無音や重なりが出る。"""
        tone = _make_tone(self.sources, 3, ".wav")
        padded = self.sources / "padded2.wav"
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-t",
                "2",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-i",
                str(tone),
                "-filter_complex",
                "[0:a][1:a]concat=n=2:v=0:a=1",
                str(padded),
            ],
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))

        addon = self.db.create_addon("無音カット")
        category = self.db.add_category(addon.id, "テスト")
        song = self.db.add_song(
            category_id=category,
            display_name="曲",
            source_file_path=str(padded),
            duration_seconds=audio.probe_duration(padded),  # 5 秒として登録される
        )
        self.db.set_audio_options(
            addon.id, normalize_loudness=False, mono=False, trim_silence=True
        )

        addon = self.db.load_addon(addon.id)
        out = builder.generate(self.db, addon, self.output)
        with zipfile.ZipFile(out.mcaddon_path) as archive:
            catalog = json.loads(archive.read("BgmJukeboxBP/data/bgm_catalog.json"))

        written = catalog["categories"][0]["songs"][0]["duration_seconds"]
        self.assertLess(written, song.duration_seconds - 1, "登録時の長さのままになっている")
        self.assertAlmostEqual(written, 3.0, delta=1.0)

    def test_pack_audio_reflects_the_project_settings(self):
        """プロジェクトの設定が、実際にパックへ入る .ogg に効いていること。"""
        addon = self.db.create_addon("加工テスト")
        category = self.db.add_category(addon.id, "テスト")
        source = _make_tone(self.sources, 5, ".wav")
        song = self.db.add_song(
            category_id=category,
            display_name="サイン波",
            source_file_path=str(source),
            duration_seconds=audio.probe_duration(source),
            volume=0.5,
        )
        builder.import_song_audio(self.db.load_addon(addon.id), song.slug, source)
        self.db.set_audio_options(addon.id, normalize_loudness=False, mono=True)

        result = builder.generate(self.db, self.db.load_addon(addon.id), self.output)
        extracted = self.tmp / "packed"
        with zipfile.ZipFile(result.mcaddon_path) as archive:
            archive.extractall(extracted)

        packed = extracted / "BgmJukeboxRP" / "sounds" / "bgm" / f"{song.slug}.ogg"
        self.assertEqual(_channels(packed), 1, "モノラル設定が効いていること")

        managed = builder.managed_audio_path(self.db.load_addon(addon.id), song)
        self.assertEqual(_channels(managed), 2, "保管ファイルは加工しないままであること")
        self.assertAlmostEqual(
            _mean_volume_db(packed) - _mean_volume_db(managed), -6.0, delta=1.5
        )

    # --- 音源エディタ（区間・フェード・波形） --------------------------------

    def test_edit_range_actually_cuts_the_audio(self):
        """区間指定が本当に切り出しになっていること。

        `-ss` / `-t` の付け方を間違えても ffmpeg は「効かない」だけで成功するので、
        出来たファイルの長さで確かめる。
        """
        source = _make_tone(self.sources, 10, ".wav")
        cut = self.tmp / "cut.ogg"
        audio.convert_to_ogg(source, cut, audio.AudioOptions(start=2.0, end=6.0, mono=False))

        self.assertTrue(audio.is_bedrock_ready_ogg(cut))
        self.assertAlmostEqual(audio.probe_duration(cut), 4.0, delta=0.3)

    def test_edit_start_without_end_runs_to_the_tail(self):
        """終了位置なし（= 最後まで）が 0 秒扱いになっていないこと。"""
        source = _make_tone(self.sources, 10, ".wav")
        cut = self.tmp / "tail.ogg"
        audio.convert_to_ogg(source, cut, audio.AudioOptions(start=7.0, mono=False))
        self.assertAlmostEqual(audio.probe_duration(cut), 3.0, delta=0.3)

    def test_fade_out_actually_lowers_the_tail(self):
        source = _make_tone(self.sources, 10, ".wav")
        plain = self.tmp / "plain.ogg"
        faded = self.tmp / "faded.ogg"
        audio.convert_to_ogg(source, plain, audio.AudioOptions(mono=False))
        audio.convert_to_ogg(source, faded, audio.AudioOptions(fade_out=3.0, mono=False))

        # 末尾 1 秒だけを測る。フェードが効いていればはっきり小さい。
        self.assertLess(
            _mean_volume_db(faded, start=9.0, duration=1.0),
            _mean_volume_db(plain, start=9.0, duration=1.0) - 5.0,
            "フェードアウトが末尾に効いていない",
        )
        # 頭は触られていないこと（掛ける向きを間違えていないか）
        self.assertAlmostEqual(
            _mean_volume_db(faded, start=0.0, duration=1.0),
            _mean_volume_db(plain, start=0.0, duration=1.0),
            delta=1.0,
        )

    def test_fade_in_actually_lowers_the_head(self):
        source = _make_tone(self.sources, 10, ".wav")
        plain = self.tmp / "plain2.ogg"
        faded = self.tmp / "faded2.ogg"
        audio.convert_to_ogg(source, plain, audio.AudioOptions(mono=False))
        audio.convert_to_ogg(source, faded, audio.AudioOptions(fade_in=3.0, mono=False))

        self.assertLess(
            _mean_volume_db(faded, start=0.0, duration=1.0),
            _mean_volume_db(plain, start=0.0, duration=1.0) - 5.0,
            "フェードインが頭に効いていない",
        )

    def test_fade_out_is_measured_from_the_cut_length(self):
        """切り出した後の長さを基準にフェードアウトが掛かること。

        元の長さから逆算してしまうと、切り出し範囲の外にフェードが掛かり
        「フェードしたはずなのにブツ切り」になる。
        """
        source = _make_tone(self.sources, 20, ".wav")
        cut = self.tmp / "cut_fade.ogg"
        audio.convert_to_ogg(
            source, cut, audio.AudioOptions(start=5.0, end=10.0, fade_out=2.0, mono=False)
        )
        self.assertAlmostEqual(audio.probe_duration(cut), 5.0, delta=0.3)
        # 5 秒のうち後ろ 2 秒が落ちている
        self.assertLess(
            _mean_volume_db(cut, start=4.0, duration=1.0),
            _mean_volume_db(cut, start=0.0, duration=1.0) - 5.0,
        )

    def test_edited_duration_lands_in_the_catalog(self):
        """切った長さがカタログの duration_seconds に入ること。

        ここがずれると、アドオン側のループが実尺とずれて
        「繋ぎ目に無音が入る / 曲が重なる」形で表面化する。
        """
        source = _make_tone(self.sources, 12, ".wav")
        addon = self.db.create_addon("区間テスト")
        category = self.db.add_category(addon.id, "テスト")
        song = self.db.add_song(
            category_id=category,
            display_name="サイン波",
            source_file_path=str(source),
            duration_seconds=audio.probe_duration(source),
        )
        builder.import_song_audio(self.db.load_addon(addon.id), song.slug, source)
        self.db.set_song_edit(song.id, edit_start=2.0, edit_end=6.0, fade_in=0.5, fade_out=0.5)

        result = builder.generate(self.db, self.db.load_addon(addon.id), self.output)
        with zipfile.ZipFile(result.mcaddon_path) as archive:
            catalog = json.loads(archive.read("BgmJukeboxBP/data/bgm_catalog.json"))
            packed = archive.read(f"BgmJukeboxRP/sounds/bgm/{song.slug}.ogg")

        written = catalog["categories"][0]["songs"][0]["duration_seconds"]
        self.assertAlmostEqual(written, 4.0, delta=0.5, msg="登録時の 12 秒のままになっている")

        # パックの中身も本当に 4 秒になっている
        extracted = self.tmp / "cut_packed.ogg"
        extracted.write_bytes(packed)
        self.assertAlmostEqual(audio.probe_duration(extracted), 4.0, delta=0.5)

        # 保管ファイルは無傷（非破壊編集）
        managed = builder.managed_audio_path(self.db.load_addon(addon.id), song)
        self.assertAlmostEqual(audio.probe_duration(managed), 12.0, delta=0.5)

    def test_waveform_png_is_rendered_and_cached(self):
        from bgm_tool import waveform

        source = _make_tone(self.sources, 10, ".ogg")
        cache = self.tmp / "wavecache"

        first = waveform.render(source, 0.0, 10.0, 600, 120, cache_dir=cache)
        self.assertTrue(first.is_file())
        # Tk の PhotoImage が読めるのは PNG。ffmpeg が別形式を吐いていないか。
        self.assertEqual(first.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

        # 同じ条件なら作り直さずキャッシュを返す
        second = waveform.render(source, 0.0, 10.0, 600, 120, cache_dir=cache)
        self.assertEqual(first, second)
        self.assertEqual(len(list(cache.glob("*.png"))), 1)

        # 範囲が違えば別の絵になる
        part = waveform.render(source, 3.0, 2.0, 600, 120, cache_dir=cache)
        self.assertNotEqual(first, part)
        self.assertEqual(len(list(cache.glob("*.png"))), 2)

    def test_playback_wav_keeps_the_high_frequencies(self):
        """試し聴きの音が高域を捨てていないこと。

        22050Hz にすると表せるのは 11025Hz までで、**イコライザの 16kHz バンドが
        一切聞こえなくなる**。音を作る画面で触っているものが聞こえないのでは意味がない。
        """
        from bgm_tool import waveform

        source = _make_tone(self.sources, 10, ".ogg")
        wav = waveform.extract_wav(source, self.tmp / "play.wav", start=4.0, duration=3.0)

        self.assertAlmostEqual(audio.probe_duration(wav), 3.0, delta=0.3)
        self.assertEqual(_channels(wav), 1, "確認用なのでモノラルまで落とす")

        stream = [s for s in audio.probe(wav)["streams"] if s["codec_type"] == "audio"][0]
        rate = int(stream["sample_rate"])
        self.assertGreaterEqual(
            rate // 2,
            16000,
            f"上限 {rate // 2}Hz では 16kHz バンドを聞き取れない",
        )

    def test_loop_seam_wav_joins_the_tail_and_the_head(self):
        """繋ぎ目の試聴が「終わり → 頭」を本当に繋いでいること。"""
        from bgm_tool import waveform

        source = _make_tone(self.sources, 20, ".ogg")
        seam = waveform.extract_loop_seam_wav(
            source, self.tmp / "seam.wav", start=2.0, end=18.0, seam_seconds=3.0
        )
        # 3 秒 + 3 秒
        self.assertAlmostEqual(audio.probe_duration(seam), 6.0, delta=0.4)
        self.assertEqual(_channels(seam), 1)

    def test_loop_seam_applies_the_fades(self):
        """フェードを掛けずに繋ぐと、実機と違う繋ぎ目を聞くことになる。"""
        from bgm_tool import waveform

        source = _make_tone(self.sources, 20, ".ogg")
        plain = waveform.extract_loop_seam_wav(
            source, self.tmp / "seam_plain.wav", start=0.0, end=20.0, seam_seconds=3.0
        )
        faded = waveform.extract_loop_seam_wav(
            source,
            self.tmp / "seam_faded.wav",
            start=0.0,
            end=20.0,
            fade_in=2.0,
            fade_out=2.0,
            seam_seconds=3.0,
        )
        # 繋ぎ目（前半の終わり = 2〜3 秒あたり）が、フェードありでは小さくなる
        self.assertLess(
            _mean_volume_db(faded, start=2.0, duration=1.0),
            _mean_volume_db(plain, start=2.0, duration=1.0) - 3.0,
            "フェードアウトが繋ぎ目に効いていない",
        )
        # 後半（頭側）の入りも小さくなる
        self.assertLess(
            _mean_volume_db(faded, start=3.0, duration=1.0),
            _mean_volume_db(plain, start=3.0, duration=1.0) - 3.0,
            "フェードインが繋ぎ目に効いていない",
        )

    def test_loudness_measurement_tracks_the_actual_level(self):
        """LUFS が実際の音量に追随すること（固定値を返していないこと）。"""
        source = _make_tone(self.sources, 5, ".wav")
        loud = self.tmp / "loud.ogg"
        quiet = self.tmp / "quiet_for_lufs.ogg"
        audio.convert_to_ogg(source, loud, audio.AudioOptions(mono=False))
        audio.convert_to_ogg(source, quiet, audio.AudioOptions(volume=0.25, mono=False))

        loud_lufs = audio.measure_loudness(loud)
        quiet_lufs = audio.measure_loudness(quiet)
        # 0.25 倍はおよそ -12dB
        self.assertAlmostEqual(quiet_lufs - loud_lufs, -12.0, delta=1.5)

    def test_loudness_of_silence_is_rejected(self):
        """無音は -inf になる。数値として扱えないので弾くこと。"""
        silence = self.sources / "silence.wav"
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-t",
                "3",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                str(silence),
            ],
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        with self.assertRaises(audio.AudioError):
            audio.measure_loudness(silence)

    def _band_db(self, path: Path, low: float, high: float) -> float:
        """ある帯域だけの音量。EQ が狙った帯域に効いているかの実測に使う。"""
        center = (low * high) ** 0.5
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()),
                "-hide_banner",
                "-i",
                str(path),
                "-af",
                f"bandpass=f={center:.0f}:width_type=h:w={high - low},volumedetect",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            timeout=120,
        )
        text = result.stderr.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if "mean_volume:" in line:
                return float(line.split("mean_volume:")[1].strip().split(" ")[0])
        raise RuntimeError(f"mean_volume を取得できません:\n{text}")

    def _make_noise(self, seconds: int = 8) -> Path:
        """全帯域を含む素材。正弦波では EQ の効きを測れない。"""
        path = self.sources / "noise.wav"
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"anoisesrc=d={seconds}:c=white:a=0.5",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(path),
            ],
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return path

    def test_equalizer_only_moves_the_targeted_band(self):
        """EQ が狙った帯域だけを動かすこと（全体の音量を変えているだけではない）。"""
        from bgm_tool import equalizer as eq_module

        source = self._make_noise()
        plain = self.tmp / "eq_plain.ogg"
        shaped = self.tmp / "eq_shaped.ogg"
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            graphic=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -12.0, -12.0),
        )
        audio.convert_to_ogg(source, plain, audio.AudioOptions(mono=False))
        audio.convert_to_ogg(
            source, shaped, audio.AudioOptions(mono=False, equalizer=settings)
        )

        # 高域は確かに落ちている
        self.assertLess(
            self._band_db(shaped, 8000, 12000),
            self._band_db(plain, 8000, 12000) - 4.0,
            "高域が落ちていない",
        )
        # 中域は素通し（全体を小さくしているだけではない）
        self.assertAlmostEqual(
            self._band_db(shaped, 800, 1200),
            self._band_db(plain, 800, 1200),
            delta=1.0,
            msg="狙っていない中域まで動いている",
        )

    def test_highpass_actually_cuts_the_low_end(self):
        from bgm_tool import equalizer as eq_module

        source = self._make_noise()
        plain = self.tmp / "hp_plain.ogg"
        cut = self.tmp / "hp_cut.ogg"
        audio.convert_to_ogg(source, plain, audio.AudioOptions(mono=False))
        audio.convert_to_ogg(
            source,
            cut,
            audio.AudioOptions(mono=False, equalizer=eq_module.Equalizer(highpass=120)),
        )

        self.assertLess(
            self._band_db(cut, 40, 90),
            self._band_db(plain, 40, 90) - 3.0,
            "低域カットが効いていない",
        )
        self.assertAlmostEqual(
            self._band_db(cut, 2000, 4000),
            self._band_db(plain, 2000, 4000),
            delta=1.0,
        )

    def test_equalizer_survives_the_whole_generation(self):
        """EQ が実際にパックへ入る .ogg まで届くこと。"""
        from bgm_tool import equalizer as eq_module

        source = self._make_noise()
        addon = self.db.create_addon("EQテスト")
        category = self.db.add_category(addon.id, "テスト")
        song = self.db.add_song(
            category_id=category,
            display_name="ノイズ",
            source_file_path=str(source),
            duration_seconds=audio.probe_duration(source),
        )
        builder.import_song_audio(self.db.load_addon(addon.id), song.slug, source)
        self.db.set_audio_options(addon.id, normalize_loudness=False, mono=False)
        self.db.set_song_equalizer(
            song.id,
            eq_module.Equalizer(
                mode=eq_module.MODE_GRAPHIC,
                graphic=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -12.0, -12.0),
            ),
        )

        result = builder.generate(self.db, self.db.load_addon(addon.id), self.output)
        extracted = self.tmp / "eq_packed"
        with zipfile.ZipFile(result.mcaddon_path) as archive:
            archive.extractall(extracted)
        packed = extracted / "BgmJukeboxRP" / "sounds" / "bgm" / f"{song.slug}.ogg"

        managed = builder.managed_audio_path(self.db.load_addon(addon.id), song)
        self.assertLess(
            self._band_db(packed, 8000, 12000),
            self._band_db(managed, 8000, 12000) - 4.0,
            "パックに入った音に EQ が掛かっていない",
        )
        # 保管ファイルは無傷（非破壊）
        self.assertAlmostEqual(
            self._band_db(managed, 8000, 12000),
            self._band_db(Path(source), 8000, 12000),
            delta=2.0,
        )

    def _make_three_parts(self) -> Path:
        """0-4秒 440Hz / 4-8秒 無音 / 8-12秒 880Hz を繋いだ素材。"""
        path = self.sources / "parts.wav"
        result = subprocess.run(
            [
                str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=4",
                "-f", "lavfi", "-i", "sine=frequency=880:duration=4",
                "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1",
                "-ar", "44100", "-ac", "1", str(path),
            ],
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return path

    def test_cut_removes_the_middle_and_joins_the_rest(self):
        """カットが本当に真ん中を取り除いて繋いでいること。"""
        source = self._make_three_parts()
        self.assertAlmostEqual(audio.probe_duration(source), 12.0, delta=0.3)

        out = self.tmp / "cut.ogg"
        audio.convert_to_ogg(
            source, out, audio.AudioOptions(mono=False, cuts=((4.0, 8.0),))
        )
        self.assertAlmostEqual(audio.probe_duration(out), 8.0, delta=0.3)

        # 前後の音は両方残っている
        self.assertGreater(self._band_db(out, 400, 480), -40.0)
        self.assertGreater(self._band_db(out, 840, 920), -40.0)
        # 繋ぎ目に無音が残っていない（真ん中 1 秒に音がある）
        self.assertGreater(
            _mean_volume_db(out, start=3.5, duration=1.0), -40.0, "繋ぎ目に無音が残っている"
        )

    def test_multiple_cuts_with_range_and_fade(self):
        source = self._make_three_parts()
        out = self.tmp / "cut_multi.ogg"
        options = audio.AudioOptions(
            mono=False, start=1.0, end=11.0, cuts=((4.0, 6.0), (7.0, 9.0)), fade_out=1.0
        )
        self.assertEqual(options.effective_duration(12.0), 6.0)
        audio.convert_to_ogg(source, out, options)
        self.assertAlmostEqual(audio.probe_duration(out), 6.0, delta=0.3)

    def test_parallel_board_runs_and_keeps_duration(self):
        """並列の板（asplit+amix）を実際に ffmpeg へ通す。長さは変わらないはず。"""
        source = _make_tone(self.sources, 4, ".wav")
        parallel = (
            (effects.new_node("compress", amount=50),),
            (effects.new_node("reverb", variant=effects.REVERB_ROOM, amount=50),) + tuple(
                effects.replace(effects.new_node(k), enabled=False)
                for k in effects.BOARD_KINDS
                if k not in ("compress", "reverb")
            ),
        )
        fx = effects.Effects(board=parallel)
        out = self.tmp / "parallel.ogg"
        audio.convert_to_ogg(source, out, audio.AudioOptions(mono=False, effects=fx))
        self.assertTrue(audio.is_bedrock_ready_ogg(out))
        self.assertAlmostEqual(audio.probe_duration(out), 4.0, delta=0.3)
        self.assertGreater(_mean_volume_db(out), -50.0, "並列で混ぜたら無音になっている")

    def test_parallel_board_combined_with_cuts(self):
        """カットと並列の板を同時に使っても両方効くこと（filter_complex を共有する経路）。"""
        source = self._make_three_parts()
        first_group = ("compress", "distortion", "chorus", "flanger")
        second_group = ("phaser", "tremolo", "reverb")

        def _make(kind, enabled):
            params = {"amount": 50} if kind in ("compress", "reverb") else {}
            if kind == "reverb":
                params["variant"] = effects.REVERB_ROOM
            return effects.replace(effects.new_node(kind, **params), enabled=enabled)

        parallel = (
            tuple(_make(k, k == "compress") for k in first_group),
            tuple(_make(k, k == "reverb") for k in second_group),
        )
        fx = effects.Effects(board=parallel)
        out = self.tmp / "parallel_cut.ogg"
        audio.convert_to_ogg(
            source, out, audio.AudioOptions(mono=False, cuts=((4.0, 8.0),), effects=fx)
        )
        self.assertAlmostEqual(audio.probe_duration(out), 8.0, delta=0.3)

    def test_cut_duration_lands_in_the_catalog(self):
        """カット後の長さがカタログに入ること（ループがずれないため）。"""
        source = self._make_three_parts()
        addon = self.db.create_addon("カットテスト")
        category = self.db.add_category(addon.id, "テスト")
        song = self.db.add_song(
            category_id=category,
            display_name="三部作",
            source_file_path=str(source),
            duration_seconds=audio.probe_duration(source),
        )
        builder.import_song_audio(self.db.load_addon(addon.id), song.slug, source)
        self.db.set_audio_options(addon.id, normalize_loudness=False, mono=False)
        self.db.set_song_edit(song.id, cuts=[(4.0, 8.0)])

        result = builder.generate(self.db, self.db.load_addon(addon.id), self.output)
        with zipfile.ZipFile(result.mcaddon_path) as archive:
            catalog = json.loads(archive.read("BgmJukeboxBP/data/bgm_catalog.json"))
        written = catalog["categories"][0]["songs"][0]["duration_seconds"]
        self.assertAlmostEqual(written, 8.0, delta=0.5, msg="カット前の長さのままになっている")

    def test_band_levels_are_measured_in_one_pass(self):
        """バンドごとのレベルが 1 回の ffmpeg で全部取れること。"""
        from bgm_tool import waveform
        from bgm_tool.equalizer import GRAPHIC_FREQUENCIES

        # 1kHz の正弦波なら、その帯域が一番大きくなるはず。
        source = _make_tone(self.sources, 5, ".wav")
        levels = waveform.measure_band_levels(source, GRAPHIC_FREQUENCIES)
        self.assertEqual(len(levels), len(GRAPHIC_FREQUENCIES))

        loudest = levels.index(max(levels))
        # _make_tone は 440Hz なので 500Hz のバンドが最大になる
        self.assertEqual(
            GRAPHIC_FREQUENCIES[loudest],
            500,
            f"440Hz の音で最大になったのが {GRAPHIC_FREQUENCIES[loudest]}Hz: {levels}",
        )

    def test_waveform_reflects_the_equalizer(self):
        """波形も EQ を掛けた結果になること（触っているものが目に見えるように）。"""
        from bgm_tool import equalizer as eq_module
        from bgm_tool import waveform

        source = self._make_noise()
        cache = self.tmp / "wave_eq"
        plain = waveform.render(source, 0.0, 5.0, 400, 120, cache_dir=cache)
        shaped = waveform.render(
            source, 0.0, 5.0, 400, 120, cache_dir=cache,
            filter_chain=eq_module.Equalizer(highpass=120).filter_chain(),
        )
        self.assertNotEqual(plain, shaped, "EQ がキャッシュの鍵に入っていない")
        self.assertNotEqual(plain.read_bytes(), shaped.read_bytes(), "波形が変わっていない")

    def test_spectrum_png_is_rendered(self):
        from bgm_tool import waveform

        source = _make_tone(self.sources, 5, ".ogg")
        png = waveform.render_spectrum(
            source, 0.0, 5.0, 400, 160, cache_dir=self.tmp / "spectrum"
        )
        self.assertTrue(png.is_file())
        self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_broken_file_raises_instead_of_producing_garbage(self):
        broken = self.sources / "broken.mp3"
        broken.write_bytes(b"this is not audio" * 32)

        with self.assertRaises(audio.AudioError):
            audio.probe_duration(broken)
        with self.assertRaises(audio.AudioError):
            audio.convert_to_ogg(broken, self.tmp / "broken.ogg")
        self.assertFalse((self.tmp / "broken.ogg").exists(), "失敗時に中途半端なファイルを残さない")


if __name__ == "__main__":
    unittest.main()
