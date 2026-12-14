# Builds the Android app (APK) and puts it in the release folder of this project.
#   .\tools\build_android.ps1            signed with your key (asks for its password)
#   .\tools\build_android.ps1 -Test      signed with the test key, for trying on your own phone only
# Needs the Flutter/Android tools on D: (D:\dev). The build happens in D:\EIE_Minutes\build, not in OneDrive.
param([switch]$Test)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$work = 'D:\EIE_Minutes\build\android\phone_app'
$out = Join-Path $project 'release'
$key = 'D:\EIE_Minutes\signing\eie-minutes-release.p12'
if (-not (Test-Path 'D:\dev\env.ps1')) { throw 'D:\dev\env.ps1 (the Flutter and Android tools) was not found.' }
if (-not $Test -and -not (Test-Path $key)) { throw "No signing key yet. Run .\tools\make_android_key.ps1 first, or use -Test." }

robocopy "$project\phone_app" $work /MIR /XD .dart_tool build .gradle /XF local.properties /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw 'Could not copy the phone app to D:.' }
. D:\dev\env.ps1
$env:PYTHONPATH = $null
$env:QT_QPA_PLATFORM = $null
try {
    if (-not $Test) {
        $secret = Read-Host 'Password of the signing key' -AsSecureString
        $env:EIE_KEYSTORE = $key
        $env:EIE_KEYSTORE_PASSWORD = [System.Net.NetworkCredential]::new('', $secret).Password
    }
    Push-Location $work
    flutter pub get
    if ($LASTEXITCODE) { throw 'flutter pub get failed.' }
    flutter build apk --release
    if ($LASTEXITCODE) { throw 'The build failed (a wrong password is the usual reason).' }
    New-Item -ItemType Directory -Force $out | Out-Null
    $name = if ($Test) { 'EIE-Minutes-TEST-ONLY.apk' } else { 'EIE-Minutes.apk' }
    Copy-Item 'build\app\outputs\flutter-apk\app-release.apk' (Join-Path $out $name) -Force
    Write-Host "`nReady: $out\$name"
} finally {
    $env:EIE_KEYSTORE_PASSWORD = $null
    Pop-Location -ErrorAction SilentlyContinue
}
