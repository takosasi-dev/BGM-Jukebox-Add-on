<#
.SYNOPSIS
    開発中の BP/RP を Minecraft 統合版の development パックフォルダへ配備する。

.DESCRIPTION
    コピー先は「フォルダ名」ではなく manifest の UUID で探す。
    .mcaddon をインポートすると `pack(N)` のような別名フォルダに入るため、
    フォルダ名決め打ちだと修正が反映されず「直したのに何も変わらない」になる。

    反映確認は lang の pack.name に版数を入れてあるので、
    ゲーム内のパック一覧の表示名で見るのが早い。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\deploy.ps1
#>
[CmdletBinding()]
param(
    # 既定は development_*_packs。インポート済みパックを直接上書きしたいときは -Installed。
    [switch]$Installed
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$addon = Join-Path $root 'addon'
$comMojang = Join-Path $env:LOCALAPPDATA 'Packages\Microsoft.MinecraftUWP_8wekyb3d8bbwe\LocalState\games\com.mojang'

if (-not (Test-Path $comMojang)) {
    $comMojang = Join-Path $env:APPDATA 'Minecraft Bedrock\Users\Shared\games\com.mojang'
}
if (-not (Test-Path $comMojang)) {
    throw "com.mojang フォルダが見つかりません。Minecraft 統合版がインストールされているか確認してください。"
}

function Get-ManifestUuid {
    param([string]$PackPath)
    $manifest = Get-Content (Join-Path $PackPath 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    return $manifest.header.uuid
}

function Find-TargetByUuid {
    param([string]$SearchRoot, [string]$Uuid)
    if (-not (Test-Path $SearchRoot)) { return $null }
    foreach ($dir in Get-ChildItem $SearchRoot -Directory) {
        $manifestPath = Join-Path $dir.FullName 'manifest.json'
        if (-not (Test-Path $manifestPath)) { continue }
        try {
            $manifest = Get-Content $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        } catch {
            continue
        }
        if ($manifest.header.uuid -eq $Uuid) { return $dir.FullName }
    }
    return $null
}

function Deploy-Pack {
    param([string]$SourcePath, [string]$DevRoot, [string]$InstalledRoot, [string]$DefaultName)

    $uuid = Get-ManifestUuid -PackPath $SourcePath

    $searchRoots = @($DevRoot)
    if ($Installed) { $searchRoots += $InstalledRoot }

    $target = $null
    foreach ($searchRoot in $searchRoots) {
        $target = Find-TargetByUuid -SearchRoot $searchRoot -Uuid $uuid
        if ($target) { break }
    }

    if (-not $target) {
        $target = Join-Path $DevRoot $DefaultName
        Write-Host "  UUID $uuid の既存フォルダが無いので新規作成します: $target"
    }

    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Get-ChildItem $target -Force | Remove-Item -Recurse -Force
    Copy-Item (Join-Path $SourcePath '*') -Destination $target -Recurse -Force
    Write-Host "  -> $target"
}

Write-Host "com.mojang: $comMojang"
Write-Host "BP を配備します"
Deploy-Pack -SourcePath (Join-Path $addon 'BgmJukeboxBP') `
    -DevRoot (Join-Path $comMojang 'development_behavior_packs') `
    -InstalledRoot (Join-Path $comMojang 'behavior_packs') `
    -DefaultName 'BgmJukeboxBP'

Write-Host "RP を配備します"
Deploy-Pack -SourcePath (Join-Path $addon 'BgmJukeboxRP') `
    -DevRoot (Join-Path $comMojang 'development_resource_packs') `
    -InstalledRoot (Join-Path $comMojang 'resource_packs') `
    -DefaultName 'BgmJukeboxRP'

Write-Host ""
Write-Host "配備しました。Minecraft を再起動し、ワールド設定でパックを有効にしてください。"
Write-Host "実機テスト前に 設定 → クリエイター → コンテンツログファイル / コンテンツログGUI を有効にすること。"
