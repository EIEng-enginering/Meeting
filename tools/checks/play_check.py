"""Silent check that encrypted recorded pieces play on real Windows audio (volume 0)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication

app = QApplication([])
from minutes.link.server import SessionStore
from minutes.link.transcript_review import TranscriptReview
from minutes.meetings import Meetings
from minutes.ui.player import QtPlayer

root = Path('D:/EIE_Minutes/e2e/data')
m = Meetings(root).all()[0]
session = type('S', (), {'case_id': m['id'], 'case_title': m['title'], 'actor': 'test'})()
review = TranscriptReview(lambda: session, root / 'sessions', root / 'engine.json')
store = SessionStore(root / 'sessions', m['id'])
with store.connect() as db:
    sid = db.execute('SELECT id FROM capture_session').fetchone()[0]
found = review.locate(sid, 9000)
print('files', len(found['files']), 'position', found['position_ms'], 'first bytes on disk', Path(found['files'][0]).read_bytes()[:4])
player = QtPlayer()
player.output.setVolume(0.0)
player.read = found['read']
player.play(found['files'], found['position_ms'])
seen = []
end = time.monotonic() + 4
while time.monotonic() < end:
    app.processEvents()
    seen.append((player.index, player.player.position()))
    time.sleep(0.05)
print('state', player.player.playbackState().name, 'error', player.player.error().name, 'last', seen[-1], 'max position in first piece', max(p for i, p in seen if i == 0))
player.release()
