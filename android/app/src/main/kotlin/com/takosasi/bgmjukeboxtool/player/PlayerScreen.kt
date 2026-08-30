package com.takosasi.bgmjukeboxtool.player

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel

/**
 * 再生プレビュー画面（FR-14/15）。曲の原本を再生し、ループ点があれば試聴モードで
 * 継ぎ目を繰り返し確認できる。ナビゲーションへの組み込みは呼び出し元の責務。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlayerScreen(
    projectId: Long,
    songId: Long,
    onBack: () -> Unit,
    viewModel: PlayerViewModel = viewModel(),
) {
    val state by viewModel.uiState.collectAsState()

    LaunchedEffect(projectId, songId) {
        viewModel.load(projectId, songId)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(state.song?.displayName ?: "再生プレビュー") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "戻る")
                    }
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .padding(padding)
                .fillMaxWidth()
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            state.error?.let { message ->
                Text(message, color = MaterialTheme.colorScheme.error)
            }

            val durationMs = state.durationMs.coerceAtLeast(1L)
            Slider(
                value = state.positionMs.toFloat().coerceIn(0f, durationMs.toFloat()),
                valueRange = 0f..durationMs.toFloat(),
                onValueChange = { viewModel.seekTo(it.toLong()) },
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(formatMs(state.positionMs))
                Text("/")
                Text(formatMs(state.durationMs))
            }

            TextButton(onClick = { viewModel.togglePlayPause() }) {
                Text(if (state.isPlaying) "一時停止" else "再生")
            }

            HorizontalDivider()

            val loopAvailable = state.loopBounds != null
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(
                    checked = state.loopPreviewEnabled,
                    onCheckedChange = { viewModel.setLoopPreviewEnabled(it) },
                    enabled = loopAvailable,
                )
                Text("ループ点を試聴")
            }
            if (!loopAvailable) {
                Text(
                    "ループ点が未検出/未設定のため、ループ試聴はできません。",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}

private fun formatMs(ms: Long): String {
    val totalSeconds = ms / 1000
    val minutes = totalSeconds / 60
    val seconds = totalSeconds % 60
    return "%d:%02d".format(minutes, seconds)
}
