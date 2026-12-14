"""Stage 3: immutable typed capture, separate session store, synthetic only.
No phone endpoint reads or changes the case, runs AI or accepts proposals.
"""
from __future__ import annotations
import json, hashlib
from .server import LinkError, canonical, now, uid, require_stage1
MAX_NOTE_BYTES=8000
MAX_NOTE_CHARS=4000
MAX_NOTES=10000
MAX_STORE_BYTES=16*1024*1024
MARKS={'PARKING','ACTION','NODE_CHANGE','NONE'}
MARK_NAMES={'PARKING':'Parking lot','ACTION':'Action','NODE_CHANGE':'New topic'}   # NODE_CHANGE is the code the phone sends

def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS s3_note(
      seq INTEGER PRIMARY KEY AUTOINCREMENT, note_id TEXT UNIQUE NOT NULL,
      session_id TEXT NOT NULL, body TEXT NOT NULL, receipt TEXT NOT NULL,
      body_bytes INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS s3_note_session ON s3_note(session_id,seq)')

def canonical_uid(x):
    """Stage 3 Grok Rev A: note/session IDs must already be canonical lowercase hyphenated UUIDs,
    so the receipt echoes exactly the identifier the phone stored (no silent case/brace rewrite)."""
    v=uid(x)
    if v!=x:raise LinkError(400,'INVALID_UUID')
    return v

def normalise(body):
    if not isinstance(body,dict) or body.get('schema')!='eie.wlink.note/1':raise LinkError(400,'INVALID_NOTE_SCHEMA')
    note_id=canonical_uid(body.get('note_id'));sid=canonical_uid(body.get('session_id'));text=body.get('text');offset=body.get('offset_ms');marks=body.get('marks')
    if type(offset) is not int or not 0<=offset<=9007199254740991:raise LinkError(400,'INVALID_NOTE_OFFSET')
    if not isinstance(text,str) or not text.strip() or len(text)>MAX_NOTE_CHARS or any(ord(c)<32 and c not in '\t\n\r' for c in text):raise LinkError(400,'INVALID_NOTE_TEXT')
    try: size=len(text.encode('utf-8'))
    except UnicodeError:raise LinkError(400,'INVALID_NOTE_TEXT') from None
    if size>MAX_NOTE_BYTES:raise LinkError(413,'NOTE_LIMIT')
    if not isinstance(marks,list) or len(marks)>4 or any(not isinstance(m,str) or m not in MARKS for m in marks) or len(set(marks))!=len(marks) or ('NONE' in marks and len(marks)>1):raise LinkError(400,'INVALID_NOTE_MARKS')
    return {'schema':'eie.wlink.note/1','note_id':note_id,'session_id':sid,'offset_ms':offset,'text':text,'marks':marks}

def add(store,body,device):
    require_stage1();note=normalise(body);sid=note['session_id'];raw=canonical(note);size=len(raw.encode())
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE');init(db)
        row=db.execute('SELECT body FROM capture_session WHERE id=?',(sid,)).fetchone()
        if row is None:raise LinkError(404,'SESSION_NOT_FOUND')
        session=store.read_session(row[0])
        if session['case_id']!=store.case_id or session['status']!='OPEN' or session['capture_source']!='TYPED_NOTE' or session['mode_profile']['id']!='E_TYPED_NOTES' or session['consent']['participants_informed'] is not True or session['consent']['audio_allowed'] is not False:raise LinkError(409,'NOTE_SESSION_MISMATCH')
        old=db.execute('SELECT body,receipt FROM s3_note WHERE note_id=?',(note['note_id'],)).fetchone()
        if old:
            if store.vault.open_text(old[0])!=raw:raise LinkError(409,'NOTE_CONFLICT')
            # Re-pairing changes device ID. Exact immutable replay returns original attribution.
            return json.loads(old[1]),False
        count,used=db.execute('SELECT count(*),coalesce(sum(body_bytes),0) FROM s3_note').fetchone()
        if count>=MAX_NOTES or used+size>MAX_STORE_BYTES:raise LinkError(409,'NOTE_STORE_LIMIT')
        seq=db.execute('INSERT INTO s3_note(note_id,session_id,body,receipt,body_bytes) VALUES(?,?,?,?,?)',(note['note_id'],sid,store.vault.seal_text(raw),'',size)).lastrowid
        receipt={'schema':'eie.wlink.note_receipt/1','note_id':note['note_id'],'session_id':sid,'case_id':store.case_id,'seq':seq,'text_sha256':hashlib.sha256(note['text'].encode()).hexdigest(),'received_utc':now(),'received_by_device':device,'status':'STORED','synthetic_only':store.synthetic}
        db.execute('UPDATE s3_note SET receipt=? WHERE seq=?',(canonical(receipt),seq))
        # Journal contains no note text, tokens or redaction map.
        store.event('transcript_segment',{'session_id':sid,'note_id':note['note_id'],'source':'TYPED_NOTE','seq':seq,'status':'STORED'},db)
        return receipt,True

def status(store,sid):
    require_stage1();session=store.get(sid)
    if session['capture_source']!='TYPED_NOTE':raise LinkError(409,'NOTE_SESSION_MISMATCH')
    with store.connect() as db:
        init(db);count,last=db.execute('SELECT count(*),coalesce(max(seq),0) FROM s3_note WHERE session_id=?',(session['session_id'],)).fetchone()
    return {'schema':'eie.wlink.notes_status/1','session_id':session['session_id'],'case_id':store.case_id,'count':count,'last_seq':last,'synthetic_only':store.synthetic}

def snapshot(store,sid,*,after_seq=0,limit=100):
    """PC-only frozen selection; arrival sequence, not verified chronology or speech."""
    require_stage1();session=store.get(sid)
    if session['capture_source']!='TYPED_NOTE' or type(after_seq) is not int or after_seq<0 or type(limit) is not int or not 1<=limit<=300:raise LinkError(400,'INVALID_NOTE_SNAPSHOT')
    with store.connect() as db:
        init(db); rows=db.execute('SELECT body,receipt FROM s3_note WHERE session_id=? AND seq>? ORDER BY seq LIMIT ?',(session['session_id'],after_seq,limit)).fetchall()
    return [{'note':json.loads(store.vault.open_text(a)),'receipt':json.loads(b)} for a,b in rows]

# ---- Stage 3 Grok Rev A: PC-only read views for the Workshop Link panel (never HTTP routes) ----
def list_sessions(store):
    """PC owner view of typed-note capture sessions in the separate session store (not the case)."""
    require_stage1()
    with store.connect() as db:
        init(db)
        rows=db.execute('SELECT body FROM capture_session ORDER BY rowid').fetchall()
        counts=dict(db.execute('SELECT session_id,count(*) FROM s3_note GROUP BY session_id').fetchall())
    out=[]
    for (b,) in rows:
        s=store.read_session(b)
        out.append({'session_id':s['session_id'],'workshop_type':s['workshop_type'],'capture_source':s['capture_source'],'status':s['status'],'created_utc':s['created_utc'],'created_by_device':s['created_by_device'],'announced_by':s['consent']['announced_by'],'note_count':counts.get(s['session_id'],0)})
    return out

def list_notes(store,sid,*,limit=1000):
    """PC owner view, arrival order. Text stays on the PC; nothing here is logged."""
    require_stage1();sid=uid(sid)
    if type(limit) is not int or not 1<=limit<=MAX_NOTES:raise LinkError(400,'INVALID_LIMIT')
    with store.connect() as db:
        init(db);rows=db.execute('SELECT body,receipt FROM s3_note WHERE session_id=? ORDER BY seq LIMIT ?',(sid,limit)).fetchall()
    return [{'note':json.loads(store.vault.open_text(a)),'receipt':json.loads(b)} for a,b in rows]
