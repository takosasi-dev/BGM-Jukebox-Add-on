package com.takosasi.bgmjukeboxtool.ui.projects

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.viewmodel.compose.viewModel
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import com.takosasi.bgmjukeboxtool.ui.EmptyState

/** プロジェクト一覧画面（FR-03の入口）。 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProjectListScreen(
    onOpenProject: (Long) -> Unit,
    vm: ProjectListViewModel = viewModel(),
) {
    val projects by vm.projects.collectAsState()
    var showCreateDialog by remember { mutableStateOf(false) }

    Scaffold(
        topBar = { TopAppBar(title = { Text("プロジェクト一覧") }) },
        floatingActionButton = {
            FloatingActionButton(onClick = { showCreateDialog = true }) {
                Icon(Icons.Default.Add, contentDescription = "新規プロジェクト")
            }
        },
    ) { padding ->
        if (projects.isEmpty()) {
            EmptyState(
                icon = Icons.AutoMirrored.Filled.List,
                title = "まだプロジェクトがありません",
                message = "右下の + から最初のプロジェクトを作成しましょう",
                modifier = Modifier.fillMaxSize().padding(padding),
            )
        } else {
            LazyColumn(modifier = Modifier.fillMaxSize().padding(padding)) {
                items(projects, key = { it.id }) { project ->
                    ProjectRow(
                        project = project,
                        onClick = { onOpenProject(project.id) },
                        onDelete = { vm.deleteProject(project) },
                    )
                }
            }
        }
    }

    if (showCreateDialog) {
        var name by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { showCreateDialog = false },
            title = { Text("新規プロジェクト") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("プロジェクト名") })
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        if (name.isNotBlank()) {
                            vm.createProject(name) { id -> onOpenProject(id) }
                        }
                        showCreateDialog = false
                    },
                ) { Text("作成") }
            },
            dismissButton = { TextButton(onClick = { showCreateDialog = false }) { Text("キャンセル") } },
        )
    }
}

@Composable
private fun ProjectRow(project: ProjectEntity, onClick: () -> Unit, onDelete: () -> Unit) {
    ListItem(
        headlineContent = { Text(project.name) },
        supportingContent = { Text(if (project.generated) "生成済み" else "未生成") },
        trailingContent = {
            IconButton(onClick = onDelete) {
                Icon(Icons.Default.Delete, contentDescription = "削除")
            }
        },
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick),
    )
}
