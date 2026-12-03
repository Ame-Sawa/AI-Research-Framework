#requires -Version 5.1
[CmdletBinding(DefaultParameterSetName = 'Parse')]
param(
    [Parameter(Mandatory, Position = 0, ParameterSetName = 'Parse')]
    [string]$InputPath,
    [Parameter(ParameterSetName = 'Parse')]
    [string]$OutputPath,
    [Parameter(ParameterSetName = 'Parse')]
    [ValidateSet('auto', 'flash', 'basic', 'standard', 'advanced')]
    [string]$Tier = 'auto',
    [Parameter(ParameterSetName = 'Parse')]
    [ValidatePattern('^[a-zA-Z0-9-]+$')]
    [string]$Gpu = 'T4',
    [Parameter(ParameterSetName = 'Parse')]
    [ValidateRange(1, 720)]
    [int]$TimeoutMinutes = 45,
    [string]$WorkspaceRoot = $ExecutionContext.SessionState.Path.CurrentFileSystemLocation.Path,
    [Parameter(Mandatory, ParameterSetName = 'Connect')]
    [switch]$Connect
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$bin = Join-Path $env:LOCALAPPDATA 'MinerU/Colab/venv/Scripts'
$cli = Join-Path $bin 'colab.exe'
$python = Join-Path $bin 'python.exe'
if (-not (Test-Path -LiteralPath $cli -PathType Leaf) -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The user-level Colab CLI is missing. See the MinerU skill reference colab.md.'
}

$root = Get-Item -LiteralPath $WorkspaceRoot -Force
if (-not ($root -is [IO.DirectoryInfo]) -or ($root.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'WorkspaceRoot must be a filesystem directory and cannot be a symbolic link or junction.'
}
$workspace = $root.FullName
$workspacePrefix = $workspace.TrimEnd('\') + '\'

function Assert-WorkspacePath([string]$Path) {
    if (-not $Path.StartsWith($workspacePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Colab output must stay inside the workspace: $workspace"
    }
    $current = $workspace
    foreach ($part in $Path.Substring($workspacePrefix.Length).Split('\')) {
        $current = Join-Path $current $part
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Colab output cannot follow a symbolic link or junction: $current"
        }
    }
}

function Invoke-Colab {
    $saved = @{}
    try {
        foreach ($name in $cliEnvironment.Keys) {
            $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, $cliEnvironment[$name], 'Process')
        }
        & $cli @args
        if ($LASTEXITCODE -ne 0) { throw "Colab CLI command '$($args[0])' failed ($LASTEXITCODE)." }
    } finally {
        foreach ($name in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
        }
    }
}

if (-not $Connect) {
    $source = Get-Item -LiteralPath $InputPath
    if ($source.PSIsContainer -or $source.Extension -notmatch '^\.[a-zA-Z0-9]+$' -or $source.Length -eq 0) {
        throw 'Select one non-empty document with a file extension.'
    }
    if (-not $OutputPath) { $OutputPath = "outputs/colab-mineru/$($source.BaseName).mineru.zip" }
    if (-not [IO.Path]::IsPathRooted($OutputPath)) { $OutputPath = Join-Path $workspace $OutputPath }
    $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
    $destination = [IO.Path]::GetFullPath($path)
    Assert-WorkspacePath $destination
    if ([IO.Path]::GetExtension($destination) -ne '.zip' -or (Test-Path -LiteralPath $destination)) {
        throw 'Output must be a new .zip file.'
    }
}

$session = 'mineru-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$stateRoot = Join-Path $workspace '.mineru/colab'
$ignore = Join-Path $stateRoot '.gitignore'
Assert-WorkspacePath $ignore
$profile = Join-Path $stateRoot $session
Assert-WorkspacePath $profile
$temp = Join-Path $profile 'temp'
$appData = Join-Path $profile 'AppData/Roaming'
$localAppData = Join-Path $profile 'AppData/Local'
$cliEnvironment = @{
    USERPROFILE = $profile; HOME = $profile; APPDATA = $appData; LOCALAPPDATA = $localAppData
    TEMP = $temp; TMP = $temp; PYTHONDONTWRITEBYTECODE = '1'
    JUPYTER_CONFIG_DIR = (Join-Path $profile 'jupyter/config')
    JUPYTER_DATA_DIR = (Join-Path $profile 'jupyter/data')
    JUPYTER_RUNTIME_DIR = (Join-Path $profile 'jupyter/runtime')
}

if (-not $Connect) {
    @'
import sys
import keyring

sys.exit(0 if keyring.get_password("google-colab-cli", "oauth_token") else 1)
'@ | & $python -B -
    if ($LASTEXITCODE -ne 0) { throw 'Run parse-colab.ps1 -Connect in an interactive PowerShell first and authorize Google.' }
}

foreach ($directory in $temp,$appData,$localAppData) { $null = [IO.Directory]::CreateDirectory($directory) }
if (-not (Test-Path -LiteralPath $ignore)) { [IO.File]::WriteAllText($ignore, "*`n!.gitignore`n") }
if ($Connect) {
    Invoke-Colab sessions
    return
}

$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
$partial = "$destination.$session.partial"
$statusPath = "$partial.status"
$remoteInput = '/content/mineru-input' + $source.Extension.ToLowerInvariant()
$remoteOutput = '/content/mineru-result.zip'
$worker = Join-Path $PSScriptRoot 'parse_remote.py'
$accelerator = @()
if ($Gpu -ne 'cpu') { $accelerator = @('--gpu', $Gpu) }

$created = $false
try {
    Write-Host "Creating Colab session $session"
    Invoke-Colab new -s $session @accelerator
    $created = $true
    Invoke-Colab upload -s $session $source.FullName $remoteInput
    Invoke-Colab upload -s $session $worker '/content/mineru-worker.py'
    Invoke-Colab exec -s $session --timeout 45 --env "MINERU_COLAB_INPUT=$remoteInput" --env "MINERU_COLAB_TIER=$Tier" --env 'MINERU_COLAB_MODE=start' -f $worker
    $deadline = [DateTime]::UtcNow.AddMinutes($TimeoutMinutes)
    Write-Host 'MinerU is installing or parsing on Colab.'
    do {
        Invoke-Colab download -s $session '/content/mineru-status.json' $statusPath | Out-Null
        $status = Get-Content -Raw -LiteralPath $statusPath | ConvertFrom-Json
        if ($status.state -eq 'failed') { throw "MinerU failed on Colab: $($status.error)" }
        if ($status.state -eq 'completed') { break }
        if ($status.state -ne 'running') { throw 'Unexpected MinerU job status.' }
        if ([DateTime]::UtcNow -ge $deadline) { throw "MinerU did not finish within $TimeoutMinutes minutes." }
        Start-Sleep -Seconds 10
    } while ($true)
    Invoke-Colab download -s $session $remoteOutput $partial
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
    }
    $archive = [IO.Compression.ZipFile]::OpenRead($partial)
    try {
        if (-not $archive.GetEntry('markdown.md')) { throw 'The ZIP returned by MinerU has no markdown.md.' }
    } finally { $archive.Dispose() }
    [IO.File]::Move($partial, $destination)
    Write-Output $destination
} finally {
    if ($created) {
        try { Invoke-Colab stop -s $session }
        catch { Write-Warning "Could not stop $session. Its CLI state is in $profile\.config\colab-cli." }
    }
    [IO.File]::Delete($partial)
    [IO.File]::Delete($statusPath)
}
