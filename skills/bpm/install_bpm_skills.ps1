#Requires -Version 5.1
<#
.SYNOPSIS
将 BPM XML Skill 安装到 Codex、Cursor 或 Claude Code。
.DESCRIPTION
默认安装两个 Skill 到指定项目。使用 -Scope user 安装到用户目录，使用 -DryRun 仅预览。
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateSet('all', 'export', 'import')]
    [string]$Skill = 'all',
    [ValidateSet('all', 'codex', 'cursor', 'claude')]
    [string]$Tool = 'all',
    [ValidateSet('project', 'user')]
    [string]$Scope = 'project',
    [string]$ProjectRoot,
    [ValidateSet('agents', 'codex')]
    [string]$CodexLayout = 'agents',
    [string]$UserHome,
    [switch]$Update,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$skillPackages = [ordered]@{
    export = @{ Name = 'bpm-export-xml'; ServerRule = 'assets/R_S001_BExportXml.java' }
    import = @{ Name = 'bpm-import-xml'; ServerRule = 'assets/R_S001_BImportXml.java' }
}
$configFile = 'config/config.json'
$transportFile = 'scripts/bpm_transport.py'
$sharedTransport = Join-Path $PSScriptRoot 'shared/bpm_transport.py'
$sharedCredential = '.config/bpm/credentials.json'
$homeCredentialSetting = '"credentials_file": "~/.config/bpm/credentials.json"'
# 安装后的配置位于 <项目>/<工具>/skills/<Skill>/config/config.json。
$projectCredentialSetting = '"credentials_file": "../../../../.config/bpm/credentials.json"'
$projectIgnoreRules = @('**/aicoding/**/.bpm-export/', '**/aicoding/**/.bpm-import/', "/$sharedCredential")
$pathComparison = if ([IO.Path]::DirectorySeparatorChar -eq '\') { 'OrdinalIgnoreCase' } else { 'Ordinal' }

function Resolve-InstallPath([string]$Path) {
    if ($Path -eq '~') {
        $Path = $HOME
    } elseif ($Path.StartsWith('~/') -or $Path.StartsWith('~\')) {
        $Path = Join-Path $HOME $Path.Substring(2)
    }
    $pathProvider = $null
    $pathDrive = $null
    $resolved = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath(
        $Path, [ref]$pathProvider, [ref]$pathDrive
    )
    if ($pathProvider.Name -ne 'FileSystem') {
        throw "需要文件系统路径：$Path"
    }
    return [IO.Path]::GetFullPath($resolved)
}

function Get-PathEntry([string]$Path) {
    try {
        Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    } catch [System.Management.Automation.ItemNotFoundException] {
        return
    }
}

function Test-Link($Entry) {
    return ($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0
}

function Test-AtOrBelow([string]$Path, [string]$Directory) {
    $basePath = $Directory.TrimEnd([IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar)
    return $Path.Equals($Directory, $pathComparison) -or
        $Path.StartsWith($basePath + [IO.Path]::DirectorySeparatorChar, $pathComparison)
}

function Assert-OrdinaryDirectory([string]$Path) {
    for ($directory = [IO.DirectoryInfo]::new($Path); $null -ne $directory; $directory = $directory.Parent) {
        $entry = Get-PathEntry $directory.FullName
        if ($null -ne $entry -and ((Test-Link $entry) -or -not $entry.PSIsContainer)) {
            throw "目标目录必须是普通目录：$($directory.FullName)"
        }
    }
}

function Get-OrdinaryFile([string]$Path) {
    $entry = Get-PathEntry $Path
    if ($null -ne $entry -and ((Test-Link $entry) -or $entry.PSIsContainer)) {
        throw "目标文件类型冲突：$Path"
    }
    return $entry
}

function Get-SkillFiles([string]$Directory, [string]$ServerRule, [string]$Prefix = '') {
    foreach ($entry in Get-ChildItem -LiteralPath $Directory -Force) {
        $relativePath = $Prefix + $entry.Name
        if ($entry.Name -ceq '__pycache__' -or $entry.Extension -ceq '.pyc' -or
            $relativePath -in @('config/credentials.json', 'config/cookie.txt', $ServerRule, $transportFile)) {
            continue
        }
        if (Test-Link $entry) {
            throw "Skill 源包不应包含符号链接：$($entry.FullName)"
        }
        if ($entry.PSIsContainer) {
            Get-SkillFiles $entry.FullName $ServerRule "$relativePath/"
        } else {
            $relativePath
        }
    }
}

function Get-ContentHash([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    try {
        $sha256 = [Security.Cryptography.SHA256]::Create()
        try {
            return [Convert]::ToBase64String($sha256.ComputeHash($stream))
        } finally {
            $sha256.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Get-PackageSourcePath([string]$Source, [string]$RelativePath) {
    if ($RelativePath -ceq $transportFile) {
        return $sharedTransport
    }
    return (Join-Path $Source $RelativePath)
}

function Get-CopyPlan([string]$Source, [string]$Destination, [string[]]$Files, [bool]$AllowUpdate,
                      [byte[]]$ProjectConfig) {
    if ((Test-AtOrBelow $Source $Destination) -or (Test-AtOrBelow $Destination $Source)) {
        throw "目标目录不能与源目录重叠：$Destination"
    }
    Assert-OrdinaryDirectory $Destination
    foreach ($relativePath in $Files) {
        $targetPath = Join-Path $Destination $relativePath
        $sourcePath = Get-PackageSourcePath $Source $relativePath
        Assert-OrdinaryDirectory ([IO.Path]::GetDirectoryName($targetPath))
        $entry = Get-OrdinaryFile $targetPath
        if ($null -eq $entry) {
            @{ path = $relativePath; action = 'add' }
            continue
        }
        $matches = if ($relativePath -ceq $configFile -and $null -ne $ProjectConfig) {
            [Convert]::ToBase64String([IO.File]::ReadAllBytes($targetPath)) -ceq [Convert]::ToBase64String($ProjectConfig)
        } else {
            (Get-ContentHash $sourcePath) -ceq (Get-ContentHash $targetPath)
        }
        if (-not $matches) {
            if (-not $AllowUpdate) {
                throw "目标已有不同内容，需显式指定 -Update：$targetPath"
            }
            @{ path = $relativePath; action = 'update' }
        }
    }
}

function Get-IgnorePlan([string]$Root) {
    $path = Join-Path $Root '.gitignore'
    $ignoreFile = Get-OrdinaryFile $path
    [byte[]]$existingBytes = @()
    if ($null -ne $ignoreFile) {
        $existingBytes = [IO.File]::ReadAllBytes($path)
    }
    $existingText = [Text.Encoding]::UTF8.GetString($existingBytes).TrimStart([char]0xFEFF)
    $existingLines = $existingText -split '\r\n|\n|\r'
    $missingRules = @($projectIgnoreRules | Where-Object { $existingLines -cnotcontains $_ })
    return @{
        Path = $path
        Exists = $null -ne $ignoreFile
        Existing = $existingBytes
        Text = $existingText
        Rules = $missingRules
    }
}

function Write-IgnoreRules($Plan) {
    $newline = if ($Plan.Text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $separator = if ($Plan.Text.Length -and -not $Plan.Text.EndsWith("`n")) { $newline } else { '' }
    $suffix = $separator + ($Plan.Rules -join $newline) + $newline
    $tempPath = Join-Path ([IO.Path]::GetDirectoryName($Plan.Path)) ('.gitignore.' + [guid]::NewGuid().ToString('N'))
    try {
        [byte[]]$newBytes = $Plan.Existing + [Text.Encoding]::UTF8.GetBytes($suffix)
        [IO.File]::WriteAllBytes($tempPath, $newBytes)
        if ($Plan.Exists) {
            $currentFile = Get-OrdinaryFile $Plan.Path
            if ($null -eq $currentFile -or [Convert]::ToBase64String([IO.File]::ReadAllBytes($Plan.Path)) -cne
                [Convert]::ToBase64String($Plan.Existing)) {
                throw ".gitignore 已变化，请重新运行安装：$($Plan.Path)"
            }
            [IO.File]::Replace($tempPath, $Plan.Path, [System.Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($tempPath, $Plan.Path)
        }
    } finally {
        [IO.File]::Delete($tempPath)
    }
}

function Get-ProjectCredentialPlan([string]$Root, [string]$SourceHome) {
    $source = Join-Path $SourceHome $sharedCredential
    $target = Join-Path $Root $sharedCredential
    Assert-OrdinaryDirectory ([IO.Path]::GetDirectoryName($target))
    $action = if ($null -ne (Get-OrdinaryFile $target)) {
        'preserve'
    } elseif ([IO.File]::Exists($source)) {
        'copy'
    } else {
        'missing'
    }
    return @{ Source = $source; Path = $target; Action = $action }
}

function Copy-ProjectCredential($Plan, [string]$Root) {
    for ($directory = [IO.DirectoryInfo]::new($Root); $null -ne $directory; $directory = $directory.Parent) {
        if ($null -ne (Get-PathEntry (Join-Path $directory.FullName '.git'))) {
            $gitCommand = Get-Command git -CommandType Application -ErrorAction Stop | Select-Object -First 1
            & $gitCommand.Source -C $Root check-ignore -q -- $sharedCredential
            if ($LASTEXITCODE -ne 0) {
                throw "项目凭据路径未被 Git 忽略，请检查跟踪状态和忽略规则：$($Plan.Path)"
            }
            break
        }
    }
    $credential = [IO.File]::ReadAllBytes($Plan.Source)
    $parent = [IO.Path]::GetDirectoryName($Plan.Path)
    Assert-OrdinaryDirectory $parent
    $null = [IO.Directory]::CreateDirectory($parent)
    $stream = [IO.File]::Open($Plan.Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        if ([IO.Path]::DirectorySeparatorChar -eq '/') {
            & chmod 600 -- $Plan.Path
            if ($LASTEXITCODE -ne 0) { throw "无法限制项目凭据文件的访问权限：$($Plan.Path)" }
        }
        $stream.Write($credential, 0, $credential.Length)
        $stream.Dispose()
    } catch {
        $stream.Dispose()
        [IO.File]::Delete($Plan.Path)
        throw
    }
}

try {
    if ($Scope -eq 'project') {
        if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
            throw '项目安装需要 -ProjectRoot。'
        }
        $installRoot = Resolve-InstallPath $ProjectRoot
        if (-not [IO.Directory]::Exists($installRoot)) {
            throw "项目目录不存在：$installRoot"
        }
    } else {
        $installRoot = if ($UserHome) { Resolve-InstallPath $UserHome } else { Resolve-InstallPath $HOME }
    }
    $codexRoot = Join-Path $installRoot ".$CodexLayout"
    if ($Scope -eq 'user' -and $CodexLayout -eq 'codex' -and -not $UserHome -and $env:CODEX_HOME) {
        $codexRoot = Resolve-InstallPath $env:CODEX_HOME
    }
    $toolRoots = [ordered]@{
        codex = Join-Path $codexRoot 'skills'
        cursor = Join-Path $installRoot '.cursor/skills'
        claude = Join-Path $installRoot '.claude/skills'
    }
    $selectedSkills = if ($Skill -eq 'all') { $skillPackages.Keys } else { $Skill.ToLowerInvariant() }
    $selectedTools = if ($Tool -eq 'all') { $toolRoots.Keys } else { $Tool.ToLowerInvariant() }

    Assert-OrdinaryDirectory ([IO.Path]::GetDirectoryName($sharedTransport))
    if ($null -eq (Get-OrdinaryFile $sharedTransport)) {
        throw "共享模块缺失：$sharedTransport"
    }
    $plans = @(foreach ($selection in $selectedSkills) {
        $package = $skillPackages[$selection]
        $source = Join-Path $PSScriptRoot $package.Name
        $sourceEntry = Get-PathEntry $source
        $files = @()
        if ($null -ne $sourceEntry -and $sourceEntry.PSIsContainer -and -not (Test-Link $sourceEntry)) {
            $files = @(Get-SkillFiles $source $package.ServerRule | Sort-Object)
        }
        if ($files -cnotcontains 'SKILL.md') {
            throw "Skill 源包不完整，缺少 SKILL.md：$source"
        }
        $files = @(($files + $transportFile) | Sort-Object)
        $projectConfig = $null
        if ($Scope -eq 'project') {
            $sourceConfig = Join-Path $source $configFile
            $text = [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($sourceConfig))
            if ([regex]::Matches($text, [regex]::Escape($homeCredentialSetting)).Count -ne 1) {
                throw "Skill 源包的默认凭据配置无效：$sourceConfig"
            }
            $projectConfig = [Text.Encoding]::UTF8.GetBytes($text.Replace($homeCredentialSetting, $projectCredentialSetting))
        }
        foreach ($targetTool in $selectedTools) {
            $target = Join-Path $toolRoots[$targetTool] $package.Name
            $toolFiles = @($files | Where-Object { $targetTool -eq 'codex' -or $_ -cne 'agents/openai.yaml' })
            $changes = @(Get-CopyPlan $source $target $toolFiles $Update.IsPresent $projectConfig)
            @{
                Source = $source
                ProjectConfig = $projectConfig
                Result = [ordered]@{
                    tool = $targetTool
                    skill = $package.Name
                    path = $target
                    files = $toolFiles.Count
                    changes = $changes
                }
            }
        }
    })

    $summary = [ordered]@{
        status = if ($DryRun) { 'planned' } else { 'ok' }
        installations = @($plans | ForEach-Object { $_.Result })
    }
    if ($Scope -eq 'project') {
        $credentialHome = if ($UserHome) { Resolve-InstallPath $UserHome } else { Resolve-InstallPath $HOME }
        $credentialPlan = Get-ProjectCredentialPlan $installRoot $credentialHome
        $ignorePlan = Get-IgnorePlan $installRoot
        $summary['gitignore'] = @{ path = $ignorePlan.Path; rules = $ignorePlan.Rules }
        $summary['credential'] = @{ path = $credentialPlan.Path; action = $credentialPlan.Action }
        if (-not $DryRun) {
            if ($ignorePlan.Rules.Count -gt 0) { Write-IgnoreRules $ignorePlan }
            if ($credentialPlan.Action -eq 'copy') { Copy-ProjectCredential $credentialPlan $installRoot }
        }
    }
    if (-not $DryRun) {
        foreach ($plan in $plans) {
            foreach ($change in $plan.Result.changes) {
                $destinationPath = Join-Path $plan.Result.path $change.path
                $parentPath = [IO.Path]::GetDirectoryName($destinationPath)
                Assert-OrdinaryDirectory $parentPath
                if ($change.action -eq 'update') {
                    $null = Get-OrdinaryFile $destinationPath
                }
                $null = [IO.Directory]::CreateDirectory($parentPath)
                if ($change.path -ceq $configFile -and $null -ne $plan.ProjectConfig) {
                    $mode = if ($change.action -eq 'update') { [IO.FileMode]::Create } else { [IO.FileMode]::CreateNew }
                    $stream = [IO.File]::Open($destinationPath, $mode, [IO.FileAccess]::Write)
                    try {
                        $stream.Write($plan.ProjectConfig, 0, $plan.ProjectConfig.Length)
                    } finally {
                        $stream.Dispose()
                    }
                } else {
                    [IO.File]::Copy((Get-PackageSourcePath $plan.Source $change.path), $destinationPath, ($change.action -eq 'update'))
                }
            }
        }
    }
    $summary | ConvertTo-Json -Depth 6
    exit 0
} catch {
    [Console]::Error.WriteLine((@{ status = 'error'; message = $_.Exception.Message } | ConvertTo-Json -Compress))
    exit 1
}
