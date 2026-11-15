param([switch]$Pause)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$data = Join-Path $project 'data\customized'
$venv = Join-Path $data 'venv'
$py = Join-Path $venv 'Scripts\python.exe'
$temp = Join-Path $data 'tmp'
$oldTemp, $oldTmp = $env:TEMP, $env:TMP
try {
    New-Item -ItemType Directory -Force -Path $temp | Out-Null
    $env:TEMP = $temp
    $env:TMP = $temp
    if (-not (Test-Path -LiteralPath $py)) {
        & python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw '无法创建项目虚拟环境。' }
    }
    & $py -B -m pip install --disable-pip-version-check --no-cache-dir -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw '项目依赖安装失败。' }
    & $py -B -m pip check
    if ($LASTEXITCODE -ne 0) { throw '项目依赖检查失败。' }
    & $py -B -X utf8 (Join-Path $PSScriptRoot 'wx.py') --version
    if ($LASTEXITCODE -ne 0) { throw '项目命令入口检查失败。' }
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    if ($Pause) { Read-Host '按回车退出' | Out-Null }
}
