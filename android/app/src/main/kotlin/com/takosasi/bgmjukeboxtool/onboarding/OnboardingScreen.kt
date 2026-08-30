package com.takosasi.bgmjukeboxtool.onboarding

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/**
 * 初回起動時だけ表示する使い方ガイド（曲の取り込み〜生成までの3手順）。
 * [TutorialPrefs] のフラグで一度見たら以降は出さない。
 */
@Composable
fun OnboardingScreen(onFinish: () -> Unit) {
    Scaffold { padding ->
        Column(
            modifier = Modifier.fillMaxSize().padding(padding).padding(24.dp),
            verticalArrangement = Arrangement.Center,
        ) {
            Text("BGMジュークボックス生成ツールへようこそ", style = MaterialTheme.typography.headlineSmall)
            Spacer(modifier = Modifier.height(24.dp))
            OnboardingStep("1. プロジェクトを作成", "曲をまとめる単位です。一覧画面の「＋」から作成できます。")
            OnboardingStep("2. カテゴリと曲を追加", "「＋カテゴリ」でグループを作り、「＋ 曲を追加」からMP3/WAV/OGG/FLACを取り込めます。")
            OnboardingStep("3. 「生成」ボタンで書き出し", "画面右上の「生成」を押すとMinecraftアドオン（.mcaddon）が作られます。完了は通知でお知らせします。")
            Spacer(modifier = Modifier.height(24.dp))
            Button(onClick = onFinish, modifier = Modifier.fillMaxWidth()) { Text("はじめる") }
        }
    }
}

@Composable
private fun OnboardingStep(title: String, description: String) {
    Column(modifier = Modifier.padding(vertical = 8.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        Text(description, style = MaterialTheme.typography.bodyMedium)
    }
}
