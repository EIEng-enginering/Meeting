# Makes the signing key for the Android app. YOU run this, once. It asks you to choose a password.
# Keep the key file AND the password safe (two copies, not on this PC only). If either is lost you can never
# update the app on phones that already have it.
$ErrorActionPreference = 'Stop'
$folder = 'D:\EIE_Minutes\signing'
$key = Join-Path $folder 'eie-minutes-release.p12'
if (Test-Path $key) { Write-Host "A key already exists: $key`nIt was left alone."; exit 0 }
$keytool = Get-ChildItem 'C:\Program Files\Microsoft\jdk-*\bin\keytool.exe' -ErrorAction SilentlyContinue | Select-Object -Last 1
if (-not $keytool) { $keytool = Get-Command keytool -ErrorAction Stop }
New-Item -ItemType Directory -Force $folder | Out-Null
Write-Host "Choose a password of at least 6 characters. Nothing shows while you type. It is asked twice."
& "$($keytool.FullName ?? $keytool.Source)" -genkeypair -keystore $key -storetype PKCS12 -alias eie-minutes `
    -keyalg RSA -keysize 4096 -validity 10000 -dname "CN=EIE Minutes, O=Enhance Integration Engineering, C=AU"
if (Test-Path $key) { Write-Host "`nKey made: $key`nNow copy it, and write the password down somewhere safe." }
