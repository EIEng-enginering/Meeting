# Security review (2026-12-13)

A review by the developer (Claude) of the code, not an independent audit. Have someone independent look before selling the program.

## The phone link
| Area | What is there |
|---|---|
| Where it listens | One private (home/office) IPv4 address, only while you have started it. |
| Encryption | TLS 1.2 or later, new certificate at every start. The phone accepts only the certificate whose fingerprint was in the QR. |
| Pairing | One-time 256-bit code in the QR, 10 minutes, 30 tries a minute, at most 8 phones. |
| After pairing | A random token per phone, held in memory only, gone when the link stops. |
| Audio | Off at every start until you tick the box. |
| Limits | 8 connections (4 per device), 8 seconds per request, 16 KB messages, 2 MB audio pieces, 100 sessions per meeting. |

## Data on the PC
- Audio, transcripts, typed notes, corrections, minutes, meeting list and settings: AES-256-GCM. The key is protected by Windows for your account (DPAPI). The recovery key is the only other way in.
- The OpenAI key is in Windows Credential Manager. It is never written to a file or shown in full. Error messages from OpenAI are not displayed.
- Meeting text is treated as data: it is shown as plain text, the AI is told never to follow instructions in it, its answer must match a fixed shape, and every decision, action and question is checked against what was actually said.

## Fixed during this review
- One stalled connection could block the link for everyone (the server handled one request at a time). Now bounded and concurrent.
- The link's private key stayed on disk after the link started. Now deleted once loaded.
- Names were written into the link's event journal. Removed.
- PDF export produced white text on white paper when Windows was in dark mode (a correctness fault found in testing).

## Known limits (accepted, or for you to decide)
1. Encryption does not protect against other software running as **your** Windows user, or someone using your unlocked PC.
2. Exported files are not encrypted.
3. A few names are not encrypted in the databases: who made a correction or deletion.
4. On the phone, the 30-second piece currently being recorded is sealed only when finished.
5. Anyone on the same network can see that the link is there, and could use up the pairing attempts for a minute (they cannot guess the code).
6. The program does not create Windows Firewall rules; Windows asks the first time. Allow **private networks only**.
7. The installer and program are not code-signed, so Windows will warn that the publisher is unknown. A code-signing certificate is a paid item.
8. The phone's local database uses a key in the Android Keystore; a rooted or unlocked phone weakens this.
9. No automatic updates: you must send users new versions, including security fixes of the libraries.

## Added 2026-12-14: naming speakers

- Runs on the PC; nothing new is sent or listened for on the network. The only new download is the voice model, checked by size and SHA-256 before use and again before loading.
- Speaker names and numbers are encrypted like the transcript and deleted with the recording. No voice print is written to disk; while the transcript window is in use they are held in memory so lines are not listened to twice. The times of chosen and named lines are not encrypted.
- A name is cleaned before it is stored, so it cannot forge a time stamp or a new line in a saved transcript or in what is sent to the AI.

