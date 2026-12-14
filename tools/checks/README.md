# Extra checks

These go further than the tests in `tests/`. All of them use invented data. Run them from the project folder.

| Script | What it does |
|---|---|
| `stress.py [OUT]` | 62 checks on the PC program: long meetings, awkward input, export, data safety, attacks on the phone link |
| `screens.py OUT [light\|dark]` | photographs every PC window |
| `speech_timing.py [MINUTES] [live]` | how fast and how accurately the real speech engine works on this PC |
| `full_check.py [light\|dark]` | 48 checks: the whole program in one run, from a stand-in phone to Word and PDF minutes |
| `phone_screens.py OUT` | works the phone app on an emulator like a person would and photographs every screen |
| `e2e_real.py PROJECT`, `play_check.py`, `make_speech.ps1` | the whole chain with the real speech engine and a stand-in AI |

Set `PYTHONDONTWRITEBYTECODE=1` first, so that no cache files are left in OneDrive.
