package com.takosasi.bgmjukeboxtool.onboarding

import android.content.Context

/** 初回チュートリアルを見たかどうかのアプリ全体フラグ（[com.takosasi.bgmjukeboxtool.generate.OutputLocationStore]と同じくSharedPreferencesで完結）。 */
object TutorialPrefs {
    private const val PREFS_NAME = "tutorial"
    private const val KEY_SEEN = "has_seen_tutorial"

    fun hasSeenTutorial(context: Context): Boolean =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getBoolean(KEY_SEEN, false)

    fun markTutorialSeen(context: Context) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit().putBoolean(KEY_SEEN, true).apply()
    }
}
