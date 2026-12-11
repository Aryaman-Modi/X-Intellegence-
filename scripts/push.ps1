# Push the repo to GitHub. Uses git on PATH, else the per-user Git install.
$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd\git.exe' }
if (-not (Test-Path $git)) {
    Write-Host 'Git not found. Installing Git for Windows...'
    winget install --id Git.Git -e --source winget --silent --accept-package-agreements
    $git = Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd\git.exe'
    if (-not (Test-Path $git)) { $git = 'C:\Program Files\Git\cmd\git.exe' }
}
Write-Host "Using $git"
# device flow: prints a short code to enter at https://github.com/login/device
& $git -c credential.gitHubAuthModes=device push -u origin main
