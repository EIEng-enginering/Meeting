"""How fast, and how accurately, the real speech engine turns a long meeting into words. All words are invented.

Usage:  python tools/checks/speech_timing.py [MINUTES]       (needs the engine set up; works in D:\\EIE_Minutes\\e2e\\long)
The speech is made by the Windows voice, so it is far clearer than a real room: the accuracy figure is a best case."""
import difflib
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT), str(PROJECT / 'tests')]
WORK = Path(r'D:\EIE_Minutes\e2e\long')
MINUTES = float(sys.argv[1]) if len(sys.argv) > 1 else 10

WHO = ['Alex', 'Sam', 'Jordan', 'Robin', 'Priya', 'Chris']
DO = ['send the revised drawings', 'order the steel brackets', 'book the mobile crane', 'update the risk register', 'call the concrete supplier',
      'check the fire doors', 'price the new pump', 'write to the council', 'inspect the scaffold', 'test the alarm system']
WHEN = ['by Friday', 'before Tuesday', 'next week', 'this afternoon', 'by the end of the month', 'on Thursday morning']
OPEN = ['The budget for the roof is still not agreed.', 'We are waiting on the soil report from the laboratory.',
        'The client has asked about the delivery date again.', 'There were no injuries on site during the last fortnight.',
        'The meeting room booking has to change.', 'Two new starters join the electrical team in March.']


def sentences():
    rows = itertools.cycle(itertools.product(range(len(WHO)), range(len(DO)), range(len(WHEN))))
    for number, (w, d, t) in enumerate(rows):
        yield f'{WHO[(w + number) % len(WHO)]} will {DO[(d + number) % len(DO)]} {WHEN[(t + number * 5) % len(WHEN)]}.'
        if number % 3 == 2:
            yield OPEN[number // 3 % len(OPEN)]


def words(text):
    return re.findall(r"[a-z0-9']+", text.lower())


def speak(wav_path, target_words):
    said, count = [], 0
    for sentence in sentences():
        said.append(sentence)
        count += len(sentence.split())
        if count >= target_words:
            break
    (WORK / 'said.txt').write_text('\n'.join(said), encoding='utf-8')
    script = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile('{wav_path}', $f)
foreach ($line in Get-Content -Encoding utf8 '{WORK / 'said.txt'}') {{ $s.Speak($line) }}
$s.Dispose()
"""
    subprocess.run(['powershell.exe', '-NoProfile', '-Command', script], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return ' '.join(said)


def main():
    import helpers
    from minutes.link import audio_chunks as ac
    from minutes.link import transcript_store as ts
    from minutes.link.server import SessionStore
    from minutes.link.transcript_review import TranscriptReview
    from minutes.meetings import Meetings

    shutil.rmtree(WORK, ignore_errors=True)
    (WORK / 'data' / 'sessions').mkdir(parents=True)
    root = WORK / 'data'
    shutil.copy(r'D:\EIE_Minutes\data\engine.json', root / 'engine.json')
    said = speak(WORK / 'speech.wav', int(MINUTES * 165))
    raw = (WORK / 'speech.wav').read_bytes()
    data = raw[raw.index(b'data') + 8:]
    seconds = len(data) / 32000

    def meeting(name):
        """A meeting that has just received all the audio."""
        mid = Meetings(root).add(name, 'TEAM')['id']
        store = SessionStore(root / 'sessions', mid)
        sid = helpers.session(store)
        size = 32000 * 30                                         # the phone sends 30 second pieces or shorter
        for seq, start in enumerate(range(0, len(data), size)):
            piece = data[start:start + size]
            wav = ac.wav_header(len(piece)) + piece
            meta = {'schema': 'eie.wlink.audio/1', 'session_id': sid, 'seq': seq, 'start_offset_ms': seq * 30000, 'duration_ms': ac.duration_ms_of(len(piece)),
                    'codec': 'audio/wav', 'sha256': hashlib.sha256(wav).hexdigest(), 'bytes': len(wav)}
            ac.add_chunk(store, meta, wav, str(uuid.uuid4()))
        session = type('S', (), {'case_id': mid, 'case_title': name, 'actor': 'Tester'})()
        return store, sid, TranscriptReview(lambda: session, root / 'sessions', root / 'engine.json')

    # 1. what happens during a meeting: the quick words that appear on screen
    store, sid, review = meeting('Live words')
    live = review.live_transcriber()
    live.quiet_s = float('inf')                                   # time only the words that appear during the meeting, not the tidy-up afterwards
    started, first, pieces = time.monotonic(), None, []
    while True:
        before = time.monotonic()
        if not live.step():
            break
        pieces.append(round(time.monotonic() - before))           # seconds for each one-minute piece
        first = first or time.monotonic() - started
    live_took = time.monotonic() - started
    live_heard = ' '.join(i['text'] for i in ts.timeline(store, sid) if i['kind'] == 'SEGMENT')

    print('seconds for each piece:', pieces, flush=True)
    if 'live' in sys.argv[2:]:
        print('live only:', round(live_took, 1), 's,', round(seconds / live_took, 1), 'times faster than talking', flush=True)
        return

    # 2. the careful pass over everything (also what "Transcribe this session" does)
    store, sid, review = meeting('Careful words')
    started = time.monotonic()
    review.transcribe(sid)
    took = time.monotonic() - started

    items = ts.timeline(store, sid)
    heard = ' '.join(i['text'] for i in items if i['kind'] == 'SEGMENT')
    want, got = words(said), words(heard)

    def percent(found):
        return round(100 * sum(block.size for block in difflib.SequenceMatcher(None, want, found, autojunk=False).get_matching_blocks()) / len(want), 1)
    result = {'audio_minutes': round(seconds / 60, 1),
              'live_first_words_after_seconds': round(first or 0, 1), 'live_seconds': round(live_took, 1), 'live_times_faster_than_talking': round(seconds / live_took, 1),
              'live_words_matched_percent': percent(words(live_heard)),
              'careful_seconds': round(took, 1), 'careful_times_faster_than_talking': round(seconds / took, 1),
              'words_said': len(want), 'words_written': len(got), 'careful_words_matched_percent': percent(got),
              'lines': sum(i['kind'] == 'SEGMENT' for i in items), 'lines_flagged': sum(bool(i.get('flags')) for i in items),
              'untranscribed_stretches': sum(i['kind'] == 'UNTRANSCRIBED' for i in items), 'processors': os.cpu_count()}
    (WORK / 'heard.txt').write_text('\n'.join(i['text'] for i in items if i['kind'] == 'SEGMENT'), encoding='utf-8')
    (WORK / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
