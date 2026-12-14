"""Works the phone app on an emulator like a person would, against the real PC link, and photographs every screen. All data is invented.

Usage (after `. D:\\dev\\env.ps1`, with the emulator running and a DEBUG build made):
    python tools/checks/phone_screens.py OUTPUT_FOLDER [APK]
The debug build is needed only for the "Enter code (debug)" button, which stands in for scanning the QR code with a camera."""
import json
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PKG = 'au.com.eieng.minutes'
ADB = ['adb', '-s', 'emulator-5580']
OUT = Path(sys.argv[1])
APK = sys.argv[2] if len(sys.argv) > 2 else r'D:\EIE_Minutes\build\src\phone_app\build\app\outputs\flutter-apk\app-debug.apk'
PORT = 8791
problems = []


def adb(*args, check=True):
    done = subprocess.run(ADB + list(args), capture_output=True, timeout=180)
    if check and done.returncode:
        raise RuntimeError(f'adb {args[:3]}: {done.stderr.decode(errors="replace")[:300]}')
    return done.stdout


def nodes():
    """Everything on screen: (words, class, (left, top, right, bottom), node)."""
    for _ in range(5):
        adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml', check=False)
        raw = adb('exec-out', 'cat', '/sdcard/ui.xml', check=False)
        try:
            tree = ET.fromstring(raw.decode('utf-8'))
            break
        except ET.ParseError:
            time.sleep(1)
    else:
        raise RuntimeError('the screen could not be read')
    out = []
    for node in tree.iter('node'):
        words = ' '.join(filter(None, (node.get('content-desc'), node.get('text'), node.get('hint')))).strip()
        box = tuple(map(int, re.findall(r'\d+', node.get('bounds'))))
        out.append((words, node.get('class'), box, node))
    if any("isn't responding" in w and 'EIE Minutes' not in w for w, *_ in out):
        # the emulator's own parts can stall on a slow PC: choose Wait and look again (a stall of this app would still be reported)
        wait = [n for n in out if n[0] == 'Wait']
        if wait:
            print('note: dismissed an emulator "not responding" box:', next(w for w, *_ in out if "isn't responding" in w), flush=True)
            tap_box(wait[0][2])
            time.sleep(4)
            return nodes()
    return out


def find(text, seconds=40, exact=False):
    end = time.monotonic() + seconds
    while True:
        hits = [n for n in nodes() if (text.lower() == n[0].lower() if exact else text.lower() in n[0].lower())]
        if hits:
            return min(hits, key=lambda n: len(n[0]))
        if time.monotonic() > end:
            raise RuntimeError(f'"{text}" is not on the screen; it shows: ' + ' | '.join(w for w, *_ in nodes() if w)[:400])
        time.sleep(0.7)


