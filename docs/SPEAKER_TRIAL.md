# Telling speakers apart: first trial (14 December 2026)

**Question:** can this PC name who is speaking, from a short introduction by each person, without sending sound anywhere?

**Answer so far:** yes, well enough to build. It still has to be tried with real people.

## How it was tried

Invented meetings, spoken by computer voices. Each "person" introduced themselves first, then they talked in turns. Two of the harder tests added noise, echo, people at different distances and some talking over each other. Only three voices are installed on this PC, so for the six-person test the other three were made by deepening or raising them.

Run again with `tools\checks\speaker_trial.py` (its first lines say how).

## Words given the right name

| Method | 3 people, quiet | 3 people, noisy room | 6 people, noisy room |
|---|---|---|---|
| **Compare each transcript line with the introductions** | **99%** (0% wrong) | **94%** (4% wrong) | **93%** (6% wrong) |
| Cut into turns, group the voices, then name the groups | 92% (8% wrong) | 92-93% (7-8% wrong) | 82-84% (16-18% wrong) |

The rest were marked "not sure".

Short remarks ("Yes, agreed.") with the first method: 95%, 82% and 80% right.

The first method was better and about ten times quicker: **6 to 8 seconds** for a 3 to 4 minute meeting.

## What this means for building it

- Use the first method. It needs only one of the two downloaded voice models (`wespeaker_en_voxceleb_resnet34_LM.onnx`, licence CC BY 4.0, which asks for the authors to be credited) and the `sherpa-onnx` library (Apache 2.0). The turn-finding model is not needed.
- A line that holds two people's words gets one name. Splitting such lines is a possible later step.
- Every name must be correctable by hand.

## What this does not show

- **Real voices.** Real people change how they sound, mumble, laugh and interrupt. Two relatives or two similar voices may be hard to separate. Expect worse figures.
- A real room and one phone's microphone.
- Meetings longer than 4 minutes.
- People who speak without having introduced themselves.

## After building it (14 December 2026)

The three invented meetings were put through the program itself: its own speech engine, storage and speaker code, names suggested from the introductions. Figures are per transcript **line**.

A first full run showed that the speech engine gives a line's start well but often cuts its end down to the whole second, which starved the voice matching. It now uses the word-by-word times to find where each line's sound ends.

A voice must score 0.40 (not the 0.30 of the trial) and a line needs at least 1 second of sound, because a wrong name in minutes is worse than no name.

| | 3 people, quiet | 3 people, noisy room | 6 people, noisy room |
|---|---|---|---|
| Lines given the right name | 93% | 93% | 78% |
| Lines given a wrong name | 0% | 0% | 4% |
| Left without a name | 7% | 7% | 18% |

**Somebody who never introduced themselves** is the weak point. With one person left off the list, their lines were given another person's name 8%, 2% and 64% of the time in the three meetings. Hence the instruction to add everyone. In the six-person test three of the voices are the other three re-pitched, so they are unusually alike; real people should do better, but this has not been measured.

## Numbering voices by themselves (14 December 2026)

The program now groups lines that sound alike and labels them Speaker 1, Speaker 2 and so on, with nobody named. Lines of 1.5 seconds or more are grouped (two groups join while their lines average 0.45 alike); a voice needs 4 seconds of speech to get a number; shorter lines join the nearest voice by the same rule as for names.

Measured on the same three meetings, using the program's own transcript lines:

| | 3 people, quiet | 3 people, noisy room | 6 people, noisy room |
|---|---|---|---|
| Voices found | 3 | 3 | 6 |
| Lines under the right number | 94% | 93% | 80% |
| Lines under a wrong number | 0% | 0% | 3% |
| Left as "Speech" | 6% | 7% | 17% |

At 0.40 alike or lower the six voices collapsed into three, so the figure matters and may need changing once real voices have been tried. These are computer voices: expect real meetings to do worse, mainly by splitting one person into two or merging two similar voices.
