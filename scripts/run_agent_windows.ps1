# Run from a local Windows copy, never from a WSL share.
# powershell -ExecutionPolicy Bypass -File .\scripts\run_agent_windows.ps1
if ($PSScriptRoot.StartsWith('\\')) {
    throw "Sync to a local Windows path first."
}
$ErrorActionPreference = "Stop"
$previousToken = $env:AGENT_TOKEN
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $python = ".venv-win\Scripts\python.exe"
    if (!(Test-Path $python)) {
        throw "Missing .venv-win. Set up the Windows virtual environment first."
    }
    if (!(Test-Path ".env.windows")) {
        throw "Create .env.windows and set AGENT_TOKEN first."
    }
    # Read only the agent credential and never print its value.
    $env:AGENT_TOKEN = $null
    foreach ($line in Get-Content ".env.windows") {
        if ($line -match '^\s*AGENT_TOKEN\s*=\s*(.*?)\s*$') {
            $env:AGENT_TOKEN = $Matches[1].Trim('"').Trim("'")
        }
    }
    # Load every live profile except those marked "enabled: false".
    $profiles = @()
    foreach ($file in Get-ChildItem "configs/live/*.yaml" | Sort-Object Name) {
        if (Select-String -Path $file.FullName -Pattern '^\s*enabled:\s*false\b' -Quiet) {
            Write-Host "Skipping disabled profile $($file.Name)"
            continue
        }
        $profiles += @("--profile", "configs/live/$($file.Name)")
    }
    if ($profiles.Count -eq 0) {
        throw "No enabled live profile found in configs/live."
    }
    & $python -m crawler.agent @profiles
    exit $LASTEXITCODE
}
finally {
    $env:AGENT_TOKEN = $previousToken
    Pop-Location
}
