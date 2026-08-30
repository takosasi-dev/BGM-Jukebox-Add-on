package com.takosasi.bgmjukeboxtool.generate

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import java.io.File

/**
 * 生成済み.mcaddonをMinecraftへ直接渡すためのVIEW Intentを作る（Android版だけの導線）。
 * PC版は別端末への転送が要るためこの一手はそもそも存在しない。
 *
 * MIMEタイプ"application/mcaddon"は、.mcworld/.mcpack/.mcaddon配布サイトが
 * ダウンロードリンクのContent-Typeとして広く使っている慣習に合わせた（Minecraft側が
 * これで自身に紐付けている）。実機でのインストール有無・実際の解決先アプリの検証は未実施。
 */
object McaddonOpener {
    private const val MIME_TYPE = "application/mcaddon"

    fun viewIntent(context: Context, file: File): Intent {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, MIME_TYPE)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }
}
