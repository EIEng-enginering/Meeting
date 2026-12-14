"""Trial: can this PC tell who is speaking? Makes invented meetings with computer voices and scores two ways of naming them.

    D:\\EIE_Minutes\\trial\\speakers\\venv\\Scripts\\python.exe -I -B tools\\checks\\speaker_trial.py D:\\EIE_Minutes\\trial\\speakers D:\\EIE_Minutes\\data\\engine

Needs the trial folder (sherpa-onnx, the two voice models) and the speech engine. Not part of the program.
Computer voices in a simulated room are much easier and much more alike than real people: treat the figures as a first look only.
"""
import json
import random
import subprocess
import sys
import time
import wave
from collections import Counter
from pathlib import Path

import numpy as np
import sherpa_onnx

BASE, ENGINE = Path(sys.argv[1]), Path(sys.argv[2])
WORK = BASE / 'work'
RATE = 16000
THREADS = 4

# name: (Windows voice, pitch/size factor, speaking rate). A factor other than 1 makes the same voice sound like a bigger or smaller person.
PEOPLE = {'Sam': ('David', 1.00, 0), 'Priya': ('Zira', 1.00, 0), 'Tom': ('Mark', 1.00, 0),
          'Lee': ('David', 0.87, 2), 'Ana': ('Zira', 1.12, -1), 'Raj': ('Mark', 1.13, -1)}
INTRO = 'Hi, my name is {name}. I am here for the weekly project meeting, and I look after the {area} for this job.'
AREAS = ['site works', 'design office', 'budget', 'safety', 'purchasing', 'programme']
LONG = ['The concrete pour for the second footing is now booked for next Thursday, provided the weather holds.',
        'We are still waiting on the crane supplier to confirm the price, and I will chase them again this afternoon.',
        'The client asked whether we can bring the inspection forward, because their insurer needs the report early.',
        'I have checked the drawings against the site measurements and there is a difference of about forty millimetres.',
        'The steel delivery was short by two beams, so the fabricator is sending the rest on Monday morning.',
        'My concern is the access road, which floods after heavy rain and will not take the larger trucks.',
        'We have spent about sixty percent of the budget, which is roughly where we expected to be by this month.',
        'Can somebody confirm who is signing off the electrical isolation before the shutdown starts?']
MIDDLE = ['I can do that by Friday.', 'That is fine with me.', 'Let us put it on the list for next week.', 'I will send the figures tonight.',
          'Who is looking after the permit?', 'We need a decision on that today.']
SHORT = ['Yes, agreed.', 'No problem.', 'Okay.', 'I will.']


def say(jobs):
    """jobs: [(voice, rate, text, path)] spoken to 16 kHz mono WAV files by Windows."""
    listing = WORK / 'say.json'
    listing.write_text(json.dumps([{'voice': v, 'rate': r, 'text': t, 'path': str(p)} for v, r, t, p in jobs]), encoding='utf-8')
    script = WORK / 'say.ps1'
    script.write_text("""param($listing)
$ErrorActionPreference = 'Stop'
$voice = New-Object -ComObject SAPI.SpVoice
$category = New-Object -ComObject SAPI.SpObjectTokenCategory               # this list has all three voices; the usual one has no Mark
$category.SetId('HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech_OneCore\\Voices', $false)
$voices = @($category.EnumerateTokens())
foreach ($job in (Get-Content -Raw $listing | ConvertFrom-Json)) {
    $found = @($voices | Where-Object { $_.GetDescription() -like "*$($job.voice)*" })
    if (-not $found) { throw "Voice not installed: $($job.voice)" }
    $voice.Voice = $found[0]
    $voice.Rate = $job.rate
    $out = New-Object -ComObject SAPI.SpFileStream
    $out.Format.Type = 18
    $out.Open($job.path, 3)
    $voice.AudioOutputStream = $out
    $null = $voice.Speak($job.text, 0)
    $out.Close()
}
""", encoding='utf-8')
    subprocess.run(['pwsh', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script), str(listing)], check=True)


def read_wav(path):
    with wave.open(str(path), 'rb') as f:
        assert f.getframerate() == RATE and f.getnchannels() == 1 and f.getsampwidth() == 2
        return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def write_wav(path, samples):
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())


def resize_voice(samples, factor):
    """Play faster or slower: the voice sounds smaller (factor > 1) or bigger (factor < 1)."""
    if factor == 1.0:
        return samples
    where = np.arange(0, len(samples) - 1, factor)
    return np.interp(where, np.arange(len(samples)), samples).astype(np.float32)


def trim(samples):
    loud = np.flatnonzero(np.abs(samples) > 0.01)
    return samples[loud[0]:loud[-1] + 1] if len(loud) else samples


