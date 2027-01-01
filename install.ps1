# One-line install (pinned to a release tag; see README): irm https://raw.githubusercontent.com/seunggabi/agent-kakao/vX.Y.Z/install.ps1 | iex
# Installs the latest stable release, never main. With Python 3.11 or later: installs that release's tarball with pip
# (or pipx when present), puts Python's Scripts folder on the user PATH, and runs doctor. Without it: offers the
# standalone agent-kakao.exe from the latest GitHub release instead, installed only if it matches the release's
# published SHA-256. Set $env:AGENT_KAKAO_EXE = "1" to take the exe anyway (or without a prompt). Running it again over
# an exe install updates the exe. -Yes answers the exe question with yes; irm | iex cannot pass it, so run
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/seunggabi/agent-kakao/vX.Y.Z/install.ps1))) -Yes
# Back from the exe to pip, once Python 3.11 or later is installed: delete the exe's folder, then run this again.
#   Remove-Item -Recurse -Force "$env:LOCALAPPDATA\Programs\agent-kakao"
# That folder stays on your user PATH, harmlessly empty; remove it there too if you like.
param([switch]$Yes)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$api = "https://api.github.com/repos/seunggabi/agent-kakao/releases/latest"

# The tarball of the latest stable release (GitHub never lists a pre-release as latest), its tag checked as vX.Y.Z.
function Get-ReleaseSource {
    try {
        $tag = "" + (Invoke-RestMethod $api -Headers @{ Accept = "application/vnd.github+json" } -UseBasicParsing).tag_name
        $why = "unexpected tag '$tag'"
    } catch {
        $tag = ""
        $why = $_.Exception.Message
    }
    if ($tag -cnotmatch '^v[0-9]+\.[0-9]+\.[0-9]+\z') {
        Write-Host "Could not look up the latest agent-kakao release at ${api}: $why" -ForegroundColor Yellow
        Write-Host "Pick a version on https://github.com/seunggabi/agent-kakao/releases and install it by hand:" -ForegroundColor Yellow
        Write-Host "  pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/vX.Y.Z.tar.gz" -ForegroundColor Yellow
        return $null
    }
    $source = "https://github.com/seunggabi/agent-kakao/archive/refs/tags/$tag.tar.gz"
    Write-Host "Installing agent-kakao $tag from $source"
    return $source
}

function Add-UserPath($dir) {
    $userPath = "" + [Environment]::GetEnvironmentVariable("Path", "User")
    if (($userPath -split ";") -notcontains $dir) {
        [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $dir), "User")
        Write-Host "Added $dir to your PATH. Open a new terminal to use agent-kakao there."
    }
    $env:Path = "$env:Path;$dir"
}

$exeDir = Join-Path $env:LOCALAPPDATA "Programs\agent-kakao"

