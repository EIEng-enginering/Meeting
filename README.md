# EIE Minutes

Records a meeting on an Android phone, turns it into a transcript on your Windows PC that can name who is speaking, drafts minutes with your own OpenAI account, lets you check them, and exports Word or PDF.

The guide for people using it: [minutes/resources/USER_GUIDE.html](minutes/resources/USER_GUIDE.html) (also the **Help** button).

## Run it on this PC

In PowerShell, in this folder:

```powershell
.\RUN.ps1
```

Meeting data goes to `D:\EIE_Minutes\data`, the Python environment to `D:\EIE_Minutes\venv`.

## Build what you give to others

| What | Command | Result |
|---|---|---|
| Windows program, no Python needed | `.\tools\build_windows.ps1` | `release\EIE-Minutes-windows.zip`, and a setup `.exe` if Inno Setup is installed |
| Android app for trying yourself | `.\tools\build_android.ps1 -Test` | `release\EIE-Minutes-TEST-ONLY.apk` |
| Android signing key (once, you run it) | `.\tools\make_android_key.ps1` | `D:\EIE_Minutes\signing\eie-minutes-release.p12` |
| Android app to give to others | `.\tools\build_android.ps1` | `release\EIE-Minutes.apk` |

If Windows refuses to run a script, type this first (it applies to that window only):

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

### Putting the app on a phone
Copy the `.apk` to the phone, open it, and allow installing from that source. Android 12 or newer.

### A signed file, or the Play Store?
- **Signed file** (`EIE-Minutes.apk`): you send it to people yourself. Free. Each person must allow installing it, and you send updates yourself.
- **Play Store**: needs a Google Play developer account (one-off fee), an app bundle instead of an APK (`flutter build appbundle`), a privacy policy on a web page, a data safety form (see the ML Kit note in the licences file) and Google's review. New personal accounts must also run a test with a number of people first. Updates then install themselves.

For a few people, start with the signed file.

## Where the files are
Everything that makes up the program is in this folder, including the finished apps (`release\`), the zip you started from (`original\`)
and the extra checks (`tools\checks\`). `D:\EIE_Minutes` holds only what has to be on a local drive: the Python environment, build
working files, the test emulator, the speech engine and your meeting data. Keep the signing key there too, never in OneDrive or GitHub.

## Check the code

```powershell
D:\EIE_Minutes\venv\Scripts\python.exe -m unittest discover -s tests
```

The phone tests need Flutter and are run on a copy outside OneDrive; `tools/run_android_e2e.py` runs the on-device tests on an emulator.

## What is where
| Folder | Contents |
|---|---|
| `minutes/` | PC program (`ai/` the AI draft, `link/` phone link and transcripts, `ui/` windows) |
| `phone_app/` | Android app |
| `contracts/` | the messages phone and PC exchange. Change both sides together. |
| `tests/`, `tools/`, `installer/` | tests, build scripts, Windows installer |
| `release/`, `original/` | finished apps; the zip you started from |
| `docs/` | [the plan](docs/SPEC.md), [what was checked](docs/VALIDATION.md), [privacy notice draft](docs/PRIVACY_NOTICE.md), [security review](docs/SECURITY_REVIEW.md), [licences](docs/THIRD_PARTY_LICENCES.md) |
