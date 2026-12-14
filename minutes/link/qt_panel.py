"""Stage 3 (Grok Rev A): PySide6 Workshop Link panel for the PC Worksheet owner/GUI thread.

Start/stop the synthetic local link for the ACTIVE case, show the one-time pairing QR with a
visible 10-minute countdown and certificate fingerprint, list/revoke paired devices, and view
typed notes received into the SEPARATE session store (never the .hzcase). Optionally hands a
frozen note snapshot to a host-supplied review callback (Stage 2 pipeline); the panel itself
never writes case data, never runs AI and never accepts proposals.

Nothing here logs note text, tokens or keys. The QR (which contains the one-time token) is
only held in memory and drawn on screen.
"""
from __future__ import annotations
import socket, tempfile
from datetime import datetime
from pathlib import Path
from .. import edition
from .server import LinkError, PRIVATE_NETS
from . import certs, transcript_store, typed_notes
import ipaddress

def private_ipv4_candidates():
    """Local private IPv4 addresses (no packets sent). The person still chooses explicitly."""
    found=set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
            found.add(info[4][0])
    except OSError: pass
    out=[]
    for a in sorted(found):
        try: ip=ipaddress.IPv4Address(a)
        except ValueError: continue
        if any(ip in n for n in PRIVATE_NETS) and not a.endswith('.255') and not ip.is_loopback: out.append(a)
    # D-16: list the address of the interface the PC really uses for the network first. Without this the first
    # entry was a virtual WSL/Hyper-V adapter (172.24.x.x) that no phone can reach. A UDP connect() sends no packet.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('10.255.255.255',1)); route=s.getsockname()[0]
        if route in out: out.remove(route); out.insert(0,route)
    except OSError: pass
    return out+['127.0.0.1']

def clock(utc):
    """A stored UTC time as this PC's local clock time."""
    try: return datetime.fromisoformat(str(utc).replace('Z','+00:00')).astimezone().strftime('%I:%M %p').lstrip('0')
    except ValueError: return str(utc)[:19]

