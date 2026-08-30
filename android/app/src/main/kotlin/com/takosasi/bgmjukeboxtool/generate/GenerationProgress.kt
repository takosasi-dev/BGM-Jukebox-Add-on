package com.takosasi.bgmjukeboxtool.generate

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class GenerationProgressState(
    val projectId: Long,
    val message: String,
    val done: Int,
    val total: Int,
    val indeterminate: Boolean,
)

/**
 * [GenerationService]の進行状況を通知だけでなく画面内にも表示するための共有state。
 * Serviceは単一インスタンスしか同時に走らないため、プロジェクト単位で分ける必要はなく
 * グローバルなnull許容StateFlow1本で足りる。
 */
object GenerationProgress {
    private val _state = MutableStateFlow<GenerationProgressState?>(null)
    val state: StateFlow<GenerationProgressState?> = _state.asStateFlow()

    fun update(value: GenerationProgressState?) {
        _state.value = value
    }
}
