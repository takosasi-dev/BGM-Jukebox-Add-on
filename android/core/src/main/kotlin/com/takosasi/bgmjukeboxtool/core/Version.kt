package com.takosasi.bgmjukeboxtool.core

/**
 * 既存プロジェクトの再生成（FR-20）。UUIDは固定のまま、versionのpatchを自動+1する。
 * 一度も生成していないプロジェクトは 1.0.0 のまま出す。
 */
data class SemVer(val major: Int, val minor: Int, val patch: Int) {
    override fun toString() = "$major.$minor.$patch"
}

fun nextVersion(current: SemVer, everGenerated: Boolean): SemVer =
    if (!everGenerated) current else current.copy(patch = current.patch + 1)