def make_panel(controller, working_session_provider, store_root, *, cert_root=None, review_callback=None, parent=None):
    """Build the panel. working_session_provider() returns the host's active WorkingSession
    (with .case_id and optional .case_title) or None. review_callback(link, session_id) is optional."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QImage, QPixmap, QColor, QPainter
    from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel, QPushButton, QComboBox,
        QSpinBox, QCheckBox, QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QAbstractItemView, QScrollArea, QFrame)
    from .qr import pairing_qr_matrix

    from ..ui.common import apply_style, ask, primary, styled

    class WorkshopLinkPanel(QWidget):
        def __init__(self):
            super().__init__(parent)
            apply_style()
            self.controller=controller; self.qr_payload=None; self._tmp=None
            self.setWindowTitle('Record with your phone')
            # D-19: the content can be taller than the screen, so it scrolls instead of running off the bottom
            outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0); area=QScrollArea(); area.setObjectName('scroll'); area.setWidgetResizable(True); area.setFrameShape(QFrame.Shape.NoFrame)
            body=QWidget(); area.setWidget(body); outer.addWidget(area)
            root=QVBoxLayout(body); root.setContentsMargins(16,14,16,14); root.setSpacing(12)
            banner=styled(QLabel('Phone and PC must be on the same Wi-Fi. Tell everyone before you record. Recordings stay encrypted on this PC until you delete them.'), strip='info')
            banner.setWordWrap(True); root.addWidget(banner)
            columns=QHBoxLayout(); columns.setSpacing(12); root.addLayout(columns)
            left=QVBoxLayout(); left.setSpacing(12); columns.addLayout(left,1)
            def card(title, into):
                frame=styled(QFrame(), card=True); inner=QVBoxLayout(frame); inner.setContentsMargins(14,10,14,12); inner.setSpacing(8)
                inner.addWidget(styled(QLabel(title), heading='card')); into.addWidget(frame); return inner
            # --- 1: link ---
            l=card('1.  Start the phone link', left)
            row=QHBoxLayout(); self.start_btn=primary(QPushButton('Start the phone link')); self.stop_btn=QPushButton('Stop'); row.addWidget(self.start_btn); row.addWidget(self.stop_btn); row.addStretch(1); l.addLayout(row)
            self.status=QLabel(); self.status.setWordWrap(True); self.status.setObjectName('status'); l.addWidget(self.status)
            self.network_btn=QPushButton('Network settings ▸'); self.network_btn.setFlat(True); self.network_btn.setCheckable(True)
            row=QHBoxLayout(); row.addWidget(self.network_btn); row.addStretch(1); l.addLayout(row)
            self.network=QWidget(); row=QHBoxLayout(self.network); row.setContentsMargins(0,0,0,0)
            self.iface=QComboBox(); self.iface.setEditable(True); self.iface.addItems(private_ipv4_candidates()); self.iface.setObjectName('iface')
            self.iface.setToolTip('The address of this PC on your home or office network. The first one is normally right.')
            self.port=QSpinBox(); self.port.setRange(0,65535); self.port.setValue(8443); self.port.setObjectName('port')
            row.addWidget(QLabel("This PC's address")); row.addWidget(self.iface,1); row.addWidget(QLabel('Port')); row.addWidget(self.port); self.network.setVisible(False); l.addWidget(self.network)
            self.network_btn.toggled.connect(lambda on: (self.network.setVisible(on), self.network_btn.setText('Network settings ▾' if on else 'Network settings ▸')))
            # --- 2: audio ---
            l=card('2.  Allow sound', left)
            self.audio=QCheckBox('Allow audio from phones'); self.audio.setObjectName('audio'); self.audio.setToolTip('Off every time the link starts'); l.addWidget(self.audio)
            self.audio_info=QLabel(); self.audio_info.setWordWrap(True); self.audio_info.setObjectName('audio_info'); l.addWidget(self.audio_info)
            # --- phones ---
            l=card('Connected phones', left)
            self.devices=QListWidget(); self.devices.setMaximumHeight(84); l.addWidget(self.devices)
            self.revoke_btn=QPushButton('Disconnect the selected phone'); row=QHBoxLayout(); row.addWidget(self.revoke_btn); row.addStretch(1); l.addLayout(row)
            left.addStretch(1)
            # --- 3: pairing ---
            right=QVBoxLayout(); columns.addLayout(right,1)
            l=card('3.  Scan this with the phone app', right)
            self.qr_label=QLabel(); self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter); self.qr_label.setMinimumHeight(220); l.addWidget(self.qr_label)
            self.qr_info=QLabel(); self.qr_info.setWordWrap(True); self.qr_info.setObjectName('qr_info'); self.qr_info.setAlignment(Qt.AlignmentFlag.AlignCenter); l.addWidget(self.qr_info)
            row=QHBoxLayout(); self.qr_btn=QPushButton('New code'); self.qr_cancel=QPushButton('Hide code'); row.addStretch(1); row.addWidget(self.qr_btn); row.addWidget(self.qr_cancel); row.addStretch(1); l.addLayout(row)
            right.addStretch(1)
            # --- notes ---
            self.notes_box=styled(QFrame(), card=True); l=QVBoxLayout(self.notes_box); l.setContentsMargins(14,10,14,12); l.addWidget(styled(QLabel('Typed notes received'), heading='card'))
            self.sessions=QTableWidget(0,5); self.sessions.setHorizontalHeaderLabels(['Type','Announced by','Started','Notes','Recording']); self._table(self.sessions); [self.sessions.setColumnWidth(i,w) for i,w in enumerate((100,220,90,60))]; self.sessions.setColumnHidden(4,True); self.sessions.setMaximumHeight(110); l.addWidget(self.sessions)
            self.notes=QTableWidget(0,6); self.notes.setHorizontalHeaderLabels(['#','Received','Phone','Marked as','Into meeting','Note']); self._table(self.notes); [self.notes.setColumnWidth(i,w) for i,w in enumerate((40,90,90,140,100))]; self.notes.setColumnHidden(2,True); self.notes.setMinimumHeight(140); l.addWidget(self.notes,2)
            self.review_btn=QPushButton('Review notes of selected session…'); self.review_btn.setVisible(review_callback is not None); l.addWidget(self.review_btn)
            root.addWidget(self.notes_box,2); root.addStretch(1)
            self.start_btn.clicked.connect(self.start); self.stop_btn.clicked.connect(self.stop); self.qr_btn.clicked.connect(self.show_qr)
            self.qr_cancel.clicked.connect(self.cancel_qr); self.revoke_btn.clicked.connect(self.revoke); self.sessions.itemSelectionChanged.connect(self.refresh_notes)
            self.review_btn.clicked.connect(self.review); self.audio.clicked.connect(self.audio_clicked)
            self.timer=QTimer(self); self.timer.setInterval(1000); self.timer.timeout.connect(self.tick); self.timer.start()
            self.refresh()
        @staticmethod
        def _table(t):
            t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive); t.horizontalHeader().setStretchLastSection(True); t.verticalHeader().setVisible(False)
        @property
        def link(self): return self.controller.link
        def active(self): return self.link is not None and self.link.active and not edition.is_demo()
        def start(self):
            if edition.is_demo(): self.status.setText('The phone link is not available.'); return
            ws=working_session_provider()
            if ws is None: self.status.setText('Open a meeting first.'); return
            try:
                cdir=Path(cert_root) if cert_root else Path(self._tmpdir())
                cert,key,pin=certs.generate(cdir/'tls')   # fresh identity each start: old phones must re-pair
                self.controller.start_for_case(ws,store_root,self.iface.currentText().strip(),self.port.value(),cert,key)
                Path(key).unlink(missing_ok=True)   # the link holds it in memory now; do not leave it on disk
            except (LinkError,certs.CertError,OSError,ValueError,RuntimeError) as e:
                self.network_btn.setChecked(True)
                self.status.setText('Could not start ('+(getattr(e,'code',None) or type(e).__name__)+'). Check that this PC is on your network, choose another address, or change the port if another program is using it.'); self.refresh(); return
            self.refresh(); self.show_qr()
        def _tmpdir(self):
            if self._tmp is None: self._tmp=tempfile.TemporaryDirectory(prefix='wlink-')
            return self._tmp.name
        def stop(self):
            self.controller.stop(); self.qr_payload=None; self.refresh()
        def show_qr(self):
            if not self.active(): return
            try: self.qr_payload=self.link.pairing_payload(); m=pairing_qr_matrix(self.qr_payload)
            except Exception: self.qr_payload=None; self.qr_info.setText('The code could not be drawn.'); return
            # D-15: scale 6 made the image (~440 px) taller than the label, so the QR was cropped and could not be scanned
            # on a 1080p screen. Use 4 px modules and force the label to be at least as tall as the image.
            scale=max(4,min(6,320//len(m))); n=len(m); img=QImage(n*scale,n*scale,QImage.Format.Format_RGB32); img.fill(QColor('white')); p=QPainter(img)
            try:
                for y,row in enumerate(m):
                    for x,dark in enumerate(row):
                        if dark: p.fillRect(x*scale,y*scale,scale,scale,QColor('black'))
            finally: p.end()
            self.qr_label.setMinimumHeight(max(220,img.height()+8)); self.qr_label.setPixmap(QPixmap.fromImage(img)); self.tick()
        def cancel_qr(self):
            if self.link is not None and self.link.active: self.link.cancel_pairing()
            self.qr_payload=None; self.qr_label.clear(); self.tick()
        def tick(self):
            if self.qr_payload is not None and self.active():
                left=self.link.pairing_seconds_left()
                if left<=0: self.qr_payload=None; self.qr_label.clear(); self.qr_info.setText('That code has been used or has expired. Press New code to connect another phone.')
                else: self.qr_info.setText(f'Meeting: {self.link.case_title}\nWorks once; expires in {left//60}:{left%60:02d}. Do not photograph or share it.\nCheck code on the phone: {self.fingerprint()}')
            elif self.qr_payload is None and not self.qr_info.text().startswith('That code'): self.qr_info.setText('The code appears here when the link is running.')
            self.refresh()
        def fingerprint(self):
            pin=self.link.pin; return ' '.join(pin[i:i+4] for i in range(0,16,4))
        def refresh(self):
            on=self.active(); demo=edition.is_demo()
            self.start_btn.setEnabled(not on and not demo); self.stop_btn.setEnabled(on); self.qr_btn.setEnabled(on); self.qr_cancel.setEnabled(on); self.revoke_btn.setEnabled(on)
            self.review_btn.setEnabled(on and review_callback is not None)
            self._refresh_audio(on)
            if demo: self.status.setText('The phone link is not available.')
            elif on: self.status.setText(f'Running for “{self.link.case_title}” at {self.link.host}, port {self.link.port}. If Windows asks, allow private networks only.')
            elif not self.status.text().startswith(('Could not','Confirm','Open')): self.status.setText('Not running. A phone keeps anything not yet sent and sends it after scanning a new code.')
            if not on: self.qr_payload=None; self.qr_label.clear()
            self._refresh_devices(on); self._refresh_sessions(on)
        def _refresh_audio(self,on):
            allowed=bool(on and getattr(self.link,'audio_enabled',False))
            self.audio.setEnabled(on and not edition.is_demo()); self.audio.blockSignals(True); self.audio.setChecked(allowed); self.audio.blockSignals(False)
            if not on: self.audio_info.setText('Audio is off. Start the link first.'); return
            if not allowed: self.audio_info.setText('Audio is off: phones can send typed notes only.'); return
            try: last=transcript_store.audio_activity(self.link.store)
            except Exception: last=None
            if last is None or last['latest'] is None: self.audio_info.setText('Audio is ON. Nothing received yet.')
            else: self.audio_info.setText(f"Audio is ON. {last['chunks']} piece(s) received for this meeting; the newest at {clock(last['latest']['received_utc'])}.")
        def audio_clicked(self,checked):
            if not self.active(): self.refresh(); return
            if checked:
                from ..common import AUDIO_CONSENT_TEXT
                if QMessageBox.question(self,'Allow audio from phones',AUDIO_CONSENT_TEXT,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:
                    self.refresh(); return
            try: self.link.set_audio_enabled(bool(checked))
            except LinkError: pass
            self.refresh()
        def _refresh_devices(self,on):
            want=[] if not on else self.link.device_list()
            have=[self.devices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.devices.count())]
            if [(d['device_id'],d['last_seen_utc']) for d in want]==[(h['device_id'],h['last_seen_utc']) for h in have]: return
            self.devices.clear()
            for d in want:
                seen=clock(d['last_seen_utc']) if d['last_seen_utc'] else 'not yet'
                it=QListWidgetItem(f"{d['device_name']}  ·  last heard from {seen}"); it.setData(Qt.ItemDataRole.UserRole,d); self.devices.addItem(it)
        def _refresh_sessions(self,on):
            rows=[] if self.link is None or getattr(self.link,'store',None) is None else [s for s in typed_notes.list_sessions(self.link.store) if s['capture_source']=='TYPED_NOTE']
            self.notes_box.setVisible(bool(rows))
            sel=self.selected_session()
            if self.sessions.rowCount()==len(rows) and all(self.sessions.item(i,4).text()==rows[i]['session_id'] and self.sessions.item(i,3).text()==str(rows[i]['note_count']) for i in range(len(rows))): return
            self.sessions.setRowCount(len(rows))
            for i,s in enumerate(rows):
                for j,v in enumerate([s['workshop_type'].title(),s['announced_by'],clock(s['created_utc']),str(s['note_count']),s['session_id']]): self.sessions.setItem(i,j,QTableWidgetItem(v))
                if s['session_id']==sel: self.sessions.selectRow(i)
            if sel is None and rows: self.sessions.selectRow(len(rows)-1)
            self.refresh_notes()
        def selected_session(self):
            r=self.sessions.currentRow()
            return None if r<0 or self.sessions.item(r,4) is None else self.sessions.item(r,4).text()
        def refresh_notes(self):
            sid=self.selected_session()
            rows=[] if sid is None or self.link is None else typed_notes.list_notes(self.link.store,sid)
            self.notes.setRowCount(len(rows))
            for i,r in enumerate(rows):
                n,rc=r['note'],r['receipt']
                into=n['offset_ms']//1000
                vals=[str(rc['seq']),clock(rc['received_utc']),rc['received_by_device'][:8],', '.join(typed_notes.MARK_NAMES.get(m,m) for m in n['marks'] if m!='NONE'),f"{into//60}:{into%60:02d}",n['text']]
                for j,v in enumerate(vals): self.notes.setItem(i,j,QTableWidgetItem(v))
        def revoke(self):
            it=self.devices.currentItem()
            if it is None or not self.active(): return
            d=it.data(Qt.ItemDataRole.UserRole); self.link.revoke(d['device_id']); self.refresh()
        def review(self):
            sid=self.selected_session()
            if sid is None or review_callback is None or not self.active(): return
            review_callback(self.link,sid)
        def closeEvent(self,e):
            self.timer.stop(); super().closeEvent(e)
    return WorkshopLinkPanel()
