package com.takosasi.bgmjukeboxtool.core

/**
 * ラウドネス正規化のターゲット値。PC版 tool/bgm_tool/audio.py の
 * `loudnorm=I=-16:TP=-1.5:LRA=11` と完全に一致させること（NFR-02）。
 * PC版生成の曲とAndroid版生成の曲を混在運用しても音量差が出ないようにするための値。
 */
object LoudnessTarget {
    /** 統合ラウドネス目標（LUFS）。放送向け既定の -24 LUFS はBGMには静かすぎるため、
     *  音楽配信で一般的な -16 LUFS に寄せる（PC版と同じ）。 */
    const val TARGET_LUFS = -16.0

    /** True Peak 上限（dBTP）。 */
    const val TARGET_TRUE_PEAK_DBTP = -1.5

    /** ラウドネスレンジ（LU）。 */
    const val TARGET_LRA = 11.0
}
