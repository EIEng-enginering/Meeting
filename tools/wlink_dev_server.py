"""TEST AND DEVELOPMENT ONLY. The real PC phone-link server with invented data, driven by one-line commands on stdin.

The phone app's tests use it, so the phone code is checked against the PC code itself and not a copy of it. It prints
one-time pairing codes to the screen, so never use it for a real meeting. It listens on private addresses only.

Commands: qr | qr_png PATH | expire_qr | revoke_all | stop | start | restart_new_cert | drop_next PATH | sessions |
          notes SESSION_ID | devices | audio_on | audio_off | audio_status SESSION_ID | audio_verify SESSION_ID | quit
"""
from pathlib import Path
import argparse
import json
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minutes.link import audio_chunks, certs, typed_notes
from minutes.link import server as S

DROP = set()
_reply = S.Handler.reply


def reply(self, status, data):
    path = self.path.split('?')[0]
    if path in DROP:
        DROP.discard(path)   # the request was carried out and saved, but the answer is "lost"
        self.close_connection = True
        return
    _reply(self, status, data)


S.Handler.reply = reply


def out(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--case-id', default=str(uuid.uuid4()))
    ap.add_argument('--title', default='Invented team meeting (test)')
    ap.add_argument('--dir', default=None)   # keep the test data here instead of in a temporary folder
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(a.dir or tmp)
        root.mkdir(parents=True, exist_ok=True)
        cert, key, pin = certs.generate(root / 'tls')
        link = S.WorkshopLink(a.case_id, root / 'sessions', a.title)
        host, port = link.start(a.host, a.port, cert, key, synthetic_only=True)
        out({'ready': True, 'host': host, 'port': port, 'pin': pin, 'case_id': link.case_id, 'synthetic_only': True})
        for line in sys.stdin:
            cmd, _, arg = line.strip().partition(' ')
            try:
                if cmd == 'qr':
                    out({'qr': link.pairing_payload()})
                elif cmd == 'qr_png':
                    from PySide6.QtGui import QColor, QImage   # no extra image library needed
                    from minutes.link.qr import pairing_qr_matrix
                    payload = link.pairing_payload()
                    matrix = pairing_qr_matrix(payload)
                    image = QImage(len(matrix), len(matrix), QImage.Format_RGB32)
                    for y, row in enumerate(matrix):
                        for x, dark in enumerate(row):
                            image.setPixelColor(x, y, QColor('black' if dark else 'white'))
                    if not image.scaled(len(matrix) * 8, len(matrix) * 8).save(arg, 'PNG'):
                        raise OSError('could not write the QR picture')
                    out({'qr_png': arg, 'case_id': payload['case_id']})
                elif cmd == 'expire_qr':
                    link.pending = (link.pending[0], time.monotonic() - 1) if link.pending else None
                    out({'ok': True})
                elif cmd == 'revoke_all':
                    for device in link.device_list():
                        link.revoke(device['device_id'])
                    out({'ok': True})
                elif cmd == 'stop':
                    link.stop()
                    out({'ok': True, 'active': link.active})
                elif cmd == 'start':
                    host, port = link.start(a.host, port, cert, key, synthetic_only=True)
                    out({'ok': True, 'host': host, 'port': port})
                elif cmd == 'restart_new_cert':   # the real program makes a new certificate every time the link starts
                    link.stop()
                    cert, key, pin = certs.generate(root / ('tls-' + uuid.uuid4().hex[:8]))
                    host, port = link.start(a.host, port, cert, key, synthetic_only=True)
                    out({'ok': True, 'host': host, 'port': port, 'pin': pin})
                elif cmd == 'drop_next':
                    DROP.add(arg)
                    out({'ok': True})
                elif cmd == 'sessions':
                    out({'sessions': typed_notes.list_sessions(link.store)})
                elif cmd == 'notes':
                    out({'notes': typed_notes.list_notes(link.store, arg)})
                elif cmd == 'devices':
                    out({'devices': link.device_list()})
                elif cmd in ('audio_on', 'audio_off'):
                    link.set_audio_enabled(cmd == 'audio_on')
                    out({'ok': True, 'audio': cmd == 'audio_on'})
                elif cmd == 'audio_status':
                    out({'status': audio_chunks.status(link.store, arg)})
                elif cmd == 'audio_verify':
                    out({'verify': audio_chunks.verify(link.store, arg)})
                elif cmd == 'quit':
                    break
                else:
                    out({'error': 'UNKNOWN_COMMAND'})
            except Exception as e:
                out({'error': type(e).__name__, 'detail': getattr(e, 'code', str(e))})
        link.stop()


if __name__ == '__main__':
    main()
