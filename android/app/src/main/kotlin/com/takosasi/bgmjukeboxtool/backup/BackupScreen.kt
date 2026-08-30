package com.takosasi.bgmjukeboxtool.backup

import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import kotlinx.coroutines.launch

/**
 * バックアップ画面（FR-24〜26）。エクスポート/インポートボタンと、未バックアップ警告バナー。
 *
 * SAFのファイル選択(CreateDocument/OpenDocument)自体は Activity 側の
 * `rememberLauncherForActivityResult` が必要なため、このComposableの外（呼び出し元）で
 * 起動してもらう。呼び出し元は選んだUriを受け取ったら [pickExportDestination]/[pickImportSource]
 * に渡した継続を解決する形で橋渡しする（例: CompletableDeferredを1個持たせておき、
 * ランチャーのコールバックでcompleteする）。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BackupScreen(
    projectId: Long,
    pickExportDestination: suspend () -> Uri?,
    pickImportSource: suspend () -> Uri?,
    onImported: (Result<Long>) -> Unit = {},
    onBack: () -> Unit,
) {
    val context = LocalContext.current
    val db = remember { AppDatabase.get(context) }
    val scope = rememberCoroutineScope()

    val projectWithCategories by db.projectDao().observeWithCategories(projectId).collectAsState(initial = null)
    val project = projectWithCategories?.project

    var statusMessage by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(project?.name ?: "バックアップ") },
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
            if (project != null && !project.backupReminderDismissed) {
                Card {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("端末やアプリを消すとこのプロジェクトは失われます。バックアップを取ることをおすすめします。")
                        TextButton(onClick = {
                            scope.launch { db.projectDao().update(project.copy(backupReminderDismissed = true)) }
                        }) {
                            Text("今後表示しない")
                        }
                    }
                }
            }

            Button(
                enabled = !busy,
                onClick = {
                    scope.launch {
                        busy = true
                        statusMessage = null
                        val destination = pickExportDestination()
                        if (destination != null) {
                            val result = ProjectExporter.export(context, projectId, destination)
                            statusMessage = if (result.isSuccess) {
                                "エクスポートしました。"
                            } else {
                                "エクスポートに失敗しました: ${result.exceptionOrNull()?.message}"
                            }
                        }
                        busy = false
                    }
                },
            ) {
                Text("プロジェクトをエクスポート")
            }

            Button(
                enabled = !busy,
                onClick = {
                    scope.launch {
                        busy = true
                        statusMessage = null
                        val source = pickImportSource()
                        if (source != null) {
                            val result = ProjectImporter.import(context, source)
                            statusMessage = if (result.isSuccess) {
                                "インポートしました。"
                            } else {
                                "インポートに失敗しました: ${result.exceptionOrNull()?.message}"
                            }
                            onImported(result)
                        }
                        busy = false
                    }
                },
            ) {
                Text("プロジェクトをインポート")
            }

            statusMessage?.let { message ->
                Text(message, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}
