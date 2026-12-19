# Run this script from the WSL checkout in Windows PowerShell.
param(
    [Parameter(Mandatory = $true)]
    [string]$Destination
)

$ErrorActionPreference = "Stop"
$source = [System.IO.Path]::GetDirectoryName($PSScriptRoot)
if ($source -notmatch '^\\\\(wsl\.localhost|wsl\$)\\') {
    throw "Run sync_to_windows.ps1 from the WSL checkout."
}
$target = (Get-Item -LiteralPath $Destination).FullName
if ($target -notmatch '^[A-Za-z]:\\.+' -or $target -eq $source) {
    throw "Choose an existing local Windows project directory."
}
$python = Join-Path $target ".venv-win\Scripts\python.exe"
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Missing .venv-win in the destination project."
}

# Only mirror package code and configuration. Preserve local scripts and secrets.
function Copy-CrawlerFiles {
    param([string]$From, [string]$To, [string[]]$Options)
    Write-Host "Copying $From -> $To $Options"
    & robocopy $From $To @Options /R:1 /W:1 /XJ /XF ".env*" ".venv*" ".git" `
        /XD ".env*" ".venv*" "var" "scratch" ".git"
    if ($LASTEXITCODE -ge 8) {
        throw "Robocopy failed with exit code $LASTEXITCODE."
    }
}

foreach ($folder in @("src", "configs")) {
    Copy-CrawlerFiles (Join-Path $source $folder) (Join-Path $target $folder) @("/MIR")
}
Copy-CrawlerFiles (Join-Path $source "scripts") (Join-Path $target "scripts") @("/E")
Copy-CrawlerFiles $source $target @("pyproject.toml", "README.md")

Push-Location -LiteralPath $target
try {
    & $python -m pip install --no-deps -e .
    if ($LASTEXITCODE -ne 0) {
        throw "Editable install failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
Write-Host "Synced src, configs, scripts, pyproject.toml and README.md to $target."
exit 0
