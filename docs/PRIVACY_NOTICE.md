# EIE Minutes: privacy notice (draft)

**This is a draft for Enhance Integration Engineering to check, complete and, if needed, have reviewed by a lawyer before anyone outside the company uses the program.** Items in [brackets] are for you to fill in.

## What the program records
- Audio of a meeting, only while a person presses Start recording on the phone.
- Typed notes, the written transcript, corrections, the minutes, and meeting details such as names of people attending.
- The name of the person who announced the recording, and when.
- If the voice model has been downloaded: a speaker number or name on each transcript line. If you use **Who is speaking?**, also the names you give and the stretches of recording they were learnt from.

## Telling voices apart
Once the voice model has been downloaded, opening a transcript compares the voices in the recording, on the PC only, and labels them "Speaker 1", "Speaker 2" and so on, or with the names you gave. You do not have to press anything for this to happen. The numbers that describe a voice are worked out when needed and are not saved. A label or name matched by voice is a guess: it can be wrong and you can change it. Comparing voices may count as handling biometric information where you are: check before using it.

## Where it is kept
- On the phone: until the PC confirms it has an exact copy; then the phone deletes its audio.
- On the Windows PC: encrypted, in the program's data folder. It is not sent to Enhance Integration Engineering.
- Exported Word, PDF and transcript files are ordinary, unencrypted files wherever you save them.

## What leaves the PC
- **Audio: never.**
- **Text: only when you press Generate and agree.** The meeting details, transcript (with any speaker names) and typed notes shown on screen are sent to OpenAI, using your own OpenAI account, to draft the minutes. The program asks OpenAI not to store the request (`store: false`). OpenAI's own terms and privacy policy apply, including how long it may keep data for abuse monitoring and in which country it processes it.
- The first-run downloads of the speech engine and the voice model contact github.com and huggingface.co. No meeting data is sent.
- **The phone app reads the QR code with Google's ML Kit.** The camera picture and the QR contents are processed on the phone and not sent. Google states that ML Kit does send it usage and performance information (device and app details, an identifier for this installation, timings and error codes). Google's privacy policy applies to it.
- Enhance Integration Engineering has added no analytics, advertising or automatic update of its own.

## How long it is kept
Until you delete it. Nothing is removed automatically. **Delete meeting** removes the meeting's recordings, transcript and minutes from the PC. It does not remove files you exported, backups, or anything already sent to OpenAI.

## Your responsibilities when you record people
Laws about recording and about personal information differ between places. Tell everyone, get the agreement you need before recording, say what the recording is for, and answer requests to see or correct what you hold.

## Contact
[Company name, contact person, email] · Last updated [date]
