package com.takosasi.bgmjukeboxtool.ui.songedit

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel

/** 曲の手動微調整画面（FR-12/13）：トリム開始/終了・ループ開始/終了の4スライダー。 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SongEditScreen(
    songId: Long,
    onBack: () -> Unit,
    vm: SongEditViewModel = viewModel(),
) {
    LaunchedEffect(songId) { vm.load(songId) }
    val song = vm.song

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(song?.displayName ?: "読み込み中…") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "戻る")
                    }
                },
            )
        },
    ) { padding ->
        if (song == null) {
            Text("読み込み中…", modifier = Modifier.padding(padding))
            return@Scaffold
        }
        val duration = song.durationSeconds.toFloat().coerceAtLeast(0.01f)

        var trimStart by remember(song.id) { mutableStateOf(song.trimStartSeconds.toFloat()) }
        var trimEnd by remember(song.id) {
            mutableStateOf((song.trimEndSeconds ?: song.durationSeconds).toFloat())
        }
        var loopStart by remember(song.id) {
            mutableStateOf((song.loopStartSeconds ?: song.trimStartSeconds).toFloat())
        }
        var loopEnd by remember(song.id) {
            mutableStateOf((song.loopEndSeconds ?: (song.trimEndSeconds ?: song.durationSeconds)).toFloat())
        }

        Column(modifier = Modifier.fillMaxSize().padding(padding).padding(16.dp)) {
            if (!song.silenceDetected) {
                Text(
                    "無音区間が検出できなかったため曲全体を使用しています",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (!song.loopDetected) {
                Text(
                    "ループ点が検出できなかったためループなしとして扱います",
                    style = MaterialTheme.typography.bodySmall,
                )
            }

            Text("トリム開始: %.1f秒".format(trimStart))
            Slider(value = trimStart, onValueChange = { trimStart = it }, valueRange = 0f..duration)

            Text("トリム終了: %.1f秒".format(trimEnd))
            Slider(value = trimEnd, onValueChange = { trimEnd = it }, valueRange = 0f..duration)

            Text("ループ開始: %.1f秒".format(loopStart))
            Slider(value = loopStart, onValueChange = { loopStart = it }, valueRange = 0f..duration)

            Text("ループ終了: %.1f秒".format(loopEnd))
            Slider(value = loopEnd, onValueChange = { loopEnd = it }, valueRange = 0f..duration)

            TextButton(
                onClick = {
                    vm.saveAdjustments(
                        trimStart = trimStart.toDouble(),
                        trimEnd = trimEnd.toDouble(),
                        loopStart = loopStart.toDouble(),
                        loopEnd = loopEnd.toDouble(),
                    )
                },
            ) { Text("保存") }
        }
    }
}
