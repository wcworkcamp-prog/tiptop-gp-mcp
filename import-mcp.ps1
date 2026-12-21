<#
.SYNOPSIS
    將 tiptop-ap MCP Server（及對應 Skill）匯入本機 Codex / Claude Code / Claude Desktop。
.EXAMPLE
    .\import-mcp.ps1 -Target all
    .\import-mcp.ps1 -Target codex -DryRun
    .\import-mcp.ps1 -Target claude-code
#>
[CmdletBinding()]
param(
    [ValidateSet("all", "codex", "claude-code", "claude-desktop")]
    [string]$Target = "all",
    [switch]$SkipSkill,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Find-Exe {
    param(
        [string]$Name,
        [string[]]$FallbackPaths
    )
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-Path $cmd.Source)) {
        return $cmd.Source
    }
    foreach ($p in $FallbackPaths) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}

function Backup-IfExists {
    param([string]$Path)
    if (Test-Path $Path) {
        $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
        $bak = "$Path.bak.$stamp"
        Copy-Item $Path $bak -Force
        Write-Host "  [Backup] $bak" -ForegroundColor DarkGray
    }
}

$ExportRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$McpScript = Join-Path $ExportRoot "scripts\tiptop_mcp.py"
$BackupDir = Join-Path $ExportRoot "backups"
$SkillSrc = Join-Path $ExportRoot "skill\SKILL.md"

if (-not (Test-Path $McpScript)) {
    throw "找不到 $McpScript，請確認在匯出目錄內執行此腳本。"
}

$PythonExe = Find-Exe -Name "python.exe" -FallbackPaths @(
    "C:\Program Files\Python315\python.exe",
    "C:\Program Files\Python313\python.exe",
    "C:\Program Files\Python312\python.exe",
    "C:\Program Files\Python311\python.exe"
)
$PlinkExe = Find-Exe -Name "plink.exe" -FallbackPaths @(
    "C:\Program Files\PuTTY\plink.exe",
    "C:\Program Files (x86)\PuTTY\plink.exe"
)
$PscpExe = Find-Exe -Name "pscp.exe" -FallbackPaths @(
    "C:\Program Files\PuTTY\pscp.exe",
    "C:\Program Files (x86)\PuTTY\pscp.exe"
)

if (-not $PythonExe) { throw "找不到 python.exe，請先安裝 Python 3.10+。" }
if (-not $PlinkExe) { Write-Warning "找不到 plink.exe，將使用預設路徑 C:\Program Files\PuTTY\plink.exe（請記得安裝 PuTTY）。"; $PlinkExe = "C:\Program Files\PuTTY\plink.exe" }
if (-not $PscpExe)  { Write-Warning "找不到 pscp.exe，將使用預設路徑 C:\Program Files\PuTTY\pscp.exe（請記得安裝 PuTTY）。"; $PscpExe = "C:\Program Files\PuTTY\pscp.exe" }

Write-Host "偵測環境：" -ForegroundColor Cyan
Write-Host "  ExportRoot : $ExportRoot"
Write-Host "  Python     : $PythonExe"
Write-Host "  Plink      : $PlinkExe"
Write-Host "  Pscp       : $PscpExe"
Write-Host "  BackupDir  : $BackupDir"

$EnvBlock = [ordered]@{
    TIPTOP_HOST        = "10.10.10.10"
    TIPTOP_USER        = "tiptop"
    TIPTOP_PASS        = "tiptop"
    TIPTOP_DEFAULT_ENV = "toptest"
    TIPTOP_PLINK       = $PlinkExe
    TIPTOP_PSCP        = $PscpExe
    TIPTOP_BACKUP_DIR  = $BackupDir
}

function Update-JsonMcpConfig {
    param(
        [string]$ConfigPath,
        [bool]$IncludeTypeStdio
    )
    Write-Host "`n[JSON] 處理 $ConfigPath" -ForegroundColor Green
    if (Test-Path $ConfigPath) {
        $raw = Get-Content $ConfigPath -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($raw)) {
            $obj = [pscustomobject]@{}
        } else {
            $obj = $raw | ConvertFrom-Json
        }
    } else {
        $obj = [pscustomobject]@{}
    }

    if (-not ($obj.PSObject.Properties.Name -contains "mcpServers") -or $null -eq $obj.mcpServers) {
        $obj | Add-Member -NotePropertyName "mcpServers" -NotePropertyValue ([pscustomobject]@{}) -Force
    }

    $serverDef = [ordered]@{}
    if ($IncludeTypeStdio) {
        $serverDef["type"] = "stdio"
    }
    $serverDef["command"] = $PythonExe
    $serverDef["args"] = @($McpScript)
    $serverDef["env"] = $EnvBlock

    $obj.mcpServers | Add-Member -NotePropertyName "tiptop-ap" -NotePropertyValue ([pscustomobject]$serverDef) -Force
    $outJson = ($obj | ConvertTo-Json -Depth 12) + "`n"

    if ($DryRun) {
        Write-Host "  [DryRun] 將更新 $ConfigPath 中的 mcpServers.tiptop-ap" -ForegroundColor Yellow
    } else {
        Backup-IfExists $ConfigPath
        Write-Utf8NoBom -Path $ConfigPath -Content $outJson
        Write-Host "  [OK] 已寫入 $ConfigPath" -ForegroundColor Green
    }
}

