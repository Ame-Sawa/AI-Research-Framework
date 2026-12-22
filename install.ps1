param(
    [string]$Target = (Join-Path $env:USERPROFILE ".codex\skills"),
    [switch]$Bootstrap,
    [switch]$WithHooks,
    [switch]$WithRules,
    [switch]$WithCodexHook,
    [switch]$WithOpenCode,
    [switch]$WithSidecars,
    [switch]$ForceRules,
    [string]$AntigravityConfigDir = (Join-Path $env:USERPROFILE ".gemini\config"),
    [string]$CodexConfigDir = (Join-Path $env:USERPROFILE ".codex"),
    [string]$OpenCodeConfigDir = (Join-Path $env:USERPROFILE ".config\opencode")
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SourceRoot = Join-Path $RepoRoot "skills"

if (-not (Test-Path $SourceRoot)) {
    throw "Source skills directory not found: $SourceRoot"
}

New-Item -ItemType Directory -Force -Path $Target | Out-Null

$skills = Get-ChildItem -Path $SourceRoot -Directory
foreach ($skill in $skills) {
    $dest = Join-Path $Target $skill.Name
    if (Test-Path -LiteralPath $dest) {
        $resolved = (Resolve-Path -LiteralPath $dest).ProviderPath
        if ((Split-Path -Parent $resolved) -ne (Resolve-Path -LiteralPath $Target).ProviderPath -or
            $resolved -eq $skill.FullName) {
            throw "Invalid skill destination: $resolved"
        }
        Remove-Item -Recurse -Force -LiteralPath $resolved
    }
    Copy-Item -Path $skill.FullName -Destination $dest -Recurse -Force
    Write-Host "[OK] Installed $($skill.Name) -> $dest"
}

function Install-ConfigFile([string]$Source, [string]$Directory) {
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
    $file = Join-Path $Directory (Split-Path -Leaf $Source)
    if (Test-Path -LiteralPath $file) {
        if (-not $ForceRules) {
            Write-Host "[SKIP] $file exists. Use -ForceRules to replace it."
            return
        }
        Copy-Item -LiteralPath $file -Destination "$file.bak" -Force
    }
    Copy-Item -LiteralPath (Join-Path $RepoRoot $Source) -Destination $file -Force
    Write-Host "[OK] Installed $file"
}

if ($Bootstrap -or $WithHooks) {
    $installer = Join-Path $Target "anti-drift-harness\scripts\install_hooks.py"
    & python -X utf8 $installer install --config-dir $AntigravityConfigDir
    if ($LASTEXITCODE -ne 0) { throw "Antigravity hook installation failed" }
}
if ($Bootstrap -or $WithRules) {
    Install-ConfigFile "configs\antigravity\GEMINI.md" $AntigravityConfigDir
    Install-ConfigFile "configs\codex\AGENTS.md" $CodexConfigDir
}
if ($Bootstrap -or $WithCodexHook) {
    & python -X utf8 (Join-Path $RepoRoot "configs\codex\install_hook.py") $CodexConfigDir
    if ($LASTEXITCODE -ne 0) { throw "Codex hook installation failed" }
}
if ($Bootstrap -or $WithOpenCode) {
    Install-ConfigFile "configs\opencode\AGENTS.md" $OpenCodeConfigDir
    Install-ConfigFile "configs\opencode\opencode.jsonc" $OpenCodeConfigDir
}
if ($Bootstrap -or $WithSidecars) {
    & python -X utf8 (Join-Path $RepoRoot "sidecars\context-meter\install_sidecar.py") --config-dir $AntigravityConfigDir
    if ($LASTEXITCODE -ne 0) { throw "Antigravity sidecar installation failed" }
}

Write-Host "`nDone. Synced $($skills.Count) skills to $Target"
