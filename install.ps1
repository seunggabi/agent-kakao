# One-line install: irm https://raw.githubusercontent.com/seunggabi/agent-kakao/main/install.ps1 | iex
# With Python 3.11 or later: installs agent-kakao with pip (or pipx when present), puts Python's Scripts folder on the
# user PATH, and runs doctor. Without it: offers the standalone agent-kakao.exe from the latest GitHub release instead,
# installed only if it matches the release's published SHA-256. Set $env:AGENT_KAKAO_EXE = "1" to take the exe anyway.
$ErrorActionPreference = "Stop"
$source = "git+https://github.com/seunggabi/agent-kakao"

function Add-UserPath($dir) {
    $userPath = "" + [Environment]::GetEnvironmentVariable("Path", "User")
    if (($userPath -split ";") -notcontains $dir) {
        [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $dir), "User")
        Write-Host "Added $dir to your PATH. Open a new terminal to use agent-kakao there."
    }
    $env:Path = "$env:Path;$dir"
}

function Install-Exe {
    $base = "https://github.com/seunggabi/agent-kakao/releases/latest/download"
    $dir = Join-Path $env:LOCALAPPDATA "Programs\agent-kakao"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("agent-kakao-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $exe = Join-Path $tmp "agent-kakao.exe"
    $sum = Join-Path $tmp "agent-kakao.exe.sha256"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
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
        Remove-Item $exe, $sum -Force
        throw "agent-kakao.exe does not match its published SHA-256 (expected $expected, got $actual). Nothing was installed."
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Move-Item -Force $exe (Join-Path $dir "agent-kakao.exe")
    Remove-Item $sum -Force
    Remove-Item $tmp -Force
    Write-Host "Installed agent-kakao.exe to $dir (SHA-256 $actual verified)."
    Add-UserPath $dir
    return $true
}

# The Microsoft Store "python" alias exists even without Python, so ask Python for its version instead of trusting Get-Command.
$version = ""
if (Get-Command python -ErrorAction SilentlyContinue) {
    try { $version = "" + (& python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null) } catch { $version = "" }
}
$pythonOk = ($version -match "^\d+\.\d+$") -and ([version]$version -ge [version]"3.11")
$useExe = $env:AGENT_KAKAO_EXE -eq "1"

if (-not $pythonOk -and -not $useExe) {
    if ($version -match "^\d+\.\d+$") {
        Write-Host "Python $version is too old; the pip install needs 3.11 or later." -ForegroundColor Yellow
    } else {
        Write-Host "Python 3.11 or later was not found." -ForegroundColor Yellow
    }
    try { $answer = Read-Host "Download the standalone agent-kakao.exe instead (no Python needed)? [Y/n]" } catch { $answer = "" }
    if ($answer -match "^\s*n") {
        Write-Host "Install Python first: winget install Python.Python.3.12" -ForegroundColor Yellow
        return
    }
    $useExe = $true
}

if ($useExe) {
    if (-not (Install-Exe)) { return }
} elseif (Get-Command pipx -ErrorAction SilentlyContinue) {
    pipx install --force $source
} else {
    python -m pip install --upgrade $source
    Add-UserPath (python -c "import sysconfig; print(sysconfig.get_path('scripts'))")
}

agent-kakao doctor
Write-Host ""
Write-Host "Next: agent-kakao init    (set up your own chat and the sending switch)"
