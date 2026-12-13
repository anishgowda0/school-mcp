# School MCP installer for Windows: Brightspace, Gradescope, myPurdue and BoilerClasses.
#
#   irm https://raw.githubusercontent.com/anishgowda0/school-mcp/main/install.ps1 | iex
#
# Re-run the same command to update. Installs into %LOCALAPPDATA%\school-mcp and
# registers the "school" MCP server with Claude Code, Codex and Claude Desktop.
# Optional environment variables:
#   SCHOOL_MCP_DIR     install folder (default %LOCALAPPDATA%\school-mcp)
#   SCHOOL_MCP_SOURCE  local folder to install from instead of downloading (for testing)
#   SCHOOL_MCP_ARGS    extra arguments for `school-mcp setup`, e.g. "--yes --no-login"
#                      (not at Purdue? "--host https://yourschool.brightspace.com")

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # makes Invoke-WebRequest much faster on PS 5.1
$Repo = 'anishgowda0/school-mcp'
$Branch = 'main'
$Dir = if ($env:SCHOOL_MCP_DIR) { $env:SCHOOL_MCP_DIR } else { Join-Path $env:LOCALAPPDATA 'school-mcp' }

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

function Test-Python($cmd, [string[]]$pre) {
    # A usable Python is 3.10+ and a regular Windows build: not MSYS2, and not the
    # Microsoft Store one (it silently redirects files written under AppData).
    try {
        $out = & $cmd @pre -c "import sys, sysconfig; print(sys.version_info >= (3, 10) and sysconfig.get_platform().startswith('win') and 'WindowsApps' not in sys.executable)" 2>$null
        return ($LASTEXITCODE -eq 0 -and "$out".Trim() -eq 'True')
    } catch { return $false }
}

function Find-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in @('-3.13', '-3.12', '-3.14', '-3.11', '-3.10', '-3')) {
            if (Test-Python 'py' @($v)) { return @('py', $v) }
        }
    }
    foreach ($c in @(Get-Command python -All -ErrorAction SilentlyContinue)) {
        if ($c.Source -notlike '*WindowsApps*' -and (Test-Python $c.Source @())) { return @($c.Source) }
    }
    foreach ($v in @('Python313', 'Python312', 'Python314', 'Python311')) {
        $p = Join-Path $env:LOCALAPPDATA "Programs\Python\$v\python.exe"
        if ((Test-Path $p) -and (Test-Python $p @())) { return @($p) }
    }
    return $null
}

Write-Host "School MCP installer (Brightspace, Gradescope, myPurdue, BoilerClasses)" -ForegroundColor Green

# 1. Python
Write-Step "Looking for Python 3.10+"
$py = Find-Python
if (-not $py) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Python 3.10+ is needed. Install it from https://www.python.org/downloads/ and run this again."
    }
    Write-Step "Installing Python 3.12 with winget (just for you, no admin)"
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
    $py = Find-Python
    if (-not $py) { throw "Python was installed but can't be found yet. Open a new PowerShell window and run this again." }
}
$pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)
Write-Host "    using: $(& $pyExe @pyArgs --version)"

# 2. Get the code
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$src = Join-Path $Dir 'src'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("school-mcp-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
try {
    if ($env:SCHOOL_MCP_SOURCE) {
        Write-Step "Copying from $env:SCHOOL_MCP_SOURCE"
        $from = $env:SCHOOL_MCP_SOURCE
    } else {
        Write-Step "Downloading $Repo ($Branch)"
        $zip = Join-Path $tmp 'src.zip'
        Invoke-WebRequest -UseBasicParsing "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $from = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
    }
    if (Test-Path $src) { Remove-Item -Recurse -Force $src }
    New-Item -ItemType Directory -Force -Path $src | Out-Null
    Get-ChildItem -Force $from | Where-Object { $_.Name -notin @('.git', '.venv', '.pytest_cache') } |
        Copy-Item -Destination $src -Recurse -Force
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

# 3. Private Python environment
$venv = Join-Path $Dir 'venv'
$vpy = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $vpy)) {
    Write-Step "Creating a private Python environment"
    & $pyExe @pyArgs -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Couldn't create the Python environment." }
}

# A running copy of the server locks its .exe and makes the update fail, so stop ours.
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path -like "$venv\*" } |
    ForEach-Object { Write-Host "    stopping running server (pid $($_.Id))"; Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }

Write-Step "Installing the server (a minute or two)"
& $vpy -m pip install --quiet --disable-pip-version-check --upgrade pip | Out-Null
& $vpy -m pip install --quiet --disable-pip-version-check --upgrade $src
if ($LASTEXITCODE -ne 0) { throw "pip install failed (see above). Close Claude/Codex and run this again." }

Write-Step "Installing the browser it logs in with (Chromium, ~150 MB, first time only)"
& $vpy -m playwright install chromium | Out-Host
if ($LASTEXITCODE -ne 0) { throw "Playwright couldn't install Chromium (see above)." }

# 4. Configure + register + log in
Write-Step "Setting up"
$exe = Join-Path $venv 'Scripts\school-mcp.exe'
$setupArgs = @('setup')
if ($env:SCHOOL_MCP_ARGS) { $setupArgs += ($env:SCHOOL_MCP_ARGS -split '\s+' | Where-Object { $_ }) }
& $exe @setupArgs
if ($LASTEXITCODE -ne 0) { throw "Setup failed (see above)." }

Write-Host ""
Write-Host "Installed in $Dir" -ForegroundColor Green
Write-Host "Log in again any time with:  & '$exe' login   /   & '$exe' login gradescope   /   & '$exe' login mypurdue"
