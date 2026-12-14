# Builds the Windows program (no Python needed to run it) into D:\EIE_Minutes\dist\EIE Minutes,
# checks that it starts, and makes release\EIE-Minutes-windows.zip in this project folder.
# If Inno Setup (7 or 6) is installed it also makes the one-file installer release\EIE-Minutes-Setup.exe.
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$python = 'D:\EIE_Minutes\venv\Scripts\python.exe'
$build = 'D:\EIE_Minutes\build\windows'
$dist = 'D:\EIE_Minutes\dist'
$out = Join-Path $project 'release'
if (-not (Test-Path $python)) { throw 'Run .\RUN.ps1 once first: it makes the Python environment in D:\EIE_Minutes\venv.' }
$env:PYTHONDONTWRITEBYTECODE = '1'
& $python -c 'import PyInstaller' 2>$null
if ($LASTEXITCODE) { & $python -m pip install pyinstaller; if ($LASTEXITCODE) { throw 'Could not install PyInstaller.' } }

New-Item -ItemType Directory -Force $build, $dist, $out | Out-Null
& $python -m PyInstaller --noconfirm --clean --log-level WARN --workpath $build --distpath $dist "$project\installer\eie_minutes.spec"
if ($LASTEXITCODE) { throw 'The build failed.' }
$app = Join-Path $dist 'EIE Minutes'
& $python "$project\tools\collect_licences.py" $app

$gpl = Get-ChildItem $app -Recurse -File | Where-Object Name -match 'VirtualKeyboard|Qt6Charts|Qt6DataVisualization|Qt6Graphs'
if ($gpl) { throw "GPL-only Qt parts are in the build and must not be shipped: $($gpl.Name -join ', ')" }

$check = Join-Path $build 'selftest'
Remove-Item -Recurse -Force $check -ErrorAction SilentlyContinue
$run = Start-Process -FilePath (Join-Path $app 'EIE Minutes.exe') -ArgumentList '--self-test', $check -PassThru
if (-not $run.WaitForExit(120000)) { $run.Kill(); throw 'The built program did not finish its self test.' }
Get-Content (Join-Path $check 'self-test.txt')
if ($run.ExitCode -ne 0) { throw 'The built program failed its self test.' }

$zip = Join-Path $out 'EIE-Minutes-windows.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path $app -DestinationPath $zip
Write-Host "`nProgram folder: $app`nZip: $zip"

$iscc = foreach ($base in $env:ProgramFiles, ${env:ProgramFiles(x86)}, "$env:LOCALAPPDATA\Programs") { foreach ($v in 7, 6) { "$base\Inno Setup $v\ISCC.exe" } }
$iscc = $iscc | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc /Q "/DSource=$app" "/DOutput=$out" "$project\installer\EIE_Minutes.iss"
    if ($LASTEXITCODE) { throw 'Inno Setup could not make the installer.' }
    Write-Host "Installer: $out\EIE-Minutes-Setup.exe"
} else {
    Write-Host 'Inno Setup is not installed, so no one-file installer was made (the zip above works without it).'
}

# On this PC only (added after the zip and installer are made): the built copy keeps its data on D:, not on C:.
if (Test-Path 'D:\') { Set-Content -Path (Join-Path $app 'datadir.txt') -Value 'D:\EIE_Minutes\data' -Encoding utf8 }
