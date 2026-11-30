param([string]$Archive, [switch]$Pause)
$ErrorActionPreference = 'Stop'
$project = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$data = Join-Path $project 'data\customized'
$runtime = Join-Path $data 'runtime'
$runtimeNew = Join-Path $data 'runtime.new'
$models = Join-Path $data 'models\sensevoice'
$runtimeZip = Join-Path $data 'tmp\v4-install\runtime.zip'
$package = $null

function Read-EntryText([string]$Name) {
    $entry = $package.GetEntry('wechat-reader/' + $Name)
    if (-not $entry) { throw "安装包缺少 $Name" }
    $reader = New-Object IO.StreamReader($entry.Open(), [Text.Encoding]::UTF8)
    try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
}

function Copy-VerifiedEntry([string]$Name, [string]$Target, [string]$Hash) {
    if ($Hash -notmatch '^[a-fA-F0-9]{64}$') { throw "安装包校验值格式错误 $Name" }
    if ((Test-Path -LiteralPath $Target) -and (Get-FileHash -LiteralPath $Target -Algorithm SHA256).Hash -eq $Hash) { return }
    $entry = $package.GetEntry('wechat-reader/' + $Name)
    if (-not $entry) { throw "安装包缺少 $Name" }
    [IO.Directory]::CreateDirectory((Split-Path -Parent $Target)) | Out-Null
    $tempFile = $Target + '.tmp'
    $inputStream = $entry.Open()
    $outputStream = [IO.File]::Create($tempFile)
    try { $inputStream.CopyTo($outputStream) }
    finally { $outputStream.Dispose(); $inputStream.Dispose() }
    try {
        if ((Get-FileHash -LiteralPath $tempFile -Algorithm SHA256).Hash -ne $Hash) { throw "安装包文件校验失败 $Name" }
        Move-Item -LiteralPath $tempFile -Destination $Target -Force
    } finally {
        if (Test-Path -LiteralPath $tempFile) { Remove-Item -LiteralPath $tempFile -Force }
    }
}

function Assert-ProjectDataPath([string]$Path) {
    $resolved = [IO.Path]::GetFullPath($Path)
    if (-not $resolved.StartsWith($data + '\', [StringComparison]::OrdinalIgnoreCase)) { throw '运行时目标超出项目数据目录。' }
}

try {
    if (-not $Archive) { $Archive = Join-Path (Split-Path -Qualifier $project) 'WeChat-for-AI-v4.0.0.zip' }
    if (-not (Test-Path -LiteralPath $Archive -PathType Leaf)) { throw '找不到 4.0.0 安装压缩包，请使用 -Archive 指定完整路径。' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $package = [IO.Compression.ZipFile]::OpenRead([IO.Path]::GetFullPath($Archive))
    $manifest = @{}
    foreach ($line in (Read-EntryText 'payload/manifest.txt') -split '\r?\n') {
        $separator = $line.IndexOf('=')
        if ($separator -gt 0) { $manifest[$line.Substring(0, $separator)] = $line.Substring($separator + 1) }
    }
    foreach ($name in 'model.int8.onnx', 'tokens.txt') { Copy-VerifiedEntry "payload/sensevoice/$name" (Join-Path $models $name) $manifest["model:$name"] }
    $marker = Join-Path $runtime '.runtime_sha256'
    $python = Join-Path $runtime 'python.exe'
    $installed = (Test-Path -LiteralPath $python) -and (Test-Path -LiteralPath $marker) -and ((Get-Content -LiteralPath $marker -Raw).Trim() -eq $manifest['runtime_sha256'])
    if (-not $installed) {
        Copy-VerifiedEntry 'payload/runtime.zip' $runtimeZip $manifest['runtime_sha256']
        Assert-ProjectDataPath $runtimeNew
        if (Test-Path -LiteralPath $runtimeNew) { Remove-Item -LiteralPath $runtimeNew -Recurse -Force }
        $zip = [IO.Compression.ZipFile]::OpenRead($runtimeZip)
        try {
            foreach ($entry in $zip.Entries) {
                $target = [IO.Path]::GetFullPath((Join-Path $runtimeNew $entry.FullName))
                if (-not $target.StartsWith($runtimeNew + '\', [StringComparison]::OrdinalIgnoreCase)) { throw '运行时压缩包包含越界路径。' }
            }
        } finally { $zip.Dispose() }
        [IO.Compression.ZipFile]::ExtractToDirectory($runtimeZip, $runtimeNew)
        foreach ($name in (Read-EntryText 'payload/critical.txt') -split '\r?\n') {
            if ($name -and -not (Test-Path -LiteralPath (Join-Path $runtimeNew $name))) { throw "运行时缺少组件 $name" }
        }
        & (Join-Path $runtimeNew 'python.exe') -E -s -B -X utf8 -c 'import sys; sys.path.insert(0, sys.argv[1]); from wxkit.runtime import main; raise SystemExit(main())' $PSScriptRoot
        if ($LASTEXITCODE -ne 0) { throw '离线运行时自检失败，请查看上方检查结果。' }
        Assert-ProjectDataPath $runtime
        if (Test-Path -LiteralPath $runtime) { Remove-Item -LiteralPath $runtime -Recurse -Force }
        Move-Item -LiteralPath $runtimeNew -Destination $runtime
        [IO.File]::WriteAllText($marker, $manifest['runtime_sha256'], [Text.Encoding]::ASCII)
    }
    & $python -E -s -B -X utf8 -c 'import sys; sys.path.insert(0, sys.argv[1]); from wxkit.runtime import main; raise SystemExit(main())' $PSScriptRoot
    if ($LASTEXITCODE -ne 0) { throw '已安装运行时自检失败。' }
    & $python -E -s -B -X utf8 (Join-Path $PSScriptRoot 'wx.py') --version
    if ($LASTEXITCODE -ne 0) { throw '项目命令入口检查失败。' }
    Write-Host 'Wechat Reader 4.0.0 离线运行环境已就绪。'
} finally {
    if ($package) { $package.Dispose() }
    if (Test-Path -LiteralPath $runtimeZip) { Remove-Item -LiteralPath $runtimeZip -Force }
    if ($Pause) { Read-Host '按回车退出' }
}