# SPDX-License-Identifier: AGPL-3.0-or-later
# Pyrsos in one line, on Windows, in PowerShell. The simulation demo, no radio needed:
#
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
#
# A station with a real radio, set up in the browser:
#
#   powershell -ExecutionPolicy ByPass -c "& ([scriptblock]::Create((irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1))) station"
#
# Installs git with winget if it is missing, and uv with its own installer from
# astral.sh; clones Pyrsos into $HOME\pyrsos or updates that clone, installs it
# and starts the demo, or the gateway with the station file
# $HOME\pyrsos-station.toml: in setup mode while that file does not exist, from it
# once it does. For a station it also puts Hamlib, from Hamlib's own release, into
# %LOCALAPPDATA%\Pyrsos. Run it again to update. PYRSOS_DIR names another
# directory, PYRSOS_STATION another station file; PYRSOS_NO_START=1 stops before
# anything starts. Nothing asks for an administrator but the installer of git. It
# runs on Windows PowerShell 5.1, which Windows comes with, and on PowerShell 7.

param([string]$What = 'demo')

function Invoke-PyrsosTry([string]$what) {
    $repo = 'https://github.com/gethanos/pyrsos.git'
    $dir = if ($env:PYRSOS_DIR) { $env:PYRSOS_DIR } else { Join-Path $HOME 'pyrsos' }

    function Say([string]$text) { Write-Host "pyrsos: $text" }
    function Fail([string]$text) {
        Write-Host "pyrsos: $text" -ForegroundColor Red
        $script:PyrsosStatus = 1
    }
    function Found([string]$name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }
    function Update-Path {
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
            [Environment]::GetEnvironmentVariable('Path', 'User') + ';' +
            (Join-Path $HOME '.local\bin')
    }

    # Fetched once: the folder appears only when all of it is there and was checked.
    function Install-Hamlib {
        $name = 'hamlib-w64-4.7.1'
        $sum = '5b2a5d6efc37171c24ee6ac44e6304710219859f30fa4dfc77688f71b3440402'
        $folder = Join-Path $env:LOCALAPPDATA 'Pyrsos'
        if (Test-Path (Join-Path $folder "$name\bin\rigctld.exe")) { return $true }
        Say 'fetching Hamlib 4.7.1 (https://github.com/Hamlib/Hamlib)'
        $part = Join-Path $folder ('part-' + [guid]::NewGuid().ToString('N'))
        try {
            New-Item -ItemType Directory -Force $part | Out-Null
            $zip = Join-Path $part 'hamlib.zip'
            $ProgressPreference = 'SilentlyContinue'  # its bar makes PowerShell 5.1 very slow
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -OutFile $zip `
                "https://github.com/Hamlib/Hamlib/releases/download/4.7.1/$name.zip"
            if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sum) {
                Fail 'what was fetched is not Hamlib 4.7.1; nothing was installed.'
                return $false
            }
            Expand-Archive -ErrorAction Stop $zip $part
            Move-Item -Force -ErrorAction Stop (Join-Path $part $name) $folder
            return $true
        } catch {
            Fail "Hamlib could not be installed: $_"
            return $false
        } finally {
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $part
        }
    }

    if ($what -notin 'demo', 'station') {
        Fail "unknown choice '$what': nothing for the demo, or 'station' for a real radio."
        return
    }
    if ($what -eq 'station') {
        if (-not $env:LOCALAPPDATA) { Fail 'this station installation is for Windows; elsewhere use try.sh.'; return }
        $station = if ($env:PYRSOS_STATION) { $env:PYRSOS_STATION } else { Join-Path $HOME 'pyrsos-station.toml' }
        # Named from here; the gateway starts in the clone.
        $station = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($station)
    }

    if (-not (Found git)) {
        if (Found winget) {
            Say 'installing git with winget'
            winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
            Update-Path
        }
        if (-not (Found git)) {
            Fail 'git is needed: install it from https://git-scm.com/downloads/win, then run this again.'
            return
        }
    }

    if (-not (Found uv)) {
        Say 'installing uv (https://docs.astral.sh/uv/)'
        powershell -ExecutionPolicy ByPass -c 'irm https://astral.sh/uv/install.ps1 | iex'
        Update-Path
        if (-not (Found uv)) {
            Fail 'uv is installed but not found; open a new PowerShell window and run this again.'
            return
        }
    }

    if (Test-Path (Join-Path $dir '.git')) {
        $origin = git -C $dir remote get-url origin
        if ($origin -notmatch 'gethanos[/\\]pyrsos') {
            Fail "$dir is a clone of something else; set PYRSOS_DIR to another directory."
            return
        }
        # A pull fast-forwards over uncommitted changes that do not conflict, so they
        # are looked for first; files git does not track are the tester's own.
        $changed = git -C $dir status --porcelain --untracked-files=no
        if ($LASTEXITCODE -ne 0 -or $changed) {
            Fail "$dir has changes of its own; update it yourself, or set PYRSOS_DIR to another directory."
            return
        }
        Say "updating $dir"
        git -C $dir pull --ff-only
        if ($LASTEXITCODE -ne 0) {
            Fail "$dir has commits of its own; update it yourself, or set PYRSOS_DIR to another directory."
            return
        }
    } elseif (Test-Path $dir) {
        Fail "$dir exists and is not a Pyrsos clone; set PYRSOS_DIR to another directory."
        return
    } else {
        Say "cloning into $dir"
        git clone $repo $dir
        if ($LASTEXITCODE -ne 0) { Fail 'the clone failed'; return }
    }

    Set-Location $dir
    if ($what -eq 'station') {
        if (-not (Install-Hamlib)) { return }
        uv sync --extra gateway --extra modem
        $run = "uv run python -m pyrsos.gateway `"$station`""
        $name = 'the gateway'
    } else {
        uv sync --extra gateway
        $run = 'uv run python -m pyrsos.demo'
        $name = 'the demo'
    }
    if ($LASTEXITCODE -ne 0) { Fail 'installing Pyrsos failed'; return }
    $commit = git rev-parse --short=12 HEAD
    Say "installed version $commit in $dir"
    if ($env:PYRSOS_NO_START -eq '1') {
        Say "start $name with: cd $dir; $run"
        return
    }
    Say "starting $name; stop it with Ctrl+C, start it again with: cd $dir; $run"
    if ($what -eq 'station') { uv run python -m pyrsos.gateway $station } else { uv run python -m pyrsos.demo }
}

# Output is not captured, so what git, uv and the demo print reaches the window.
# A setup step that fails sets the status; the demo's own ending, Ctrl+C
# included, does not. Run as a file (as CI does), the script exits with the
# status. Run through iex, it must not exit, which would close a window the
# operator pasted it into: a failure ends in an error instead, so the one-line
# command's powershell -c exits non-zero.
$script:PyrsosStatus = 0
Invoke-PyrsosTry $What
if ($PSCommandPath) { exit $script:PyrsosStatus }
if ($script:PyrsosStatus -ne 0) { throw 'pyrsos: setup stopped; see the message above.' }
