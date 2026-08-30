package com.takosasi.bgmjukeboxtool.ui.songedit

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.takosasi.bgmjukeboxtool.core.audio.AdjustmentClamp
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.SongEntity
import kotlinx.coroutines.launch
import kotlin.math.abs

/**
 * 曲の手動微調整画面（FR-12/13）のViewModel。SongDaoに単曲観測クエリが無いため、
 * 一覧のような継続監視はせず、開いたときに1回ロードして保持するだけの単純な形にしている。
 */
class SongEditViewModel(application: Application) : AndroidViewModel(application) {
    private val db = AppDatabase.get(application)

    var song by mutableStateOf<SongEntity?>(null)
        private set

    fun load(songId: Long) {
        viewModelScope.launch { song = db.songDao().get(songId) }
    }

    /** 保存前に必ずクランプを通す（ループ終了≤開始や範囲外を弾く、FR-13の必須要件）。 */
    fun saveAdjustments(trimStart: Double, trimEnd: Double, loopStart: Double, loopEnd: Double) {
        val current = song ?: return
        viewModelScope.launch {
            val (clampedTrimStart, clampedTrimEnd) =
                AdjustmentClamp.clampTrim(trimStart, trimEnd, current.durationSeconds)
            val (clampedLoopStart, clampedLoopEnd) =
                AdjustmentClamp.clampLoop(loopStart, loopEnd, clampedTrimStart, clampedTrimEnd)
            val trimEndOrNull =
                if (abs(clampedTrimEnd - current.durationSeconds) < 0.01) null else clampedTrimEnd

            val updated = current.copy(
                trimStartSeconds = clampedTrimStart,
                trimEndSeconds = trimEndOrNull,
                loopStartSeconds = clampedLoopStart,
                loopEndSeconds = clampedLoopEnd,
            )
            db.songDao().update(updated)
            song = updated
        }
    }
}
