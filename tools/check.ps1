<#
.SYNOPSIS
    Part 1 と Part 2 の検査・テストをまとめて実行する。

.DESCRIPTION
    実機に触る前にこれを通す。内訳:
      1. node tools/build_catalog.cjs   カタログの再生成
      2. node tools/validate.cjs        静的検査
      3. node tools/harness/test.mjs    ゲーム外テスト
      4. python tool/sync_templates.py  テンプレート同期
      5. python -m unittest             生成ツールのテスト
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$failed = @()

function Invoke-Step {
    param([string]$Name, [string]$WorkingDirectory, [string]$Command, [string[]]$Arguments)

    Write-Host ""
    Write-Host "=== $Name ===" -ForegroundColor Cyan
    Push-Location $WorkingDirectory
    try {
        & $Command @Arguments
        if ($LASTEXITCODE -ne 0) {
            $script:failed += $Name
            Write-Host "  失敗 (exit $LASTEXITCODE)" -ForegroundColor Red
        }
    } finally {
        Pop-Location
    }
}

Invoke-Step -Name 'カタログの再生成' -WorkingDirectory $root `
    -Command 'node' -Arguments @('tools/build_catalog.cjs')
Invoke-Step -Name '静的検査' -WorkingDirectory $root `
    -Command 'node' -Arguments @('tools/validate.cjs')
Invoke-Step -Name 'ゲーム外テスト' -WorkingDirectory $root `
    -Command 'node' -Arguments @('tools/harness/test.mjs')
Invoke-Step -Name 'テンプレート同期' -WorkingDirectory $root `
    -Command 'python' -Arguments @('tool/sync_templates.py')
Invoke-Step -Name '生成ツールのテスト' -WorkingDirectory (Join-Path $root 'tool') `
    -Command 'python' -Arguments @('-m', 'unittest', 'discover', '-s', 'tests', '-t', 'tests')

Write-Host ""
if ($failed.Count -gt 0) {
    Write-Host "失敗したステップ: $($failed -join ', ')" -ForegroundColor Red
    exit 1
}
Write-Host "すべて通過しました。" -ForegroundColor Green
