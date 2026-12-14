# Licences of everything EIE Minutes is built from (checked 2026-12-13; voice matching added 2026-12-14)

This is an engineering summary, not legal advice. **Have it checked before selling or giving the program to others.**

## PC program
| Part | Version | Licence | Shipped to users? |
|---|---|---|---|
| Python | 3.12.10 | PSF (includes OpenSSL, Apache-2.0; SQLite, public domain) | yes |
| Microsoft Visual C++ runtime DLLs | with Python and Qt | Microsoft redistributable terms | yes |
| PySide6, shiboken6 (Qt) | 6.12.1 | **LGPL-3.0** (or GPL, or paid Qt licence) | yes |
| FFmpeg (inside Qt Multimedia) | as built by Qt | LGPL-2.1 or later | yes |
| cryptography (includes OpenSSL) | 51.0.1 | Apache-2.0 or BSD-3-Clause | yes |
| cffi, pycparser | 2.1.1, 3.12 | MIT-0, BSD-3-Clause | yes |
| keyring, jaraco.*, more-itertools, pywin32-ctypes | 25.7.0 etc. | MIT / BSD-3-Clause | yes |
| python-docx, lxml, typing_extensions | 1.2.0, 6.2.1, 4.16.0 | MIT, BSD-3-Clause, PSF | yes |
| qrcode, colorama | 8.2, 0.4.6 | BSD | yes |
| sherpa-onnx, sherpa-onnx-core (voice matching) | 2.0.4 | Apache-2.0 | yes |
| ONNX Runtime (inside sherpa-onnx) | as shipped by sherpa-onnx | MIT | yes |
| NumPy | 2.5.5 | BSD-3-Clause (with parts under other permissive licences, listed in its files) | yes |
| Voice model: WeSpeaker ResNet34 trained on VoxCeleb (`wespeaker_en_voxceleb_resnet34_LM.onnx`) | sherpa-onnx packaging | **CC BY 4.0: the authors must be credited** | downloaded by the user |
| whisper.cpp (speech engine, with SDL2 and other DLLs) | b5907 | MIT (SDL2: zlib) | downloaded by the user |
| Whisper small.en model | ggml | MIT (OpenAI Whisper) | downloaded by the user |
| PyInstaller (build tool) | 6.22.3 | GPL-2.0 with an exception that allows distributing what it builds | its loader only |

## Phone app
| Part | Version | Licence |
|---|---|---|
| Flutter engine and framework, Dart packages | 3.50.1 | BSD-3-Clause |
| mobile_scanner | 7.5.0 | BSD-3-Clause |
| **Google ML Kit barcode scanning** (used by mobile_scanner) | 17.3.0 | **Google's ML Kit Terms, not open source** |
| sqflite | 2.4.6 | BSD-2-Clause |
| crypto | 3.0.8 | BSD-3-Clause |
| AndroidX libraries | with Flutter | Apache-2.0 |

The app lists these under Flutter's licence registry; no screen shows them yet.

## What you must do if you give the program to anyone outside your company

### Because of Qt / PySide6 (LGPL-3.0)
1. Say that the program uses Qt and PySide6 under the LGPL-3.0, and include the LGPL-3.0 **and** GPL-3.0 licence texts.
2. Offer the source code of the exact Qt and PySide6 versions shipped (for example a link to download.qt.io plus a written offer valid for three years).
3. Let users replace the Qt libraries with their own build. The installer is a folder of separate files for this reason: **do not** change it to a single-file program.
4. Do not forbid reverse engineering needed to debug such a replacement in your own licence terms.
5. Use only LGPL parts of Qt. The build ships Core, Gui, Widgets, Multimedia, Network, OpenGL and Svg. Some Qt parts are GPL only (Virtual Keyboard, Charts and others): the first test build picked up Virtual Keyboard automatically, so the build recipe now leaves it out and the build stops if it reappears. A paid Qt licence removes these duties.

**Still missing:** the LGPL-3.0 text. Save it from gnu.org/licenses/lgpl-3.0.txt as `installer/licences/lgpl-3.0.txt`, then build again. The build reminds you until you do.

### Because of ML Kit (phone app)
The camera picture and the QR contents stay on the phone, but Google says the library sends it usage and performance information (device and app details, an installation identifier, timings, error codes), and that you are responsible for telling users. No way to switch this off is documented. If that is not acceptable, the scanner can be replaced with an open-source one (ZXing). Sources: developers.google.com/ml-kit/terms and /ml-kit/android-data-disclosure.

### Because of the voice model (CC BY 4.0)
Credit it wherever the program's licences are shown: "Speaker recognition uses the WeSpeaker ResNet34 model (github.com/wenet-e2e/wespeaker), trained on VoxCeleb, licensed CC BY 4.0 (creativecommons.org/licenses/by/4.0), packaged by the sherpa-onnx project." The user guide carries this sentence.

The library was checked on 14 December 2026: version 2.0.4 contains no espeak-ng (GPL) code, which older versions did. Check again before updating it.

### Voices are personal information
Telling speakers apart compares people's voices. The announcement read at the start of a recording says so. The program keeps no voice print: only which stretch of time a person chose as each speaker, and the names put on lines, both encrypted. Whether more is needed (for example written consent) depends on where and how you use it: check before relying on it.

### Everything else
Keep the copyright notices: `tools/collect_licences.py` copies the licence files into the built program.

## Paid or restricted things to know about before adding
- **OpenAI API:** paid per use, on the customer's own account.
- **Inno Setup** (to make a one-file installer): free to use; its author *asks* businesses with revenue over US$5,000 to buy a commercial licence.
- **Code-signing certificate** (stops the "unknown publisher" warning): paid.
- **Google Play developer account** (only if you publish on the Play Store): a one-off fee.