function Update-CodexToml {
    param([string]$TomlPath)
    Write-Host "`n[Codex] 處理 $TomlPath" -ForegroundColor Green

    $tomlBlock = @"
[mcp_servers.tiptop-ap]
command = '$PythonExe'
args = ['$McpScript']
startup_timeout_sec = 30

[mcp_servers.tiptop-ap.env]
TIPTOP_HOST = "10.10.10.10"
TIPTOP_USER = "tiptop"
TIPTOP_PASS = "tiptop"
TIPTOP_DEFAULT_ENV = "toptest"
TIPTOP_PLINK = '$PlinkExe'
TIPTOP_PSCP = '$PscpExe'
TIPTOP_BACKUP_DIR = '$BackupDir'
"@

    if (Test-Path $TomlPath) {
        $existing = [System.IO.File]::ReadAllText($TomlPath, [System.Text.Encoding]::UTF8)
        # 移除舊的 [mcp_servers.tiptop-ap] 與其子區段，避免重複 key
        $lines = $existing -split "\r?\n"
        $filtered = New-Object System.Collections.Generic.List[string]
        $skipping = $false
        foreach ($line in $lines) {
            if ($line -match '^\s*\[(.+?)\]\s*$') {
                $sec = $matches[1].Trim()
                if ($sec -eq 'mcp_servers.tiptop-ap' -or $sec.StartsWith('mcp_servers.tiptop-ap.')) {
                    $skipping = $true
                    continue
                } else {
                    $skipping = $false
                }
            }
            if (-not $skipping) {
                $filtered.Add($line)
            }
        }
        $base = ($filtered -join "`n").TrimEnd()
        $newContent = if ($base) { "$base`n`n$tomlBlock`n" } else { "$tomlBlock`n" }
    } else {
        $newContent = "$tomlBlock`n"
    }

    if ($DryRun) {
        Write-Host "  [DryRun] 將寫入 $TomlPath 區段：" -ForegroundColor Yellow
        Write-Host $tomlBlock
    } else {
        Backup-IfExists $TomlPath
        Write-Utf8NoBom -Path $TomlPath -Content $newContent
        Write-Host "  [OK] 已更新 $TomlPath" -ForegroundColor Green
    }
}

function Copy-SkillIfNeeded {
    param([string]$DestSkillDir)
    if ($SkipSkill -or -not (Test-Path $SkillSrc)) { return }
    $destFile = Join-Path $DestSkillDir "SKILL.md"
    $skillContent = [System.IO.File]::ReadAllText($SkillSrc, [System.Text.Encoding]::UTF8)
    $skillContent = $skillContent.Replace("<EXPORT_DIR>", $ExportRoot)
    $refSrcDir = Join-Path $ExportRoot "skill\references"
    $refDestDir = Join-Path $DestSkillDir "references"
    if ($DryRun) {
        Write-Host "  [DryRun] 將安裝 Skill 至 $destFile" -ForegroundColor Yellow
        if (Test-Path $refSrcDir) {
            Write-Host "  [DryRun] 將複製 references 至 $refDestDir" -ForegroundColor Yellow
        }
    } else {
        Write-Utf8NoBom -Path $destFile -Content $skillContent
        Write-Host "  [OK] 已安裝 Skill 至 $destFile" -ForegroundColor Green
        if (Test-Path $refSrcDir) {
            New-Item -ItemType Directory -Force -Path $refDestDir | Out-Null
            Copy-Item (Join-Path $refSrcDir "*") $refDestDir -Recurse -Force
            Write-Host "  [OK] 已複製 references 至 $refDestDir" -ForegroundColor Green
        }
    }
}

if ($Target -in @("all", "codex")) {
    $codexToml = Join-Path $env:USERPROFILE ".codex\config.toml"
    Update-CodexToml -TomlPath $codexToml
    Copy-SkillIfNeeded -DestSkillDir (Join-Path $env:USERPROFILE ".codex\skills\tiptop-4gl-dev")
}

if ($Target -in @("all", "claude-code")) {
    $claudeJson = Join-Path $env:USERPROFILE ".claude.json"
    Update-JsonMcpConfig -ConfigPath $claudeJson -IncludeTypeStdio $true
    Copy-SkillIfNeeded -DestSkillDir (Join-Path $env:USERPROFILE ".claude\skills\tiptop-4gl-dev")
}

if ($Target -eq "claude-desktop") {
    $claudeDesktopJson = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
    Update-JsonMcpConfig -ConfigPath $claudeDesktopJson -IncludeTypeStdio $false
}

Write-Host "`n完成！請重啟對應的 AI Desktop / CLI 讓 MCP 生效。" -ForegroundColor Cyan
Write-Host "提醒：若是新電腦首次連線 AP Server，請先執行一次以快取 SSH Host Key：" -ForegroundColor Yellow
Write-Host "  & `"$PlinkExe`" -ssh -pw tiptop tiptop@10.10.10.10 `"echo ok`"" -ForegroundColor White
