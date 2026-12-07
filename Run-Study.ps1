[CmdletBinding()]
param(
    [string]$ScapsExe = $env:SCAPS_EXE,
    [string]$RunDirectory = (Join-Path $PSScriptRoot ("runs/" + [DateTime]::UtcNow.ToString("yyyyMMdd-HHmmss"))),
    [string]$RuntimeDirectory = (Join-Path ([IO.Path]::GetTempPath()) "HelioLoop-runtime-v1"),
    [string]$Python,
    [string]$Study,
    [string]$StudyHash,
    [string]$ModelEndpoint,
    [string]$ModelName = "pv-planner",
    [switch]$Tandem,
    [ValidateSet("v1", "v1b")][string]$TandemProtocol,
    [switch]$VerifyOnly
)
$ErrorActionPreference = "Stop"
if ($Tandem -and $Study) { throw "The tandem extension uses its own locked reference protocol." }
if ($TandemProtocol -and !$Tandem) { throw "-TandemProtocol requires -Tandem." }
$protocolArgs = @()
if ($TandemProtocol) { $protocolArgs = @("--protocol", $TandemProtocol) }
$module = if ($Tandem) { "pvagent.two_terminal" } else { "pvagent" }
$RunDirectory = [IO.Path]::GetFullPath($RunDirectory)
$RuntimeDirectory = [IO.Path]::GetFullPath($RuntimeDirectory)
if ($Study) { $Study = (Resolve-Path -LiteralPath $Study).Path }
New-Item -ItemType Directory -Path $RuntimeDirectory -Force | Out-Null

function Get-CheckedFile($Url, $Destination, $Hash) {
    if ((Test-Path -LiteralPath $Destination) -and ((Get-FileHash -LiteralPath $Destination).Hash -ieq $Hash)) { return }
    $partial = "$Destination.$PID.download"
    & curl.exe --fail --location --silent --show-error --retry 2 --output $partial $Url
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $partial).Hash -ine $Hash) {
        throw "Download failed verification for $Destination"
    }
    Move-Item -LiteralPath $partial -Destination $Destination -Force
}

Push-Location -LiteralPath $PSScriptRoot
$server = $null
try {
    $venv = Join-Path $RuntimeDirectory "env/Scripts/python.exe"
    if (!(Test-Path -LiteralPath $venv)) {
        if (!$Python) {
            $bundled = Join-Path $env:USERPROFILE ".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
            if (Test-Path -LiteralPath $bundled) { $Python = $bundled }
            elseif (Get-Command py.exe -ErrorAction SilentlyContinue) { $Python = (& py.exe -3.12 -c "import sys; print(sys.executable)") }
            else { $Python = "python.exe" }
        }
        & $Python -c "import sys; assert sys.version_info[:2] == (3, 12), 'Use Python 3.12'"
        if ($LASTEXITCODE -ne 0) { throw "Set -Python to a working Python 3.12 executable" }
        & $Python -m venv (Join-Path $RuntimeDirectory "env")
        if ($LASTEXITCODE -ne 0) { throw "Could not create the Python environment" }
    }
    $lock = (Get-FileHash -LiteralPath requirements.lock).Hash
    $stamp = Join-Path $RuntimeDirectory "requirements.sha256"
    if (!(Test-Path -LiteralPath $stamp) -or ((Get-Content -Raw -LiteralPath $stamp).Trim() -ne $lock)) {
        & $venv -m pip install --disable-pip-version-check -r requirements.lock
        if ($LASTEXITCODE -ne 0) { throw "Installing the locked dependencies failed" }
        Set-Content -LiteralPath $stamp -Value $lock -Encoding ascii
    }
    $env:PYTHONDONTWRITEBYTECODE = "1"
    if ($VerifyOnly) {
        & $venv -m $module verify --run-dir $RunDirectory @protocolArgs
        if ($LASTEXITCODE -ne 0) { throw "Evidence verification failed" }
        return
    }
    if (!$ScapsExe) {
        $choices = @(
            (Join-Path $env:USERPROFILE "Downloads/SCRAPS 3312/scaps3312.exe"),
            (Join-Path ${env:ProgramFiles(x86)} "Scaps3312/scaps3312.exe"),
            (Join-Path $env:ProgramFiles "Scaps3312/scaps3312.exe")
        )
        $ScapsExe = $choices | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    }
    if (!$ScapsExe -or !(Test-Path -LiteralPath $ScapsExe)) { throw "Provide -ScapsExe with the installed SCAPS 3.3.12 executable path" }
    if (!$ModelEndpoint) {
        $weights = Join-Path $RuntimeDirectory "planner.gguf"
        $archive = Join-Path $RuntimeDirectory "llama.zip"
        Get-CheckedFile "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf" $weights "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
        Get-CheckedFile "https://github.com/ggml-org/llama.cpp/releases/download/b12644/llama-b12644-bin-win-cpu-x64.zip" $archive "245c62729788171ee29259cc7c6a69ed2af79701dc537983d677c841d9076029"
        $bin = Join-Path $RuntimeDirectory "llama"
        Expand-Archive -LiteralPath $archive -DestinationPath $bin -Force
        $serverExe = (Get-ChildItem -LiteralPath $bin -Recurse -Filter llama-server.exe | Select-Object -First 1).FullName
        $portProbe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
        $portProbe.Start()
        $port = $portProbe.LocalEndpoint.Port
        $portProbe.Stop()
        $ModelEndpoint = "http://127.0.0.1:$port/v1"
        $argsLine = '-m "' + $weights + '" --host 127.0.0.1 --alias pv-planner --port ' + $port + ' -c 4096 -t 3 -np 1 --no-webui'
        $server = Start-Process -FilePath $serverExe -ArgumentList $argsLine -WindowStyle Hidden -PassThru
        $ready = $false
        for ($try = 0; $try -lt 60; $try++) {
            if ($server.HasExited) { throw "The local model server exited during startup" }
            try { $ready = (Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 2).status -eq "ok" } catch {}
            if ($ready) { break }
            Start-Sleep -Milliseconds 1000
        }
        if (!$ready) { throw "The local model server did not become ready" }
        $env:PV_MODEL_FILE = $weights
        $env:PV_SERVER_FILE = $serverExe
        $ModelName = "pv-planner"
    }
    $runArgs = @("-m", $module, "run", "--run-dir", $RunDirectory, "--scaps", $ScapsExe,
                 "--endpoint", $ModelEndpoint, "--model", $ModelName)
    if ($Study) { $runArgs += @("--study", $Study, "--study-sha256", $StudyHash) }
    & $venv @runArgs @protocolArgs
    $campaignExit = $LASTEXITCODE
    if ($campaignExit -ne 0 -and !($Tandem -and $campaignExit -eq 2)) { throw "Research run incomplete. Inspect $RunDirectory/result.json and the journal." }
    & $venv -m $module verify --run-dir $RunDirectory @protocolArgs
    if ($LASTEXITCODE -ne 0) { throw "Evidence verification failed" }
    if ($campaignExit -eq 2) { exit 2 }
} finally {
    if ($server -and !$server.HasExited) { $server.Kill(); $server.WaitForExit() }
    Pop-Location
}