def tap_box(box):
    adb('shell', 'input', 'tap', str((box[0] + box[2]) // 2), str((box[1] + box[3]) // 2))
    time.sleep(1.2)


def tap(text, exact=False):
    tap_box(find(text, exact=exact)[2])


def tick(text):
    """Ticks a box and makes sure it is ticked: a tap made while the screen is still moving is lost on a slow emulator."""
    for _ in range(4):
        time.sleep(2)
        tap(text)
        time.sleep(1)
        if find(text)[3].get('checked') == 'true':
            return
    raise RuntimeError(f'the box "{text}" would not tick')


def fields():
    return [n for n in nodes() if n[1] == 'android.widget.EditText']


def type_in(box, text):
    tap_box(box)
    for start in range(0, len(text), 16):                 # a long line sent in one go loses its end on a slow emulator
        piece = text[start:start + 16].replace(' ', '%s')
        adb('shell', "input text '" + piece + "'")
        time.sleep(0.4)
    time.sleep(1)
    got = next((n[3].get('text') for n in fields() if n[2][1] == box[1]), None)
    if got is not None and got != text:
        print(f'note: the field holds {len(got)} of {len(text)} characters', flush=True)


def keyboard_away():
    if b'mInputShown=true' in adb('shell', 'dumpsys', 'input_method', check=False):
        adb('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        time.sleep(1)


def back():
    adb('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    time.sleep(1.5)


def scroll_down():
    adb('shell', 'input', 'swipe', '540', '1800', '540', '600', '300')
    time.sleep(1.2)


def shot(name):
    """Through the emulator itself: Android's screencap gives a black picture of this app on an emulator with no window."""
    time.sleep(0.8)
    with tempfile.TemporaryDirectory() as folder:
        adb('emu', 'screenrecord', 'screenshot', folder)
        time.sleep(1.5)
        made = list(Path(folder).glob('*.png'))
        if not made:
            raise RuntimeError('the emulator made no picture for ' + name)
        (OUT / f'{name}.png').write_bytes(made[0].read_bytes())
    print('photographed', name, flush=True)


def check(what, passed, detail=''):
    print(('PASS ' if passed else 'FAIL ') + what + (f'  [{detail}]' if detail else ''), flush=True)
    if not passed:
        problems.append(what)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='eie-phone-screens-'))
    server = subprocess.Popen([sys.executable, str(PROJECT / 'tools' / 'wlink_dev_server.py'), '--port', str(PORT), '--dir', str(work / 'pc'),
                               '--title', 'Weekly project meeting'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def command(text):
        server.stdin.write(text + '\n')
        server.stdin.flush()
        return json.loads(server.stdout.readline())

    try:
        server.stdout.readline()
        adb('uninstall', PKG, check=False)
        adb('install', '-r', APK)
        for permission in ('RECORD_AUDIO', 'CAMERA', 'POST_NOTIFICATIONS'):
            adb('shell', 'pm', 'grant', PKG, f'android.permission.{permission}')
        adb('reverse', f'tcp:{PORT}', f'tcp:{PORT}')
        adb('shell', 'cmd', 'uimode', 'night', 'no')
        adb('shell', 'settings', 'put', 'system', 'font_scale', '1.0')
        adb('shell', 'am', 'start', '-n', f'{PKG}/.MainActivity')
        find('Not paired', 90)
        shot('01-home-first-time')

        tap('Scan PC pairing QR')
        find('single-use', 60)                          # make sure the camera screen is there before going back from it
        time.sleep(3)
        shot('02-scan')
        back()

        tap('Enter code (debug)')
        command('audio_on')
        type_in(fields()[0][2], json.dumps(command('qr')['qr'], separators=(',', ':')))
        keyboard_away()
        tap('Continue')
        find('Confirm the meeting')
        shot('03-confirm-meeting')
        tap('This is the right meeting')
        find('Record audio', 40)
        shot('04-home-connected')

        tap('Record audio')
        find('New audio session')
        shot('05-new-audio-session')
        type_in(fields()[0][2], 'Alex Example')
        keyboard_away()
        scroll_down()
        tick('has been told')
        shot('06-consent-ticked')
        tap('Start session', exact=True)
        find('Start recording', exact=True)
        shot('07-ready-to-record')
        tap('Start recording', exact=True)
        find('Stop recording', exact=True)
        time.sleep(8)
        check('the recording clock runs from the start', '00:00:00' not in find('RECORDING  ')[0], find('RECORDING  ')[0])
        shot('08-recording')
        print('recording for 40 seconds', flush=True)
        time.sleep(40)
        shot('09-recording-first-part-sent')
        sessions = command('sessions')['sessions']
        sid = sessions[-1]['session_id']
        check('a 30 second part reaches the PC while still recording', command(f'audio_status {sid}')['status']['chunk_count'] >= 1)

        back()
        find('the microphone is on')
        shot('10-home-while-recording')
        adb('shell', 'input', 'keyevent', 'KEYCODE_HOME')
        time.sleep(3)
        adb('shell', 'cmd', 'statusbar', 'expand-notifications')
        time.sleep(2)
        shot('11-notification-while-app-is-closed')
        adb('shell', 'cmd', 'statusbar', 'collapse')
        adb('shell', 'am', 'start', '-n', f'{PKG}/.MainActivity')
        find('the microphone is on')
        stop = [n for n in nodes() if n[0] == 'Stop']
        check('the red bar offers Stop after returning to the app', bool(stop))
        tap_box(stop[0][2])
        time.sleep(5)
        shot('12-home-after-stop')
        status = command(f'audio_status {sid}')['status']
        check('all the sound reaches the PC after Stop', status['chunk_count'] >= 2 and not status['missing_seq_count'],
              f"{status['chunk_count']} parts, {status['total_ms'] / 1000:.0f} s")
        check('the PC finds every stored part undamaged', command(f'audio_verify {sid}')['verify']['ok'])

        tap('Typed notes')
        find('New typed-note session')
        type_in(fields()[0][2], 'Alex Example')
        keyboard_away()
        scroll_down()
        tick('Those present know')
        tap('Start session', exact=True)
        find('Save note')
        type_in(fields()[0][2], 'Crane quote still to come.')
        keyboard_away()
        tap('Parking lot')
        tap('Save note')
        find('On PC', 30)
        shot('13-typed-notes')
        back()
        find('Record audio')
        shot('14-home-with-sessions')

        command('stop')                                          # the PC link is closed: the phone must say so and keep everything
        adb('shell', 'cmd', 'uimode', 'night', 'yes')
        adb('shell', 'am', 'force-stop', PKG)
        adb('shell', 'am', 'start', '-n', f'{PKG}/.MainActivity')
        find('Record audio', 60)
        time.sleep(10)                                 # let the start-up picture go
        shot('15-home-dark-after-restart')
        adb('shell', 'cmd', 'uimode', 'night', 'no')
        adb('shell', 'settings', 'put', 'system', 'font_scale', '1.5')
        adb('shell', 'am', 'force-stop', PKG)
        adb('shell', 'am', 'start', '-n', f'{PKG}/.MainActivity')
        find('Record audio', 60)
        time.sleep(10)
        shot('16-home-large-text')
        for attempt in range(3):                       # the first tap after a restart can be lost while the emulator is still busy
            time.sleep(4)
            tap('Record audio')
            if any('New audio session' in n[0] for n in nodes()):
                break
        find('New audio session')
        shot('17-new-session-large-text')
        errors = adb('logcat', '-d', '-s', 'flutter:E', 'AndroidRuntime:E', check=False).decode(errors='replace')
        check('no crash or layout error was logged', not re.search(r'FATAL|EXCEPTION CAUGHT|overflowed|Unhandled', errors),
              ' '.join(errors.split())[:300] if re.search(r'FATAL|EXCEPTION CAUGHT|overflowed|Unhandled', errors) else '')
    finally:
        adb('shell', 'settings', 'put', 'system', 'font_scale', '1.0', check=False)
        adb('shell', 'cmd', 'uimode', 'night', 'no', check=False)
        try:
            command('quit')
        except Exception:
            pass
        server.wait(timeout=20)
    print(f'{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