def build_meeting(label, names, room, turns, seed):
    """One phone in the room: introductions first, then talk. Returns the file and who spoke when."""
    rng = random.Random(seed)
    lines, previous = [(name, INTRO.format(name=name, area=AREAS[i])) for i, name in enumerate(names)], None
    for _ in range(turns):
        name = rng.choice([n for n in names if n != previous])
        kind = rng.random()
        lines.append((name, rng.choice(LONG if kind < 0.5 else MIDDLE if kind < 0.82 else SHORT)))
        previous = name
    jobs, files = [], {}
    for name, text in lines:
        if (name, text) not in files:
            voice, _, rate = PEOPLE[name]
            files[(name, text)] = WORK / f'{label}_{len(files):03d}.wav'
            jobs.append((voice, rate, text, files[(name, text)]))
    say(jobs)

    distance = {name: (10 ** (-db / 20) if room else 1.0) for name, db in zip(names, [0, 6, 3, 10, 8, 4])}
    pieces, truth, at = [], [], int(0.5 * RATE)
    for index, (name, text) in enumerate(lines):
        sound = resize_voice(trim(read_wav(files[(name, text)])), PEOPLE[name][1]) * distance[name]
        if room and index > len(names) and rng.random() < 0.10:
            start = max(0, at - int(0.9 * RATE))                                # starts before the last person has finished
        else:
            start = at + int(rng.uniform(0.3, 0.9) * RATE)
        pieces.append((start, sound)); truth.append((start / RATE, (start + len(sound)) / RATE, name, index < len(names)))
        at = max(at, start + len(sound))
    mix = np.zeros(at + RATE, dtype=np.float32)
    for start, sound in pieces:
        mix[start:start + len(sound)] += sound
    if room:
        noise = np.random.default_rng(seed)
        tail_length = int(0.5 * RATE)
        tail = noise.standard_normal(tail_length).astype(np.float32) * np.exp(-6.9 * np.arange(tail_length) / tail_length).astype(np.float32)
        tail *= 0.6 / np.sqrt(np.sum(tail ** 2))
        tail[:int(0.008 * RATE)] = 0
        tail[0] = 1.0
        size = 1 << int(np.ceil(np.log2(len(mix) + tail_length)))
        mix = np.fft.irfft(np.fft.rfft(mix, size) * np.fft.rfft(tail, size), size)[:len(mix)].astype(np.float32)
        level = np.sqrt(np.mean(mix[np.abs(mix) > 0.01] ** 2))
        mix += noise.standard_normal(len(mix)).astype(np.float32) * level * 10 ** (-20 / 20)
    mix *= 0.7 / np.max(np.abs(mix))
    path = WORK / f'{label}.wav'
    write_wav(path, mix)
    return path, mix, truth


def words_of(path):
    """Every word the speech engine heard, with its time, and the line it belongs to (same settings as the program)."""
    base = path.with_suffix('')
    subprocess.run([str(ENGINE / 'whisper' / 'whisper-cli.exe'), '-m', str(ENGINE / 'model' / 'ggml-small.en.bin'), '-f', str(path), '-t', str(THREADS),
                    '-l', 'en', '-dtw', 'small.en', '-nfa', '-ojf', '-of', str(base)], check=True, capture_output=True)
    data = json.loads(Path(f'{base}.json').read_bytes().decode('utf-8', 'replace'))
    lines, words = [], []
    for number, segment in enumerate(data['transcription']):
        start, end = segment['offsets']['from'] / 1000, segment['offsets']['to'] / 1000
        lines.append((start, end))
        for token in segment.get('tokens', []):
            text = token['text']
            if text.startswith('[_'):
                continue
            when = token.get('t_dtw', -1) / 100 if token.get('t_dtw', -1) >= 0 else token['offsets']['from'] / 1000
            if text.startswith(' ') or not words or words[-1][2] != number:
                words.append([when, text.strip(), number])
            else:
                words[-1][1] += text
    return lines, [w for w in words if any(c.isalnum() for c in w[1])]


def true_speaker(truth, when):
    best = min(truth, key=lambda t: 0 if t[0] <= when <= t[1] else min(abs(when - t[0]), abs(when - t[1])))
    return best[2], best[3], best[1] - best[0]


class Voices:
    def __init__(self):
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(BASE / 'models' / 'wespeaker_en_voxceleb_resnet34_LM.onnx'), num_threads=THREADS))

    def print_of(self, samples):
        stream = self.extractor.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        vector = np.array(self.extractor.compute(stream), dtype=np.float32)
        return vector / (np.linalg.norm(vector) or 1.0)


def clip(mix, start, end):
    return mix[max(0, int(start * RATE)):int(end * RATE)]


def name_for(vector, known, floor, margin):
    scores = sorted(((float(vector @ v), name) for name, v in known.items()), reverse=True)
    if scores[0][0] < floor or (len(scores) > 1 and scores[0][0] - scores[1][0] < margin):
        return None
    return scores[0][1]


