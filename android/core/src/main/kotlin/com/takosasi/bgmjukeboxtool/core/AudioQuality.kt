package com.takosasi.bgmjukeboxtool.core

/**
 * Vorbis VBRエンコード品質のプリセット。PC版 `bgm_tool/audio.py` の `QUALITY_CHOICES` と
 * 1:1で対応させてある（キー・表示名・目安ビットレートまで同じ）。
 *
 * PC版はffmpegの `-q:a`（0〜10）を使うが、これは内部で
 * `q / 10.0` としてlibvorbisの生のVBR品質（-0.1〜1.0）に変換されているだけ
 * （ffmpeg本体の `libavcodec/libvorbisenc.c` で確認済み）。そのため
 * `-q:a` の値を10で割った数値が、そのままAndroid側 [VorbisEncoder.nativeEncode] の
 * quality引数として使える。
 */
enum class AudioQuality(val key: String, val label: String, val vorbisQuality: Float, val approxKbps: Int) {
    HIGH("high", "高音質（約192kbps）", 0.6f, 192),
    STANDARD("standard", "標準（約160kbps）", 0.5f, 160),
    MEDIUM("medium", "中音質（約128kbps）", 0.4f, 128),
    SMALL("small", "軽量（約110kbps）", 0.3f, 110),
    ;

    companion object {
        val DEFAULT = STANDARD

        fun fromKey(key: String?): AudioQuality = entries.find { it.key == key } ?: DEFAULT
    }
}
