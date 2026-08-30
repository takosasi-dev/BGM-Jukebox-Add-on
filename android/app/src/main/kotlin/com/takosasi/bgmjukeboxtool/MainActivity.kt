package com.takosasi.bgmjukeboxtool

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import com.takosasi.bgmjukeboxtool.ui.BgmJukeboxNavGraph
import com.takosasi.bgmjukeboxtool.ui.theme.BgmJukeboxTheme

/**
 * エントリーポイント。画面遷移は ui.BgmJukeboxNavGraph
 * （プロジェクト一覧 → プロジェクト詳細[カテゴリ/曲管理] → 曲の微調整）へ委譲する。
 * 再生プレビュー/生成/バックアップは別担当領域のため、ここではまだナビゲーション先を持たない。
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            BgmJukeboxTheme {
                BgmJukeboxNavGraph()
            }
        }
    }
}
