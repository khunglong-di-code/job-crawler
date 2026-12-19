# Resolve relative paths from the repository, including a WSL UNC checkout.
$ErrorActionPreference = "Stop"
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    if (!(Test-Path -LiteralPath ".env.windows" -PathType Leaf)) {
        throw "Missing .env.windows. Copy .env.windows.example and set MinIO keys."
    }

    $python = ".\.venv-win\Scripts\python.exe"
    if (!(Test-Path -LiteralPath $python)) {
        & py -3 -m venv .venv-win
        if ($LASTEXITCODE -ne 0) { throw "Could not create .venv-win with py -3." }
    }

    # Retry setup after an interrupted install, but keep normal runs offline
    # until the crawler itself starts.
    & $python -c "import importlib.util as u; exit(u.find_spec('crawler') is None)"
    if ($LASTEXITCODE -ne 0) {
        # Constrain runtime dependencies without installing development tools.
        & $python -m pip install -c requirements.lock.txt -e .
        if ($LASTEXITCODE -ne 0) {
            # WSL pins can lack Windows wheels. Retry with pyproject.toml versions.
            & $python -m pip install -e .
        }
        if ($LASTEXITCODE -ne 0) {
            # lxml may lack a Windows wheel. Install all other declared dependencies.
            $readDeps = @'
import tomllib
from pathlib import Path
project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
for dependency in project["dependencies"]:
    if dependency != "lxml":
        print(dependency)
'@
            $deps = $readDeps | & $python -
            if ($LASTEXITCODE -ne 0) { throw "Cannot read pyproject.toml." }
            & $python -m pip install @deps
            if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
            & $python -m pip install --no-deps -e .
            if ($LASTEXITCODE -ne 0) { throw "Crawler installation failed." }
        }
    }

    # Propagate COMPLETE, INCOMPLETE and FAILED to the calling shell.
    & $python -m crawler run itviec --storage minio `
        --env-file .env.windows --profile-dir configs/live
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
