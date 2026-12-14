param(
    [switch]$RepairOnly,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-Step([string]$msg) {
    Write-Host "[OK] $msg" -ForegroundColor Green
}

function Write-Info([string]$msg) {
    Write-Host "[INFO] $msg" -ForegroundColor Cyan
}

function Write-Warn([string]$msg) {
    Write-Host "[!] $msg" -ForegroundColor Yellow
}

function Write-JsonAtomic([string]$Path, $Object) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $json = ($Object | ConvertTo-Json -Depth 32)
    $tmp = $Path + ".tmp." + $PID
    [System.IO.File]::WriteAllText($tmp, $json + "`n", $utf8NoBom)
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Get-FileSha1Hex([string]$Path) {
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $sha1 = [System.Security.Cryptography.SHA1]::Create()
    try {
        $hash = $sha1.ComputeHash($bytes)
        return ([System.BitConverter]::ToString($hash)).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha1.Dispose()
    }
}

function Parse-PluginHeader([string]$SourcePath, [string]$DestFileName) {
    $text = [System.IO.File]::ReadAllText($SourcePath, $utf8NoBom)
    $tags = @{}
    foreach ($line in ($text -split "`r?`n")) {
        if ($line -match '^\s*\*\s*@(\w+)\s+(.*)$') {
            $tags[$Matches[1]] = $Matches[2].Trim()
        }
        if ($line -match '\*/') { break }
    }
    $grantRaw = if ($tags.ContainsKey('grant')) { $tags['grant'] } else { '' }
    $grants = @()
    foreach ($tok in ($grantRaw -split '\s+')) {
        if ($tok -ne '') { $grants += $tok }
    }
    $apiLevel = 2
    if ($tags.ContainsKey('apiLevel')) {
        $parsed = 0
        if ([int]::TryParse($tags['apiLevel'], [ref]$parsed)) { $apiLevel = $parsed }
    }
    $nowMs = [long][DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    return [ordered]@{
        id          = $tags['id']
        name        = $tags['name']
        version     = $tags['version']
        description = $tags['description']
        author      = if ($tags.ContainsKey('author')) { $tags['author'] } else { 'LimbusLyric' }
        homepage    = if ($tags.ContainsKey('homepage')) { $tags['homepage'] } else { '' }
        apiLevel    = $apiLevel
        grant       = [object[]]@($grants)
        hash        = (Get-FileSha1Hex $SourcePath)
        fileName    = $DestFileName
        installedAt = $nowMs
        updatedAt   = $nowMs
    }
}

function Ensure-Prop($Obj, [string]$Name, $DefaultValue) {
    if ($null -eq $Obj.PSObject.Properties[$Name]) {
        $Obj | Add-Member -MemberType NoteProperty -Name $Name -Value $DefaultValue -Force
    }
    return $Obj.$Name
}

$bundleRoot = Split-Path -Parent $PSScriptRoot
$spExe = Join-Path $bundleRoot 'SPlayer-Next\SPlayer-Next.exe'
$lmExe = Join-Path $bundleRoot 'LimbusLyric\LimbusLyric.exe'
$pluginsSrcDir = Join-Path $bundleRoot 'LimbusLyric\plugins'

Write-Host '============================================================' -ForegroundColor Cyan
Write-Host '  巴士提词器 + SPlayer-Next AI 整合包 · 一键初始化与启动' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ''

# 0. Guard against running directly inside a ZIP preview temp directory
if ((-not (Test-Path -LiteralPath $spExe)) -or (-not (Test-Path -LiteralPath $lmExe))) {
    Write-Host '【提示】没有找到完整的播放器或提词器程序文件！' -ForegroundColor Red
    Write-Host ''
    Write-Host '常见原因：你是直接在压缩包预览窗口里双击运行的。' -ForegroundColor Yellow
    Write-Host '正确做法：' -ForegroundColor Yellow
    Write-Host '  1. 右键压缩包 -> 选择「全部解压缩」解压到桌面或 D 盘的普通文件夹' -ForegroundColor White
    Write-Host '  2. 打开解压后的文件夹，再双击「1-一键初始化并启动（推荐双击我）.bat」' -ForegroundColor White
    Write-Host ''
    if (-not $NoLaunch) { Read-Host '按回车键退出' }
    exit 1
}

$appData = $env:APPDATA
$localAppData = $env:LOCALAPPDATA
if (-not $appData -or -not $localAppData) {
    throw '无法读取系统 APPDATA / LOCALAPPDATA 环境变量。'
}

# 1. Pre-create LimbusLyric directories (including splayer_lyrics for TTML bilingual writeback)
$limbusDataDir = Join-Path $localAppData 'LimbusLyric'
$splayerLyricsDir = Join-Path $limbusDataDir 'splayer_lyrics'
$limbusLogsDir = Join-Path $limbusDataDir 'logs'
foreach ($d in @($limbusDataDir, $splayerLyricsDir, $limbusLogsDir)) {
    if (-not (Test-Path -LiteralPath $d)) {
        New-Item -ItemType Directory -Path $d -Force | Out-Null
    }
}
Write-Step "已准备本地双语歌词目录：$splayerLyricsDir"

# 2. Install/upgrade both SPlayer-Next plugins cleanly (bridge v1.2.0 + AI assistant v1.5.0)
$spAppData = Join-Path $appData 'SPlayer-Next\app-data'
$spPluginsDir = Join-Path $spAppData 'plugins'
$spScriptsDir = Join-Path $spPluginsDir 'scripts'
if (-not (Test-Path -LiteralPath $spScriptsDir)) {
    New-Item -ItemType Directory -Path $spScriptsDir -Force | Out-Null
}

$manifestPath = Join-Path $spPluginsDir 'manifest.json'
$manifestObj = $null
if (Test-Path -LiteralPath $manifestPath) {
    try {
        $manifestObj = [System.IO.File]::ReadAllText($manifestPath, $utf8NoBom) | ConvertFrom-Json
    } catch {
        Copy-Item -LiteralPath $manifestPath -Destination ($manifestPath + '.corrupt.bak') -Force
        $manifestObj = $null
    }
}
if ($null -eq $manifestObj) {
    $manifestObj = [PSCustomObject]@{ version = 1; plugins = [PSCustomObject]@{} }
}
Ensure-Prop $manifestObj 'version' 1 | Out-Null
$pluginsMap = Ensure-Prop $manifestObj 'plugins' ([PSCustomObject]@{})
if ($null -eq $pluginsMap) {
    $pluginsMap = [PSCustomObject]@{}
    $manifestObj | Add-Member -MemberType NoteProperty -Name 'plugins' -Value $pluginsMap -Force
}

$pluginSpecs = @(
    @{ Src = 'limbus-lyric-bridge.js'; Dest = 'limbus.lyric.bridge.js' },
    @{ Src = 'limbus-ai-assistant.js'; Dest = 'limbus.ai.assistant.js' }
)
foreach ($spec in $pluginSpecs) {
    $srcPath = Join-Path $pluginsSrcDir $spec.Src
    if (-not (Test-Path -LiteralPath $srcPath)) {
        Write-Warn "未找到内置插件文件：$srcPath"
        continue
    }
    $dstPath = Join-Path $spScriptsDir $spec.Dest
    Copy-Item -LiteralPath $srcPath -Destination $dstPath -Force
    $entry = Parse-PluginHeader -SourcePath $srcPath -DestFileName $spec.Dest
    $pidKey = $entry.id
    if ($null -ne $pluginsMap.PSObject.Properties[$pidKey]) {
        $existingEntry = $pluginsMap.$pidKey
        if ($null -ne $existingEntry.PSObject.Properties['installedAt'] -and $existingEntry.installedAt) {
            $entry.installedAt = $existingEntry.installedAt
        }
    }
    $pluginsMap | Add-Member -MemberType NoteProperty -Name $pidKey -Value ([PSCustomObject]$entry) -Force
    Write-Step "已安装/更新 SPlayer 插件：$($entry.name) v$($entry.version)"
}
Write-JsonAtomic -Path $manifestPath -Object $manifestObj

# 3. Safely enable SPlayer-Next External API (14558) + Local Lyric Repo (splayer_lyrics)
$spConfigDir = Join-Path $spAppData 'config'
$spSettingsPath = Join-Path $spConfigDir 'settings.json'
$spSettings = $null
$spSettingsExisted = Test-Path -LiteralPath $spSettingsPath
if ($spSettingsExisted) {
    try {
        $spSettings = [System.IO.File]::ReadAllText($spSettingsPath, $utf8NoBom) | ConvertFrom-Json
        $bakPath = $spSettingsPath + '.bak_before_limbus'
        if (-not (Test-Path -LiteralPath $bakPath)) {
            Copy-Item -LiteralPath $spSettingsPath -Destination $bakPath -Force
        }
    } catch {
        Write-Warn "现有 SPlayer settings.json 解析失败，已保留原文件不覆盖。"
    }
} else {
    $spSettings = [PSCustomObject]@{ __configVersion = 3 }
}

if ($null -ne $spSettings) {
    $extApi = Ensure-Prop $spSettings 'externalApi' ([PSCustomObject]@{
        enabled   = $true
        wsEnabled = $false
        allowLan  = $false
        port      = 14558
    })
    $extApi | Add-Member -MemberType NoteProperty -Name 'enabled' -Value $true -Force
    if ($null -eq $extApi.PSObject.Properties['port'] -or -not $extApi.port) {
        $extApi | Add-Member -MemberType NoteProperty -Name 'port' -Value 14558 -Force
    }
    if ($null -eq $extApi.PSObject.Properties['allowLan']) {
        $extApi | Add-Member -MemberType NoteProperty -Name 'allowLan' -Value $false -Force
    }

    $localLyric = Ensure-Prop $spSettings 'localLyric' ([PSCustomObject]@{
        enableLocalLyricOverride = $true
        repoDirs                 = [object[]]@($splayerLyricsDir)
    })
    $localLyric | Add-Member -MemberType NoteProperty -Name 'enableLocalLyricOverride' -Value $true -Force
    $existingDirs = @()
    if ($null -ne $localLyric.PSObject.Properties['repoDirs'] -and $null -ne $localLyric.repoDirs) {
        foreach ($item in @($localLyric.repoDirs)) {
            if ($item -is [string] -and $item.Trim() -ne '') {
                $existingDirs += $item
            }
        }
    }
    $normTarget = [System.IO.Path]::GetFullPath($splayerLyricsDir).TrimEnd('\').ToLowerInvariant()
    $hasDir = $false
    foreach ($d in $existingDirs) {
        try {
            if ([System.IO.Path]::GetFullPath($d).TrimEnd('\').ToLowerInvariant() -eq $normTarget) {
                $hasDir = $true
                break
            }
        } catch {}
    }
    if (-not $hasDir) {
        $existingDirs += $splayerLyricsDir
    }
    $localLyric | Add-Member -MemberType NoteProperty -Name 'repoDirs' -Value ([object[]]@($existingDirs)) -Force

    Write-JsonAtomic -Path $spSettingsPath -Object $spSettings
    Write-Step '已配置 SPlayer-Next：开启外部 API（14558）与本地双语歌词库'
}

# 4. Create clean starter LimbusLyric configs ONLY if user does not already have them
$lyricCfgPath = Join-Path $limbusDataDir 'lyric_config.json'
if (-not (Test-Path -LiteralPath $lyricCfgPath)) {
    $starterLyricCfg = [PSCustomObject]@{
        settings = [PSCustomObject]@{
            player     = 'SPlayer-Next'
            auto_track = $true
        }
    }
    Write-JsonAtomic -Path $lyricCfgPath -Object $starterLyricCfg
    Write-Step '已写入提词器首次默认配置（默认播放器：SPlayer-Next，自动读词：开启）'
} else {
    Write-Info '检测到已有提词器配置，已完整保留你的个人设置。'
}

$extCfgPath = Join-Path $limbusDataDir 'ext_settings.json'
if (-not (Test-Path -LiteralPath $extCfgPath)) {
    $starterExtCfg = [PSCustomObject]@{
        splayer_direct = [PSCustomObject]@{
            enabled       = $true
            host          = '127.0.0.1'
            port          = 14558
            auto_discover = $true
            bridge_port   = 14568
        }
    }
    Write-JsonAtomic -Path $extCfgPath -Object $starterExtCfg
    Write-Step '已启用提词器 SPlayer-Next 直连模式'
}

Write-Host ''
if ($RepairOnly -or $NoLaunch) {
    Write-Host '全部初始化与修复已完成！' -ForegroundColor Green
    $spRunning = @(Get-Process -Name 'SPlayer-Next' -ErrorAction SilentlyContinue).Count -gt 0
    if ($spRunning) {
        Write-Warn '检测到 SPlayer-Next 正在运行：请从右下角系统托盘右键退出 SPlayer-Next 后再重新打开，以生效最新插件与配置。'
    }
    if (-not $NoLaunch) {
        Write-Host ''
        Read-Host '按回车键关闭窗口'
    }
    exit 0
}

# 5. Launch SPlayer-Next and LimbusLyric
$spAlready = @(Get-Process -Name 'SPlayer-Next' -ErrorAction SilentlyContinue).Count -gt 0
if ($spAlready) {
    Write-Warn 'SPlayer-Next 已在运行中（若刚才刚完成首次配置，建议从右下角托盘右键退出 SPlayer-Next 后重新启动一次）。'
} else {
    Write-Info '正在启动 SPlayer-Next 音乐播放器...'
    Start-Process -FilePath $spExe -WorkingDirectory (Split-Path -Parent $spExe)
    Start-Sleep -Milliseconds 1200
}

$lmAlready = @(Get-Process -Name 'LimbusLyric' -ErrorAction SilentlyContinue).Count -gt 0
if ($lmAlready) {
    Write-Info 'LimbusLyric 巴士提词器已在运行中（可在右下角系统托盘找到图标）。'
} else {
    Write-Info '正在启动 LimbusLyric 巴士提词器...'
    Start-Process -FilePath $lmExe -WorkingDirectory (Split-Path -Parent $lmExe)
}

Write-Host ''
Write-Host '全部就绪！在 SPlayer-Next 里随便播放一首歌，提词器就会自动出词。' -ForegroundColor Green
Write-Host '如需配置 AI 乐评与 AI 双语翻译，请双击打开同目录的「0-必看_傻瓜式使用指南.html」。' -ForegroundColor Cyan
Start-Sleep -Seconds 3
