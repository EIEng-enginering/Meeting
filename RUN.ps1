# Starts EIE Minutes from this folder. The first run makes a private Python environment and downloads the packages in requirements.txt.
# Needs Python 3.12 or newer from python.org.
# If this PC has a D: drive, the Python environment and your meeting data are kept in D:\EIE_Minutes (not in OneDrive).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path 'D:\') {
    $venv = 'D:\EIE_Minutes\venv'
    if (-not $env:EIE_MINUTES_DATA) { $env:EIE_MINUTES_DATA = 'D:\EIE_Minutes\data' }
} else {
    $venv = Join-Path $PSScriptRoot '.venv'
}
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $python)) {
    py -3 -m venv $venv
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE) { throw 'Could not install the packages. Check the internet connection and run this again.' }
}
$env:PYTHONDONTWRITEBYTECODE = '1'
& $python -m minutes
