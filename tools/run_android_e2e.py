"""TEST ONLY. Runs the phone app's on-device tests on an Android emulator against the real PC link server (invented data).

    python tools/run_android_e2e.py --device emulator-5580 --app D:\\EIE_Minutes\\build\\src\\phone_app

`flutter` and `adb` must be on PATH (on this PC: dot-source D:\\dev\\env.ps1 first). --app should be a copy of phone_app outside
OneDrive that has tools/ and minutes/ beside it. The test tells this script what it needs next with E2E_PHASE: lines.
"""
from pathlib import Path
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time

FLUTTER = shutil.which('flutter') or 'flutter'
ADB = shutil.which('adb') or 'adb'
ROOT = Path(__file__).resolve().parents[1]
PKG = 'au.com.eieng.minutes'


def run(kind, args):
    port = args.port + (kind == 'audio')
    tmp = Path(tempfile.mkdtemp(prefix=f'eie-{kind}-'))
    errors = open(tmp / 'server_stderr.txt', 'w')
    server = subprocess.Popen([sys.executable, str(ROOT / 'tools/wlink_dev_server.py'), '--port', str(port), '--dir', str(tmp / 'pc')],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True, bufsize=1)

    def command(text):
        server.stdin.write(text + '\n')
        server.stdin.flush()
        line = server.stdout.readline()
        if not line:
            raise RuntimeError(f'the test server gave no reply to {text.split()[0]!r}')
        answer = json.loads(line)
        if 'error' in answer:
            raise RuntimeError(f'the test server refused {text.split()[0]!r}: {answer}')
        return answer

    server.stdout.readline()
    adb = [ADB, '-s', args.device]
    subprocess.run(adb + ['reverse', f'tcp:{port}', f'tcp:{port}'], check=True, capture_output=True)

    def push(name, data: bytes):
        local = tmp / ('push_' + name)
        local.write_bytes(data)
        remote = '/data/local/tmp/eie_e2e_' + name
        for _ in range(6):
            subprocess.run(adb + ['push', str(local), remote], check=True, capture_output=True)
            copied = subprocess.run(adb + ['shell', f'chmod 644 {remote} && run-as {PKG} sh -c "mkdir -p files && chmod 771 files && cp {remote} files/.{name}.part && mv files/.{name}.part files/{name}" && rm -f {remote}'], capture_output=True, text=True)
            if copied.returncode == 0:
                return
            time.sleep(1.5)
        raise RuntimeError('could not copy a file to the device: ' + name)

    test = 'audio_e2e_test.dart' if kind == 'audio' else 'app_e2e_test.dart'
    result = {'test': kind, 'phases': [], 'session': None, 'device_lines': []}
    flutter = subprocess.Popen([FLUTTER, 'test', f'integration_test/{test}', '-d', args.device, '--no-pub'], cwd=args.app,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', bufsize=1)
    with open(tmp / 'flutter.log', 'w', encoding='utf-8') as log:
        for line in flutter.stdout:
            log.write(line)
            log.flush()
            if 'E2E_SESSION:' in line:
                result['session'] = line.split('E2E_SESSION:')[1].strip()
            if any(k in line for k in ('E2E_STATUS', 'E2E_CHUNKS', 'E2E_COUNTS', 'E2E_PERMS', 'E2E_DIAG')):
                result['device_lines'].append(line.strip()[:300])
            if 'E2E_PHASE:' not in line:
                continue
            phase = line.split('E2E_PHASE:')[1].strip()
            result['phases'].append(phase)
            print(kind, 'phase', phase, flush=True)
            if phase == 'NEED_QR_PNG':
                png = tmp / 'pair1.png'
                command('qr_png ' + str(png))
                push('pair1.png', png.read_bytes())
            elif phase == 'STOP_SERVER':
                command('stop')
                push('server_stopped', b'1')
            elif phase == 'START_SERVER':
                command('start')
                push('server_started', b'1')
            elif phase == 'NEED_QR_TEXT':
                if kind == 'audio':      # the app is installed now, so the permissions can be granted
                    for permission in ('android.permission.RECORD_AUDIO', 'android.permission.POST_NOTIFICATIONS'):
                        subprocess.run(adb + ['shell', 'pm', 'grant', PKG, permission], capture_output=True)
                push('pair.json' if kind == 'audio' else 'pair2.json', json.dumps(command('qr')['qr'], separators=(',', ':')).encode())
            elif phase == 'NEED_AUDIO_ON':
                command('audio_on')
                push('audio_on', b'1')
            elif phase == 'NEED_NEW_CERT':
                command('restart_new_cert')
                push('new_cert', b'1')
    result['flutter_exit'] = flutter.wait()
    if server.poll() is None:
        if result['session'] and kind == 'audio':
            result['pc_status'] = command('audio_status ' + result['session'])['status']
            result['pc_verify'] = command('audio_verify ' + result['session'])['verify']
        elif result['session']:
            result['pc_notes'] = [{'seq': n['receipt']['seq'], 'marks': n['note']['marks']} for n in command('notes ' + result['session'])['notes']]
        server.stdin.write('quit\n')
        server.stdin.flush()
        server.wait(10)
    subprocess.run(adb + ['reverse', '--remove', f'tcp:{port}'], capture_output=True)
    result['log'] = str(tmp / 'flutter.log')
    print(json.dumps(result, indent=1, default=str), flush=True)
    return result['flutter_exit']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--device', required=True)
    ap.add_argument('--app', type=Path, default=ROOT / 'phone_app')
    ap.add_argument('--port', type=int, default=18443)
    ap.add_argument('--test', choices=('notes', 'audio', 'both'), default='both')
    args = ap.parse_args()
    kinds = ('notes', 'audio') if args.test == 'both' else (args.test,)
    codes = [run(kind, args) for kind in kinds]
    return 0 if not any(codes) else 1


if __name__ == '__main__':
    sys.exit(main())
