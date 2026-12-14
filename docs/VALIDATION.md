# What was checked, without a phone (14 December 2026)

All meetings, names and words used in the checks are invented. Nothing was sent to OpenAI: the AI step was tested with a stand-in.

## Results

| Check | Result |
|---|---|
| PC automated tests | 49 of 49 pass (17 of them for naming and numbering speakers) |
| Whole program, one run: stand-in phone over the secure link, real speech engine, real voice model, the program's own buttons, stand-in AI, Word and PDF | 51 of 51 pass |
| PC hard cases (long meetings, awkward input, export, data safety, attacks on the phone link) | 62 of 62 pass (first run: 49 pass, 13 fail) |
| Every PC window, light and dark | photographed: `docs\validation\before` and `after` |
| Built Windows program | passes its self test, starts and closes |
| Phone automated tests | 111 of 111 pass |
| Phone and PC together on an Android emulator (Android 16) | both tests pass: typed notes, lost connection, pairing again, recording, encrypted storage, delete only after the PC confirms |
| Phone app worked through like a person, 17 screens | passes: `docs\validation\phone` |
| Finished Android app (the file in `release`) | installs, starts and opens the camera on the emulator |

## Speed and accuracy of speech to text on this PC

Measured with 11 minutes of **computer-generated** speech. This is the easiest case: real voices, accents, noise and people talking over each other will give more mistakes.

| | |
|---|---|
| Words while the meeting runs | about 2 times faster than talking; the first words appear after about half a minute |
| Careful pass afterwards | 7 to 8 minutes for 11 minutes of sound |
| Words matched | 98 in 100 |
| Opening a 3 hour transcript | about 3 seconds (longer when the PC is busy) |

## Faults found and fixed

**Phone**
- After leaving the recording screen, the rest of the recording stayed on the phone until that screen was opened again. It now reaches the PC by itself.
- The recording clock only moved every 30 seconds. It now counts each second.
- A label was cut off when the phone uses large text.

**PC**
- Typing in the minutes review window scrambled the text or put it in the wrong box.
- The transcript window of a long meeting froze for more than 6 minutes when it refreshed.
- A meeting hidden by a search could still be deleted.
- Searching many meetings was slow.
- Your name was not remembered.
- Attendee names ran together in the exported file.
- The short time before you press Start was reported as missing sound.
- Buttons could be pressed when there was nothing for them to act on.

The windows were also tidied: meetings listed on the left, the chosen meeting on the right with three steps (Record, Transcript, Minutes) and the next step highlighted.

## Naming speakers (added later the same day)

Checked with invented meetings spoken by computer voices; figures are in `SPEAKER_TRIAL.md`. To try it for real:

1. Close EIE Minutes and open it again.
2. Make a new meeting and add the attendees' names. Start the phone link and **scan the QR code again**, so the phone gets the new recording notice (it mentions voices).
3. Record. Each person says "My name is ..." and another sentence, then talk normally for a few minutes.
4. Press **Open transcript** and wait for the words. Lines are labelled Speaker 1, Speaker 2 and so on by themselves: count whether the number of speakers is right.
5. Press **Who is speaking?**, press **Play** on each voice, type the names over the numbers, then **Name the speakers**.
6. Listen to a few named lines and count how many are wrong.

Not yet checked: real voices, a real room, a long meeting, and two people who sound alike.

## Not checked

These need a real phone, real people or your account:

1. **Scanning the QR code with the camera** from the PC screen.
2. Recording real voices, and how far from the phone people can sit.
3. Your Wi-Fi and the Windows firewall question.
4. A long meeting with the phone screen off and battery saving on.
5. A phone call arriving while recording.
6. The AI draft with your own OpenAI key.
7. How the exported Word file looks in Microsoft Word.

## Still to do before giving it to other people

- Add `lgpl-3.0.txt` (from gnu.org/licenses) to `installer\licences`.
- Make your signing key and build the signed Android app (see `README.md`).
- A one-file Windows installer needs Inno Setup; the zip works without it.

## First try with your phone (about 10 minutes)

The HAZOP worksheet app on your phone is separate and was not changed. Leave it as it is.

**Put the app on the phone**
1. Plug the phone into the PC and choose **File transfer** on the phone.
2. Copy `release\EIE-Minutes-TEST-ONLY.apk` to the phone's **Download** folder.
3. On the phone, open **Files**, tap the file, allow installing from that source, then press **Install**.

**Try it**

4. On the PC start EIE Minutes. Press **+ New meeting**, give it a name, press **Save**.
5. Press **Record with phone**, then **Start the phone link**. If Windows asks, allow private networks only. Tick **Allow audio from phones**.
6. On the phone (same Wi-Fi) open EIE Minutes, press **Scan PC pairing QR**, check the meeting name and confirm.
7. Press **Record audio**, type your name, tick the box, press **Start session**, then **Start recording**.
8. Talk for two minutes. After one minute, go back to the phone's first screen and keep talking.
9. Press **Stop** on the red bar. The phone should show every part on the PC and none waiting.
10. On the PC press **Open transcript** and read what it heard.

If a step does not do what it says here, note the step number and what you saw.
