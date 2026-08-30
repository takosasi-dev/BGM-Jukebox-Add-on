<#
.SYNOPSIS
    addon/ の BP・RP を 1 つの .mcaddon にまとめて dist/ へ出力する。

.DESCRIPTION
    生成ツール（tool/）を使わずに、リポジトリの内容そのままを配布したいとき用。
    一時フォルダで組み立て、全工程が成功したときだけ dist/ へコピーする
    （途中で失敗しても dist/ に壊れた .mcaddon を残さない）。
#>
[CmdletBinding()]
param(
    [string]$OutputName = 'BGMJukebox'
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$addon = Join-Path $root 'addon'
$dist = Join-Path $root 'dist'

$packs = @('BgmJukeboxBP', 'BgmJukeboxRP')
$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("bgmjb_pack_" + [guid]::NewGuid().ToString('N'))

try {
    New-Item -ItemType Directory -Force -Path $stage | Out-Null
    foreach ($pack in $packs) {
        Copy-Item (Join-Path $addon $pack) -Destination (Join-Path $stage $pack) -Recurse
    }

    # Compress-Archive はエントリ名の区切りに \ を使う（zip の仕様は / ）ため使わない。
    # 空フォルダのエントリも混ぜず、ファイルだけを / 区切りで詰める。
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    # Get-ChildItem にワイルドカード入りのパスと -Recurse を同時に渡すと
    # 何も返らないので、パックごとに明示して集める。
    # また @() で包まないと、0 件のとき foreach が $null で 1 周してしまう（PS 5.1）。
    $files = @()
    foreach ($pack in $packs) {
        $files += Get-ChildItem (Join-Path $stage $pack) -Recurse -File
    }
    $files = @($files | Sort-Object FullName)
    if ($files.Count -eq 0) { throw "梱包対象のファイルがありません。" }

    $zip = Join-Path $stage 'out.zip'
    # 列挙型は型リテラルで書くと Windows PowerShell 5.1 で型解決に失敗することがあるので、
    # 文字列を渡して暗黙変換させる。
    $archive = [System.IO.Compression.ZipFile]::Open($zip, 'Create')
    try {
        $prefix = $stage + [System.IO.Path]::DirectorySeparatorChar
        foreach ($file in $files) {
            $entryName = $file.FullName.Substring($prefix.Length) -replace '\\', '/'
            [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive, $file.FullName, $entryName, 'Optimal')
        }
    } finally {
        $archive.Dispose()
    }
    Write-Host "  $($files.Count) ファイルを梱包しました"

    New-Item -ItemType Directory -Force -Path $dist | Out-Null
    $target = Join-Path $dist "$OutputName.mcaddon"
    if (Test-Path $target) { Remove-Item $target -Force }
    Copy-Item $zip -Destination $target

    Write-Host "wrote $target"
} finally {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
}
