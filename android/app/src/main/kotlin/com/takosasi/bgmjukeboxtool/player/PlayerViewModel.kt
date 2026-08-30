package com.takosasi.bgmjukeboxtool.player

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.SongEntity
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * 再生プレビュー画面の状態（FR-14/15）。
 *
 * loopBounds は「現在有効なループ試聴の始点・終点（秒）」。曲の loopStartSeconds/
 * loopEndSeconds が両方 non-null なら初期値としてセットするが、[PlayerViewModel.setLoopBounds]
 * で上書きできる。編集画面と組み合わせて使う呼び出し元が、スライダー操作のたびに
 * 最新値を流し込めるようにするため（このViewModel自身は編集画面を持たない）。
 */
data class PlayerUiState(
    val song: SongEntity? = null,
    val isPlaying: Boolean = false,
    val positionMs: Long = 0L,
    val durationMs: Long = 0L,
    val loopPreviewEnabled: Boolean = false,
    val loopBounds: Pair<Double, Double>? = null,
    val error: String? = null,
)

/**
 * ExoPlayer で曲の原本（source/配下）を再生するだけの薄いViewModel。
 * ループ試聴（FR-15）はExoPlayerに無いA→Bループを、ポーリングで自前実装する。
 */
class PlayerViewModel(application: Application) : AndroidViewModel(application) {
    private val db = AppDatabase.get(application)
    private val player = ExoPlayer.Builder(application).build()

    private val _uiState = MutableStateFlow(PlayerUiState())
    val uiState: StateFlow<PlayerUiState> = _uiState.asStateFlow()

    private var loadedSongId: Long? = null

    init {
        player.addListener(object : Player.Listener {
            override fun onIsPlayingChanged(isPlaying: Boolean) {
                _uiState.update { it.copy(isPlaying = isPlaying) }
            }
        })

        // ponytail: 200msポーリングでシークバー更新とループ点チェックを兼ねる。
        // Player.Listener.onEvents でも同じことはできるが、A→Bループの「いま何ms目か」を
        // 定期的に見に行く処理そのものは結局ポーリングになるので、素直な1本のループにまとめた。
        viewModelScope.launch {
            while (isActive) {
                delay(200)
                val position = player.currentPosition.coerceAtLeast(0)
                val duration = player.duration.coerceAtLeast(0)
                _uiState.update { it.copy(positionMs = position, durationMs = duration) }

                val state = _uiState.value
                val bounds = state.loopBounds
                if (state.loopPreviewEnabled && bounds != null) {
                    val (_, endSeconds) = bounds
                    val endMs = (endSeconds * 1000).toLong()
                    if (position >= endMs) {
                        seekToLoopStart()
                    }
                }
            }
        }
    }

    /** songId の曲を読み込む。project.json 復元後の音源は無いので、常に projectId 配下の source/ を見る。 */
    fun load(projectId: Long, songId: Long) {
        if (loadedSongId == songId) return
        loadedSongId = songId
        viewModelScope.launch {
            val song = db.songDao().get(songId)
            if (song == null) {
                _uiState.update { it.copy(error = "曲が見つかりません（削除された可能性があります）") }
                return@launch
            }
            if (song.sourceFileName.isBlank()) {
                _uiState.update { it.copy(song = song, error = "音声データが未取り込みです") }
                return@launch
            }
            val file = File(getApplication<Application>().filesDir, "projects/$projectId/source/${song.sourceFileName}")
            if (!file.exists()) {
                _uiState.update { it.copy(song = song, error = "音声ファイルが見つかりません") }
                return@launch
            }

            val initialBounds = if (song.loopStartSeconds != null && song.loopEndSeconds != null) {
                song.loopStartSeconds to song.loopEndSeconds
            } else {
                null
            }
            _uiState.update { it.copy(song = song, error = null, loopBounds = initialBounds, loopPreviewEnabled = false) }

            player.setMediaItem(MediaItem.fromUri(Uri.fromFile(file)))
            player.prepare()
        }
    }

    fun togglePlayPause() {
        if (player.isPlaying) player.pause() else player.play()
    }

    fun seekTo(positionMs: Long) {
        player.seekTo(positionMs)
    }

    /** ループ試聴のON/OFF。ONにした瞬間、始点へ飛んで聴き始められるようにする。 */
    fun setLoopPreviewEnabled(enabled: Boolean) {
        if (enabled && _uiState.value.loopBounds == null) return
        _uiState.update { it.copy(loopPreviewEnabled = enabled) }
        if (enabled) seekToLoopStart()
    }

    /**
     * 呼び出し元（編集画面など）が最新のループ点を反映させるためのセッター。
     * どちらか片方でも null なら試聴不可としてOFFに戻す。
     */
    fun setLoopBounds(startSeconds: Double?, endSeconds: Double?) {
        val bounds = if (startSeconds != null && endSeconds != null) startSeconds to endSeconds else null
        _uiState.update {
            it.copy(
                loopBounds = bounds,
                loopPreviewEnabled = it.loopPreviewEnabled && bounds != null,
            )
        }
    }

    private fun seekToLoopStart() {
        val startSeconds = _uiState.value.loopBounds?.first ?: return
        player.seekTo((startSeconds * 1000).toLong())
    }

    override fun onCleared() {
        super.onCleared()
        player.release()
    }
}
