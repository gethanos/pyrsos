# SPDX-License-Identifier: AGPL-3.0-or-later
# The Pyrsos simulation demo in one line, on Windows, in PowerShell:
#
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
#
# Installs git with winget if it is missing, and uv with its own installer from
# astral.sh; clones Pyrsos into $HOME\pyrsos or updates that clone, installs it
# and starts the demo. Run it again to update. PYRSOS_DIR names another
# directory; PYRSOS_NO_START=1 stops before the demo starts. It runs on Windows
# PowerShell 5.1, which Windows comes with, and on PowerShell 7.

function Invoke-PyrsosTry {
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
    uv sync --extra gateway
    if ($LASTEXITCODE -ne 0) { Fail 'installing Pyrsos failed'; return }
    $commit = git rev-parse --short=12 HEAD
    Say "installed version $commit in $dir"
    if ($env:PYRSOS_NO_START -eq '1') {
        Say "start the demo with: cd $dir; uv run python -m pyrsos.demo"
        return
    }
    Say "starting the demo; stop it with Ctrl+C, start it again with: cd $dir; uv run python -m pyrsos.demo"
    uv run python -m pyrsos.demo
}

# Output is not captured, so what git, uv and the demo print reaches the window.
# A setup step that fails sets the status; the demo's own ending, Ctrl+C
# included, does not. Run as a file (as CI does), the script exits with the
# status. Run through iex, it must not exit, which would close a window the
# operator pasted it into: a failure ends in an error instead, so the one-line
# command's powershell -c exits non-zero.
$script:PyrsosStatus = 0
Invoke-PyrsosTry
if ($PSCommandPath) { exit $script:PyrsosStatus }
if ($script:PyrsosStatus -ne 0) { throw 'pyrsos: setup stopped; see the message above.' }
