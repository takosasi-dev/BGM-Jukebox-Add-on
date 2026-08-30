<#
.SYNOPSIS
    生成ツールを .exe にビルドし、配布用の zip を作る。

.DESCRIPTION
    テンプレート同期 → PyInstaller → 自己診断 → zip までを一括で行う。
    既定は onedir（フォルダ形式）。起動が速く、配布は zip を渡す形になる。
    -OneFile を付けると単一 .exe になるが、同梱した ffmpeg（約128MB）を
    起動のたびに一時フォルダへ展開するため起動が遅くなる。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tool\build_exe.ps1
    powershell -ExecutionPolicy Bypass -File tool\build_exe.ps1 -OneFile
#>
[CmdletBinding()]
param(
    [switch]$OneFile,
    [switch]$SkipZip,
    # 出力先を変えたいとき（前回の出力が掴まれていて消せない場合など）
    [string]$DistName = 'dist'
)

$ErrorActionPreference = 'Stop'

$toolDir = $PSScriptRoot
$appName = 'BGMアドオン生成ツール'
$distDir = Join-Path $toolDir $DistName
$buildDir = Join-Path $toolDir 'build'

Push-Location $toolDir
try {
    # 起動中の旧版が居ると DLL を掴んだままで dist を消せない。
    # 先に止めておく（止められない場合は理由が分かるように落とす）。
    $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -eq $appName })
    if ($running.Count -gt 0) {
        Write-Host "起動中の $appName を $($running.Count) 件停止します" -ForegroundColor Yellow
        foreach ($proc in $running) {
            try {
                Stop-Process -Id $proc.Id -Force -ErrorAction Stop
            } catch {
                throw "$appName (PID $($proc.Id)) を停止できませんでした。" +
                      "タスクマネージャーで終了させるか、-DistName で別の出力先を指定してください。"
            }
        }
        Start-Sleep -Seconds 1
    }
    $vendor = Join-Path $toolDir 'vendor\ffmpeg'
    if (-not (Test-Path (Join-Path $vendor 'ffmpeg.exe'))) {
        Write-Warning "vendor\ffmpeg に ffmpeg.exe がありません。変換機能が動かない exe になります。"
    }

    Write-Host "=== テンプレート同期 ===" -ForegroundColor Cyan
    python sync_templates.py
    if ($LASTEXITCODE -ne 0) { throw "sync_templates.py が失敗しました。" }

    Write-Host ""
    Write-Host "=== PyInstaller ===" -ForegroundColor Cyan
    if ($OneFile) { $env:BGMJB_ONEFILE = '1' } else { Remove-Item Env:\BGMJB_ONEFILE -ErrorAction SilentlyContinue }
    foreach ($d in @($distDir, $buildDir)) {
        if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
    }
    python -m PyInstaller build.spec --noconfirm --distpath $distDir --workpath $buildDir
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller が失敗しました。" }

    if ($OneFile) {
        $exePath = Join-Path $distDir "$appName.exe"
        $payloadRoot = $distDir
    } else {
        $exePath = Join-Path $distDir "$appName\$appName.exe"
        $payloadRoot = Join-Path $distDir $appName
    }
    if (-not (Test-Path -LiteralPath $exePath)) { throw "exe が出来ていません: $exePath" }

    $sizeMb = [math]::Round((Get-ChildItem $payloadRoot -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
    Write-Host ""
    Write-Host "=== 自己診断 ===" -ForegroundColor Cyan
    $proc = Start-Process -FilePath $exePath -ArgumentList '--selftest' -PassThru -Wait
    $report = Join-Path $env:LOCALAPPDATA 'BgmJukeboxAddonTool\selftest.txt'
    if (Test-Path -LiteralPath $report) { Get-Content -LiteralPath $report -Encoding UTF8 }
    if ($proc.ExitCode -ne 0) { throw "自己診断に失敗しました。上の [NG] を確認してください。" }

    if (-not $SkipZip -and -not $OneFile) {
        Write-Host ""
        Write-Host "=== 配布用 zip ===" -ForegroundColor Cyan
        Add-Type -AssemblyName System.IO.Compression
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zipPath = Join-Path $distDir "$appName.zip"
        if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
        $archive = [System.IO.Compression.ZipFile]::Open($zipPath, 'Create')
        try {
            $prefix = (Split-Path $payloadRoot -Parent) + [System.IO.Path]::DirectorySeparatorChar
            foreach ($file in @(Get-ChildItem $payloadRoot -Recurse -File)) {
                $entry = $file.FullName.Substring($prefix.Length) -replace '\\', '/'
                [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                    $archive, $file.FullName, $entry, 'Optimal')
            }
        } finally {
            $archive.Dispose()
        }
        $zipMb = [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 1)
        Write-Host "  $zipPath  ($zipMb MB)"
    }

    Write-Host ""
    Write-Host "完成: $exePath" -ForegroundColor Green
    Write-Host "展開後サイズ: $sizeMb MB"
} finally {
    Pop-Location
}
