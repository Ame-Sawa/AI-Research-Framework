param(
    [string]$Target = (Join-Path $env:USERPROFILE ".codex\skills")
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
    if (Test-Path $dest) {
        Remove-Item -Recurse -Force $dest
    }
    Copy-Item -Path $skill.FullName -Destination $dest -Recurse -Force
    Write-Host "[OK] Installed $($skill.Name) -> $dest"
}

Write-Host "`nDone. Synced $($skills.Count) skills to $Target"