function Install-Exe {
    $base = "https://github.com/seunggabi/agent-kakao/releases/latest/download"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("agent-kakao-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $exe = Join-Path $tmp "agent-kakao.exe"
    $sum = Join-Path $tmp "agent-kakao.exe.sha256"
    try {
        try {
            Invoke-WebRequest "$base/agent-kakao.exe.sha256" -OutFile $sum -UseBasicParsing
            Invoke-WebRequest "$base/agent-kakao.exe" -OutFile $exe -UseBasicParsing
        } catch {
            Write-Host "Could not download agent-kakao.exe from the latest release: $($_.Exception.Message)" -ForegroundColor Yellow
            Write-Host "Install Python 3.11 or later instead (winget install Python.Python.3.12) and run this again." -ForegroundColor Yellow
            return $false
        }
        $expected = ((Get-Content $sum -Raw).Trim() -split "\s+")[0].ToLower()
        $actual = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
        if ($expected -notmatch "^[0-9a-f]{64}$" -or $actual -ne $expected) {
            throw "agent-kakao.exe does not match its published SHA-256 (expected $expected, got $actual). Nothing was installed."
        }
        New-Item -ItemType Directory -Force -Path $exeDir | Out-Null
        try {
            Move-Item -Force $exe (Join-Path $exeDir "agent-kakao.exe")
        } catch {
            throw "Could not replace $exeDir\agent-kakao.exe; it is probably running (an MCP client or watch). Close it and run this again. ($($_.Exception.Message))"
        }
        Write-Host "Installed agent-kakao.exe to $exeDir (SHA-256 $actual verified)."
        foreach ($notice in @("LICENSE", "THIRD_PARTY_NOTICES")) {  # its license and third-party notices, beside it
            try {
                Invoke-WebRequest "$base/$notice" -OutFile (Join-Path $exeDir $notice) -UseBasicParsing
            } catch {
                Write-Host "Could not download $notice ($($_.Exception.Message)); it is also inside agent-kakao.exe." -ForegroundColor Yellow
            }
        }
        Add-UserPath $exeDir
        return $true
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# The Microsoft Store "python" alias exists even without Python, so ask Python for its version instead of trusting Get-Command.
$version = ""
if (Get-Command python -ErrorAction SilentlyContinue) {
    try { $version = "" + (& python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null) } catch { $version = "" }
}
$pythonOk = ($version -match "^\d+\.\d+$") -and ([version]$version -ge [version]"3.11")
# Running this again over an earlier exe install updates the exe.
$useExe = ($env:AGENT_KAKAO_EXE -eq "1") -or (Test-Path (Join-Path $exeDir "agent-kakao.exe"))

if (-not $pythonOk -and -not $useExe) {
    if ($version -match "^\d+\.\d+$") {
        Write-Host "Python $version is too old; the pip install needs 3.11 or later." -ForegroundColor Yellow
    } else {
        Write-Host "Python 3.11 or later was not found." -ForegroundColor Yellow
    }
    # Only an explicit y downloads. Without a console Read-Host fails, and with stdin redirected it returns "" each
    # time: neither may count as yes. -Yes or AGENT_KAKAO_EXE=1 takes the exe without asking.
    $answer = ""
    if ($Yes) {
        $answer = "y"
    } else {
        try { $answer = "" + (Read-Host "Download the standalone agent-kakao.exe instead (no Python needed)? [y/n]") } catch { $answer = "" }
    }
    if ($answer -notmatch '^\s*y') {
        Write-Host "Nothing was installed. Install Python first: winget install Python.Python.3.12" -ForegroundColor Yellow
        Write-Host 'Or take the exe: answer y, run this with -Yes, or set $env:AGENT_KAKAO_EXE = "1" first.' -ForegroundColor Yellow
        return
    }
    $useExe = $true
}

if ($useExe) {
    if ($pythonOk -and $env:AGENT_KAKAO_EXE -ne "1") {
        Write-Host "Updating the agent-kakao.exe install. To use pip instead, delete $exeDir and run this again."
    }
    if (-not (Install-Exe)) { return }
} else {
    $source = Get-ReleaseSource
    if (-not $source) { return }
    if (Get-Command pipx -ErrorAction SilentlyContinue) {
        $global:LASTEXITCODE = 0
        pipx install --force $source
        if ($LASTEXITCODE) {
            Write-Host "pipx could not install agent-kakao. If an older install is in the way, remove it and install again" -ForegroundColor Yellow
            Write-Host "(your settings in ~/.agent-kakao stay):" -ForegroundColor Yellow
            Write-Host "  pipx uninstall agent-kakao; pipx install $source" -ForegroundColor Yellow
            return
        }
    } else {
        python -m pip install --upgrade $source
        Add-UserPath (python -c "import sysconfig; print(sysconfig.get_path('scripts'))")
    }
}

agent-kakao doctor
Write-Host ""
Write-Host "Next: agent-kakao init    (set up your own chat and the sending switch)"
