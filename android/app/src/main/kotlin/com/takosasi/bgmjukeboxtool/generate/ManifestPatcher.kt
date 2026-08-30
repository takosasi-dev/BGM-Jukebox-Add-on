package com.takosasi.bgmjukeboxtool.generate

import com.takosasi.bgmjukeboxtool.core.SemVer
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * ステージング済みテンプレートの `manifest.json`/`.lang` を、プロジェクト固有の値
 * （固定UUID・生成のたびに進むversion）でその場パッチする。
 *
 * UUID自体はここでは生成しない（プロジェクト作成時にUI側が確定させたものをそのまま使う）。
 * min_engine_version・依存の module_name エントリなど、ここで触れない項目はテンプレートの
 * ままにする。
 */
object ManifestPatcher {
    private fun versionArray(version: SemVer) = JSONArray(listOf(version.major, version.minor, version.patch))

    fun patchBpManifest(
        file: File,
        headerUuid: String,
        dataModuleUuid: String,
        scriptModuleUuid: String,
        rpHeaderUuid: String,
        version: SemVer,
    ) {
        val root = JSONObject(file.readText())

        root.getJSONObject("header").apply {
            put("uuid", headerUuid)
            put("version", versionArray(version))
        }

        val modules = root.getJSONArray("modules")
        for (i in 0 until modules.length()) {
            val module = modules.getJSONObject(i)
            when (module.optString("type")) {
                "data" -> module.put("uuid", dataModuleUuid)
                "script" -> module.put("uuid", scriptModuleUuid)
            }
            module.put("version", versionArray(version))
        }

        // dependenciesのうち、bare uuid(=RP参照)を持つエントリだけを差し替える。
        // module_name ベースの依存（@minecraft/server等）はテンプレートのまま触らない。
        root.optJSONArray("dependencies")?.let { deps ->
            for (i in 0 until deps.length()) {
                val dep = deps.getJSONObject(i)
                if (dep.has("uuid")) {
                    dep.put("uuid", rpHeaderUuid)
                    dep.put("version", versionArray(version))
                }
            }
        }

        file.writeText(root.toString(2))
    }

    fun patchRpManifest(
        file: File,
        headerUuid: String,
        resourcesModuleUuid: String,
        version: SemVer,
    ) {
        val root = JSONObject(file.readText())

        root.getJSONObject("header").apply {
            put("uuid", headerUuid)
            put("version", versionArray(version))
        }

        val modules = root.getJSONArray("modules")
        for (i in 0 until modules.length()) {
            val module = modules.getJSONObject(i)
            if (module.optString("type") == "resources") {
                module.put("uuid", resourcesModuleUuid)
            }
            module.put("version", versionArray(version))
        }

        file.writeText(root.toString(2))
    }

    /**
     * `pack.name=`/`pack.description=` を見つけて置換、無ければ末尾に追記する。
     * 他の翻訳キー（アイテム名等）は一切変更しない。
     */
    fun patchLang(file: File, packNameLine: String, packDescriptionLine: String) {
        val lines = file.readText().lines().toMutableList()
        var nameReplaced = false
        var descriptionReplaced = false
        for (i in lines.indices) {
            when {
                lines[i].startsWith("pack.name=") -> {
                    lines[i] = packNameLine
                    nameReplaced = true
                }
                lines[i].startsWith("pack.description=") -> {
                    lines[i] = packDescriptionLine
                    descriptionReplaced = true
                }
            }
        }
        if (!nameReplaced) lines += packNameLine
        if (!descriptionReplaced) lines += packDescriptionLine
        file.writeText(lines.joinToString("\n"))
    }
}
