$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot
$isRelease = Test-Path -LiteralPath 'RELEASE.json' -PathType Leaf
# A different release can keep serving its projects while a fresh copy is installed.
if ($isRelease -and (Test-Path -LiteralPath '.runtime/supervisor.lock' -PathType Leaf)) {
    $lockPath = Join-Path $repoRoot '.runtime/supervisor.lock'
    $probe = [System.IO.File]::Open($lockPath, 'Open', 'ReadWrite', 'ReadWrite')
    try {
        try { $probe.Lock(0L, 1L) }
        catch [System.IO.IOException] { throw 'Stop this copy of StructuraLab before updating its dependencies.' }
        $probe.Unlock(0L, 1L)
    } finally { $probe.Dispose() }
}
$sourcePorts = @(3000, 8000)
if ($isRelease) { $sourcePorts = @() }
foreach ($port in $sourcePorts) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $pending = $tcp.BeginConnect('127.0.0.1', $port, $null, $null)
        if ($pending.AsyncWaitHandle.WaitOne(500) -and $tcp.Connected) {
            throw "Port $port is in use. Stop StructuraLab before installing or rebuilding dependencies."
        }
    } finally { $tcp.Close() }
}
function Assert-Exit([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step failed (exit $LASTEXITCODE)." }
}
function Test-Python([string]$path) {
    # Compatible syntax with old Python installations on the same PATH.
    & $path -I -B -c "import platform, struct, sys; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and platform.machine().lower() in ('amd64','x86_64') else 1)" *> $null
    return ($LASTEXITCODE -eq 0)
}
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    $candidates = @()
    if ($env:STRUCTURALAB_PYTHON) {
        if (-not [IO.Path]::IsPathRooted($env:STRUCTURALAB_PYTHON)) { throw 'STRUCTURALAB_PYTHON must be an absolute Python executable path.' }
        $candidates += $env:STRUCTURALAB_PYTHON
    }
    $candidates += @(Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
    $candidates += @(Join-Path $env:USERPROFILE 'AppData\Local\Programs\Python\Python312\python.exe')
    foreach ($hive in @('HKCU:', 'HKLM:')) {
        $reg = Get-Item -LiteralPath "$hive\Software\Python\PythonCore\3.12\InstallPath" -ErrorAction SilentlyContinue
        if ($reg -and $reg.GetValue('')) { $candidates += Join-Path ($reg.GetValue('')) 'python.exe' }
    }
    $candidates += @(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object Source)
    $pythonPath = $candidates | Select-Object -Unique | Where-Object {
        $_ -and $_ -notlike '*\Microsoft\WindowsApps\*' -and (Test-Path -LiteralPath $_ -PathType Leaf) -and (Test-Python $_)
    } | Select-Object -First 1
    if (-not $pythonPath) { throw 'Install Windows x64 Python 3.12 and run Setup again.' }
    if ($isRelease) {
        & $pythonPath -I -B 'scripts/check_release.py'
        Assert-Exit 'Release integrity check'
    }
    & $pythonPath -I -B -m venv '.venv'
    Assert-Exit 'Virtual environment creation'
} else {
    if (-not (Test-Python '.\.venv\Scripts\python.exe')) { throw 'The existing .venv is not Windows x64 Python 3.12. Extract into a new folder; the old folder and data have been preserved.' }
    if ($isRelease) {
        & '.\.venv\Scripts\python.exe' -I -B 'scripts/check_release.py'
        Assert-Exit 'Release integrity check'
    }
}
$install = @('-I','-m','pip','--isolated','install','--disable-pip-version-check','--no-cache-dir','--no-input','--require-hashes','--only-binary=:all:','-r','requirements-win-x64.lock')
if (Test-Path -LiteralPath 'wheelhouse' -PathType Container) {
    $install += @('--no-index','--find-links',(Join-Path $repoRoot 'wheelhouse'))
    Write-Host 'Offline wheelhouse detected. No package index will be used.'
} else {
    $install += @('--index-url','https://pypi.org/simple')
    Write-Host 'No wheelhouse: installing hash-pinned dependencies from PyPI.'
}
& '.\.venv\Scripts\python.exe' @install
Assert-Exit 'Python dependency installation'
& '.\.venv\Scripts\python.exe' -m pip check
Assert-Exit 'Python dependency check'
if ($isRelease) {
    Write-Host 'Release ready. Run Start-StructuraLab.cmd. No Node.js required. MAFFT and US-align are optional.'
    return
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw 'Install Node.js 20.9+ for a source checkout; packaged releases do not need Node.js.' }
Push-Location -LiteralPath 'apps\web'
try {
    $env:NEXT_TELEMETRY_DISABLED = '1'
    & npm.cmd ci
    Assert-Exit 'Frontend dependency installation'
    & npm.cmd run build
    Assert-Exit 'Frontend build'
} finally { Pop-Location }
Write-Host 'Setup complete. Open Start-StructuraLab.cmd to launch the workspace.'