def by_line(voices, mix, lines, words, known):
    """Way 1: compare the sound of each transcript line with each person's introduction."""
    names = [name_for(voices.print_of(clip(mix, s, e)), known, 0.30, 0.05) if e - s >= 1.0 else None for s, e in lines]
    return [names[w[2]] for w in words]


def by_turns(voices, mix, words, known, count):
    """Way 2: first cut the sound into turns and group the voices, then name each group from the introductions."""
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(BASE / 'models' / 'sherpa-onnx-pyannote-segmentation-3-0' / 'model.onnx')),
            num_threads=THREADS),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(BASE / 'models' / 'wespeaker_en_voxceleb_resnet34_LM.onnx'), num_threads=THREADS),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=count, threshold=0.6), min_duration_on=0.2, min_duration_off=0.3)
    turns = [(r.start, r.end, r.speaker) for r in sherpa_onnx.OfflineSpeakerDiarization(config).process(mix).sort_by_start_time()]
    groups = {}
    for start, end, group in turns:
        groups.setdefault(group, []).append((start, end))
    group_name = {}
    for group, spans in groups.items():
        longest = sorted(spans, key=lambda s: s[0] - s[1])[:8]
        vector = sum(voices.print_of(clip(mix, s, e)) * (e - s) for s, e in longest)
        group_name[group] = name_for(vector / (np.linalg.norm(vector) or 1.0), known, 0.30, 0.03)
    own = []
    for start, end, group in turns:                                   # a turn long enough to judge is named by its own sound first
        direct = name_for(voices.print_of(clip(mix, start, end)), known, 0.45, 0.12) if end - start >= 2.0 else None
        own.append((start, end, direct or group_name[group]))
    out = []
    for when, _, _ in words:
        covering = [t for t in own if t[0] - 0.2 <= when <= t[1] + 0.2]
        out.append(min(covering, key=lambda t: t[1] - t[0])[2] if covering else None)
    return out, len(groups)


def forced(voices, mix, lines, words, known):
    """How well the voices can be told apart at all: every line must get the closest name, however doubtful."""
    names = [name_for(voices.print_of(clip(mix, s, e)), known, -1.0, 0.0) if e - s >= 0.3 else None for s, e in lines]
    return [names[w[2]] for w in words]


def score(words, named, truth):
    total, short = Counter(), Counter()
    for (when, _, _), guess in zip(words, named):
        person, is_intro, spoke_for = true_speaker(truth, when)
        if is_intro:
            continue
        result = 'not sure' if guess is None else 'right' if guess == person else 'wrong'
        total[result] += 1
        if spoke_for < 2.0:
            short[result] += 1
    return total, short


def show(label, counts):
    total = sum(counts.values()) or 1
    return f'{label}: ' + ', '.join(f'{100 * counts[k] / total:.0f}% {k}' for k in ('right', 'wrong', 'not sure')) + f'  ({sum(counts.values())} words)'


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    voices = Voices()
    scenarios = [('three_quiet', ['Sam', 'Priya', 'Tom'], False, 45, 1),
                 ('three_room', ['Sam', 'Priya', 'Tom'], True, 45, 2),
                 ('six_room', list(PEOPLE), True, 60, 3)]
    for label, names, room, turns, seed in scenarios:
        path, mix, truth = build_meeting(label, names, room, turns, seed)
        minutes = len(mix) / RATE / 60
        print(f'\n== {len(names)} people, {"simulated room with noise and echo" if room else "quiet"}, {minutes:.1f} minutes', flush=True)
        started = time.perf_counter(); lines, words = words_of(path)
        print(f'   words to text: {time.perf_counter() - started:.0f} s for {len(words)} words', flush=True)
        known = {name: voices.print_of(clip(mix, s, e)) for s, e, name, is_intro in truth if is_intro}

        alike = max((float(known[a] @ known[b]), a, b) for a in known for b in known if a < b)
        print(f'   the two most alike voices: {alike[1]} and {alike[2]}, {alike[0]:.2f} (1.00 = identical)', flush=True)
        total, _ = score(words, forced(voices, mix, lines, words, known), truth)
        print('   ' + show('forced to name every line ', total), flush=True)

        started = time.perf_counter(); named = by_line(voices, mix, lines, words, known); spent = time.perf_counter() - started
        total, short = score(words, named, truth)
        print('   ' + show('way 1, line by line      ', total) + f'  [{spent:.0f} s]', flush=True)
        print('   ' + show('        short remarks only', short), flush=True)

        for count, note in ((len(names), 'told how many'), (-1, 'not told how many')):
            started = time.perf_counter(); named, found = by_turns(voices, mix, words, known, count); spent = time.perf_counter() - started
            total, short = score(words, named, truth)
            print('   ' + show(f'way 2, turns ({note}, found {found})', total) + f'  [{spent:.0f} s]', flush=True)
            print('   ' + show('        short remarks only', short), flush=True)


if __name__ == '__main__':
    main()
