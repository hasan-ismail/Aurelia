<#
.SYNOPSIS
    Sets up Aurelia Voice (npu-dictate): a Python venv with its packages, the Silero VAD model,
    and one or more Whisper models in OpenVINO format.

.DESCRIPTION
    Safe to run again: anything already in place is skipped. Nothing outside -Root and this
    project's assets folder is touched.

      1. Finds Python 3.10+ (the py launcher first, then python.exe on PATH).
      2. Creates the venv at <Root>\npu-env if it is missing.
      3. pip-installs requirements.txt (and requirements-dev.txt with -Dev).
      4. Downloads silero_vad.onnx (MIT, snakers4/silero-vad v6.3) into npu_dictate\assets.
      5. Downloads Intel's pre-converted Whisper models from huggingface.co/OpenVINO into
         <Root>\<model>, e.g. C:\npu\whisper-base-int8.
      6. Creates the NPU compile cache folder <Root>\npu_cache.

.EXAMPLE
    .\tools\setup.ps1
    .\tools\setup.ps1 -Models whisper-base-int8, whisper-small-int8 -Dev
#>
[CmdletBinding()]
param(
    [string]$Root = 'C:\npu',
    [string[]]$Models = @('whisper-base-int8'),
    [string]$Python = '',
    [switch]$Dev
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# "powershell -File setup.ps1 -Models a,b" passes "a,b" as one string, so split it ourselves.
$Models = @($Models | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })

$project = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$venv = Join-Path $Root 'npu-env'
$venvPy = Join-Path $venv 'Scripts\python.exe'

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

# Native tools write warnings to stderr; on PowerShell 5.1 that must not abort the script.
function Invoke-Native([string]$What, [scriptblock]$Block) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Block } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}

function Get-RemoteFile([string]$Url, [string]$Destination, [long]$ExpectedSize = -1) {
    if (Test-Path $Destination) {
        if ($ExpectedSize -lt 0 -or (Get-Item $Destination).Length -eq $ExpectedSize) { return $false }
    }
    New-Item -ItemType Directory -Force (Split-Path -Parent $Destination) | Out-Null
    $part = "$Destination.part"
    Invoke-Native "Download of $Url" { curl.exe --fail --location --silent --show-error --retry 3 --output $part $Url }
    if ($ExpectedSize -ge 0 -and (Get-Item $part).Length -ne $ExpectedSize) {
        Remove-Item $part -Force
        throw "Size mismatch for $Url"
    }
    Move-Item -Force $part $Destination
    return $true
}

# 1. Python
Write-Step 'Finding Python 3.10 or newer'
if (-not $Python) {
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        $Python = (& py.exe -3 -c 'import sys; print(sys.executable)').Trim()
    } elseif (Get-Command python.exe -ErrorAction SilentlyContinue) {
        $Python = (Get-Command python.exe).Source
    }
}
if (-not $Python -or -not (Test-Path $Python)) { throw 'Python 3.10+ was not found. Install it from python.org, then run this again.' }
# No quotes inside the Python code: PowerShell 5.1 strips them when calling native programs.
$version = (& $Python -c 'import sys; print(*sys.version_info[:2], sep=chr(46))').Trim()
if ([version]$version -lt [version]'3.10') { throw "Python $version is too old; 3.10 or newer is needed." }
Write-Host "    $Python (Python $version)"

# 2. venv
New-Item -ItemType Directory -Force $Root | Out-Null
if (Test-Path $venvPy) {
    Write-Step "venv already exists at $venv"
} else {
    Write-Step "Creating the venv at $venv"
    Invoke-Native 'venv creation' { & $Python -m venv $venv }
}

# 3. packages
$requirements = if ($Dev) { 'requirements-dev.txt' } else { 'requirements.txt' }
Write-Step "Installing packages from $requirements (OpenVINO, PySide6, sounddevice, ONNX Runtime...)"
Invoke-Native 'pip install' { & $venvPy -m pip install --disable-pip-version-check --quiet -r (Join-Path $project $requirements) }

# 4. Silero VAD
Write-Step 'Silero VAD model'
$vad = Join-Path $project 'npu_dictate\assets\silero_vad.onnx'
if (Get-RemoteFile 'https://github.com/snakers4/silero-vad/raw/v6.3/src/silero_vad/data/silero_vad.onnx' $vad 2204103) {
    Write-Host "    downloaded to $vad"
} else {
    Write-Host '    already present'
}

# 5. Whisper models
foreach ($model in $Models) {
    $repo = "OpenVINO/$model-ov"
    $target = Join-Path $Root $model
    Write-Step "Whisper model $model (from huggingface.co/$repo) -> $target"
    $files = Invoke-RestMethod "https://huggingface.co/api/models/$repo/tree/main"
    foreach ($file in $files) {
        if ($file.type -ne 'file' -or $file.path -in @('README.md', '.gitattributes')) { continue }
        $url = "https://huggingface.co/$repo/resolve/main/$($file.path)"
        if (Get-RemoteFile $url (Join-Path $target $file.path) ([long]$file.size)) {
            Write-Host ('    {0,-36} {1,8:N1} MB' -f $file.path, ($file.size / 1MB))
        }
    }
    if (-not (Test-Path (Join-Path $target 'openvino_encoder_model.xml'))) { throw "$model is incomplete: no openvino_encoder_model.xml" }
}

# 6. NPU compile cache
New-Item -ItemType Directory -Force (Join-Path $Root 'npu_cache') | Out-Null

Write-Step 'Done'
Write-Host "    Run it:    $venvPy -m npu_dictate          (from $project)"
Write-Host "    Console:   $venvPy -m npu_dictate --console"
