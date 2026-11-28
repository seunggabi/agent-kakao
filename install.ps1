# One-line install: irm https://raw.githubusercontent.com/seunggabi/agent-kakao/main/install.ps1 | iex
# Installs agent-kakao with pip (or pipx when present), puts Python's Scripts folder on the user PATH, and runs doctor.
$ErrorActionPreference = "Stop"
$source = "git+https://github.com/seunggabi/agent-kakao"

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host "Python 3.11 or later is needed: winget install Python.Python.3.12" -ForegroundColor Yellow
    return
}
$version = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$version -lt [version]"3.11") {
    Write-Host "Python $version is too old; agent-kakao needs 3.11 or later." -ForegroundColor Yellow
    return
}

if (Get-Command pipx -ErrorAction SilentlyContinue) {
    pipx install --force $source
} else {
    python -m pip install --upgrade $source
    $scripts = python -c "import sysconfig; print(sysconfig.get_path('scripts'))"
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (($userPath -split ";") -notcontains $scripts) {
        [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $scripts), "User")
        Write-Host "Added $scripts to your PATH. Open a new terminal to use agent-kakao there."
    }
    $env:Path = "$env:Path;$scripts"
}

agent-kakao doctor
Write-Host ""
Write-Host "Next: agent-kakao init    (set up your own chat and the sending switch)"
