"""Bounded local HTTPS link between the phone app and this PC: pairing, typed notes and opt-in audio. No AI here.
Names in session records, note text and audio are encrypted on disk (see minutes/vault.py)."""
from __future__ import annotations
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from pathlib import Path
import hashlib, hmac, ipaddress, json, secrets, sqlite3, ssl, threading, time, uuid
from collections import deque
from contextlib import contextmanager
from urllib.parse import urlsplit, parse_qs
from .. import edition, vault
from .profiles import mode_profile

MAX_BODY = 16_384
MAX_SESSIONS = 100
MAX_DEVICES = 8
WORKSHOP_TYPES = {'BOARD','TEAM','PROJECT','CLIENT','OTHER',
                  'CUSTOM'}   # CUSTOM: sent by the earlier phone app; kept so that it still works
MAX_CONNECTIONS = 8
MAX_PER_ADDRESS = 4
MAX_CONSENT_CHARS = 1500
DEFAULT_CONSENT = {
    'audio': ('This meeting will be recorded on this phone and copied to the meeting PC to prepare draft minutes. The sound stays on that PC. '
              'Voices may be compared on that PC to note who is speaking. The written transcript may be sent to an AI service to help draft the minutes. '
              'Please say now if you do not want to be recorded.'),
    'notes': 'Typed notes will be taken during this meeting to prepare draft minutes. No audio is recorded in this session.',
}

def consent_payload(consent=None):
    """The wording the phone reads out, each with a short version label that is recorded with every session."""
    out={}
    for kind,default in DEFAULT_CONSENT.items():
        text=' '.join(str((consent or {}).get(kind) or '').split())[:MAX_CONSENT_CHARS] or default
        out[kind]=text; out[kind+'_version']=kind+'-'+sha(text)[:10]
    return out
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in ('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))

def now(): return datetime.now(timezone.utc).isoformat()
def sha(s): return hashlib.sha256(s.encode('utf-8')).hexdigest()
def canonical(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def uid(x):
    if not isinstance(x,str): raise LinkError(400,'INVALID_UUID')
    try: return str(uuid.UUID(x))
    except ValueError: raise LinkError(400,'INVALID_UUID') from None

def clean_text(x,n=120):
    if not isinstance(x,str) or not x.strip() or len(x)>n or any(ord(c)<32 for c in x):
        raise LinkError(400,'INVALID_TEXT')
    return x.strip()

def require_stage1():
    if edition.is_demo(): raise LinkError(403,'DEMO_DISABLED')

class LinkError(RuntimeError):
    def __init__(self,status,code):
        super().__init__(code); self.status=status; self.code=code

class SessionStore:
    """Separate capture DB, deliberately never receives any case-file path."""
    def __init__(self,root,case_id):
        root=Path(root); root.mkdir(parents=True,exist_ok=True)
        self.path=root/f'{uid(case_id)}.wlink.sqlite'
        # Refuse symlinks and any unexpected extension; local trusted user directory only.
        if self.path.is_symlink(): raise LinkError(400,'INVALID_STORE')
        self.case_id=case_id
        self.vault=vault.for_folder(root)
        self.synthetic=False      # set by the running link; only changes what its receipts say about the data
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS capture_session(id TEXT PRIMARY KEY, request TEXT NOT NULL, body TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS link_event(event_id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, occurred_utc TEXT NOT NULL, payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS deleted_session(id TEXT PRIMARY KEY, deleted_utc TEXT NOT NULL, actor TEXT NOT NULL, chunks INTEGER NOT NULL, audio_ms INTEGER NOT NULL);''')
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=3)
        try:
            with db: yield db
        finally: db.close()
    def event(self,kind,payload,db=None):
        if db is None:
            with self.connect() as c: self.event(kind,payload,c)
        else: db.execute('INSERT INTO link_event(type,occurred_utc,payload) VALUES(?,?,?)',(kind,now(),canonical(payload)))
    def _refuse_deleted(self,db,sid):
        """The phone makes a session again when the PC does not know it. One the owner deleted must stay deleted (410, not 404)."""
        if db.execute('SELECT 1 FROM deleted_session WHERE id=?',(sid,)).fetchone(): raise LinkError(410,'SESSION_DELETED')
    def create(self,request,device):
        sid=request['session_id']; body={**request,'schema':'eie.wlink.session/1','created_utc':now(),'created_by_device':device,'status':'OPEN','redaction':{'enabled':True,'map_id':None},'linked_workshop_session_id':None}
        encoded=canonical(request)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._refuse_deleted(db,sid)
            row=db.execute('SELECT request,body FROM capture_session WHERE id=?',(sid,)).fetchone()
            if row:
                old=self.read_session(row[1])
                if self.vault.open_text(row[0])!=encoded or old['created_by_device']!=device: raise LinkError(409,'SESSION_CONFLICT')
                return old,False
            if db.execute('SELECT count(*) FROM capture_session').fetchone()[0]>=MAX_SESSIONS: raise LinkError(409,'SESSION_LIMIT')
            db.execute('INSERT INTO capture_session VALUES(?,?,?)',(sid,self.vault.seal_text(encoded),self.vault.seal_text(canonical(body))))
            self.event('session_state',{k:body[k] for k in ('session_id','case_id','capture_source','status','created_utc')},db)   # no names in the journal
        return body,True
    def get(self,sid):
        with self.connect() as db:
            self._refuse_deleted(db,uid(sid))
            row=db.execute('SELECT body FROM capture_session WHERE id=?',(uid(sid),)).fetchone()
        if row is None: raise LinkError(404,'SESSION_NOT_FOUND')
        return self.read_session(row[0])
    def read_session(self,stored): return json.loads(self.vault.open_text(stored))
    def events(self,cursor):
        with self.connect() as db: rows=db.execute('SELECT event_id,type,occurred_utc,payload FROM link_event WHERE event_id>? ORDER BY event_id LIMIT 100',(cursor,)).fetchall()
        return {'events':[{'schema':'eie.wlink.event/1','event_id':i,'type':t,'occurred_utc':ts,'payload':json.loads(p)} for i,t,ts,p in rows],'next_event_id':rows[-1][0] if rows else cursor}

class BoundedTLS(ThreadingMixIn,HTTPServer):
    """At most MAX_CONNECTIONS at once and MAX_PER_ADDRESS from one device; each has 8 seconds for handshake, request and reply."""
    allow_reuse_address=False      # on Windows, reuse would let another program take over the same port
    daemon_threads=True
    block_on_close=False
    request_queue_size=16
    def __init__(self,address,handler,context):
        self.context=context; self._slots=threading.Lock(); self._open={}
        super().__init__(address,handler)
    def process_request(self,request,client_address):
        ip=client_address[0]
        with self._slots:
            if sum(self._open.values())>=MAX_CONNECTIONS or self._open.get(ip,0)>=MAX_PER_ADDRESS:
                request.close(); return
            self._open[ip]=self._open.get(ip,0)+1
        super().process_request(request,client_address)
    def process_request_thread(self,request,client_address):
        conn=None; timer=None
        try:
            request.settimeout(3)
            conn=self.context.wrap_socket(request,server_side=True,do_handshake_on_connect=False)
            def expire():
                try: conn.shutdown(2)
                except OSError: pass
            timer=threading.Timer(8,expire); timer.daemon=True; timer.start()
            conn.do_handshake(); self.finish_request(conn,client_address)
        except Exception: pass          # never log user text or tokens
        finally:
            if timer: timer.cancel()
            self.shutdown_request(conn if conn is not None else request)
            with self._slots:
                ip=client_address[0]; self._open[ip]-=1
                if not self._open[ip]: del self._open[ip]
    def handle_error(self,request,client_address): pass

class WorkshopLink:
    """Owner-thread start/stop; HTTP thread only accesses separate store.
    Pass active WorkingSession.case_id from real PC integration, never a file path.
    """
    def __init__(self,case_id,store_root,case_title='Meeting',consent=None):
        self.case_id=uid(case_id); self.case_title=clean_text(case_title); self.consent=consent_payload(consent)
        self.store_root=Path(store_root); self.lock=threading.RLock(); self.active=False
        self.devices={}; self.pending=None; self.server=None; self.thread=None; self.attempts=deque(); self.last_seen={}
        self.audio_enabled=False   # Stage 4.1: off at every start; only the PC owner's explicit call turns it on
        self.synthetic=False
    def set_audio_enabled(self,flag):
        """PC owner thread only. Allows phones to open AUDIO sessions and send chunks until the link stops. Never persisted."""
        if type(flag) is not bool: raise LinkError(400,'INVALID_FLAG')
        with self.lock:
            self.check(); self.audio_enabled=flag
            self.store.event('audio_capture',{'enabled':flag})
    def audio_ready(self):
        if not self.audio_enabled: raise LinkError(403,'AUDIO_DISABLED')
    def start(self,host,port,certfile,keyfile,*,synthetic_only=False):
        require_stage1()
        # Owner decision 2026-12-08: real meetings are allowed. The flag only records whether the data was declared synthetic.
        self.synthetic=synthetic_only is True
        with self.lock:
            if self.active: raise LinkError(409,'ALREADY_RUNNING')
            try: ip=ipaddress.IPv4Address(host)
            except ValueError: raise LinkError(400,'INVALID_BIND') from None
            if not any(ip in n for n in PRIVATE_NETS) or str(ip).endswith('.255'): raise LinkError(400,'INVALID_BIND')
            if type(port) is not int or not 0<=port<=65535: raise LinkError(400,'INVALID_PORT')
            cert=Path(certfile).read_text(encoding='ascii').split('-----END CERTIFICATE-----')[0]+'-----END CERTIFICATE-----'
            self.pin=hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest()
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.minimum_version=ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(str(certfile),str(keyfile)); self.store=SessionStore(self.store_root,self.case_id); self.store.synthetic=self.synthetic
            self.devices.clear(); self.pending=None; self.attempts.clear(); self.audio_enabled=False
            self.server=BoundedTLS((str(ip),port),Handler,ctx); self.server.link=self
            self.host,self.port=self.server.server_address; self.active=True
            self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.1},daemon=True)
            self.thread.start()
            return self.host,self.port
    def pairing_payload(self):
        with self.lock:
            self.check(); token=secrets.token_urlsafe(32); self.pending=(sha(token),time.monotonic()+600)
            return {'schema':'eie.wlink.pair/1','host':self.host,'port':self.port,'cert_sha256':self.pin,'pair_token':token,'case_id':self.case_id,'case_title':self.case_title}
    def check(self):
        require_stage1()
        if not self.active: raise LinkError(503,'CASE_CLOSED')
    def pair(self,body):
        self.check()
        t=time.monotonic()
        while self.attempts and self.attempts[0]<t-60: self.attempts.popleft()
        if len(self.attempts)>=30: raise LinkError(429,'PAIR_RATE_LIMIT')
        self.attempts.append(t)
        if body.get('schema')!='eie.wlink.pair_request/1' or body.get('case_id')!=self.case_id: raise LinkError(403,'PAIR_REFUSED')
        token=body.get('pair_token'); pending=self.pending
        if not isinstance(token,str) or len(token)>128 or not pending or t>=pending[1] or not hmac.compare_digest(sha(token),pending[0]): raise LinkError(403,'PAIR_REFUSED')
        if len(self.devices)>=MAX_DEVICES: raise LinkError(409,'DEVICE_LIMIT')
        name=clean_text(body.get('device_name')); did=str(uuid.uuid4()); secret=secrets.token_urlsafe(32)
        self.store.event('device_paired',{'device_id':did})
        self.pending=None; self.devices[did]=(sha(secret),name)
        return {'device_id':did,'device_token':secret,'server_time_utc':now(),'consent':dict(self.consent)}
    def auth(self,header):
        if not header or not header.startswith('Bearer ') or len(header)>160: raise LinkError(401,'UNPAIRED')
        h=sha(header[7:]);
        for did,(digest,name) in self.devices.items():
            if hmac.compare_digest(h,digest):
                self.last_seen[did]=now(); return did
        raise LinkError(401,'UNPAIRED')
    def device_list(self):
        with self.lock: return [{'device_id':d,'device_name':v[1],'last_seen_utc':self.last_seen.get(d)} for d,v in self.devices.items()]
    def pairing_seconds_left(self):
        """PC panel only: seconds until the current one-time QR token expires (0 if none)."""
        with self.lock:
            p=self.pending
            return 0 if not p else max(0,int(p[1]-time.monotonic()))
    def cancel_pairing(self):
        with self.lock: self.pending=None
    def revoke(self,did):
        with self.lock:
            self.check()
            if did in self.devices:
                self.store.event('device_revoked',{'device_id':did}); self.devices.pop(did); self.last_seen.pop(did,None)
    def create_session(self,body,device):
        if body.get('schema')!='eie.wlink.session_request/1' or body.get('case_id')!=self.case_id: raise LinkError(409,'CASE_MISMATCH')
        kind=body.get('workshop_type'); consent=body.get('consent')
        if not isinstance(kind,str) or kind not in WORKSHOP_TYPES: raise LinkError(400,'INVALID_WORKSHOP_TYPE')
        source=body.get('capture_source')
        if source not in ('UPLOAD','TYPED_NOTE','AUDIO'): raise LinkError(400,'INVALID_CAPTURE_SOURCE')
        # Consent: typed notes and uploads never allow audio. An AUDIO session needs audio_allowed true AND the PC owner's explicit switch.
        audio=source=='AUDIO'
        if not isinstance(consent,dict) or consent.get('participants_informed') is not True or consent.get('audio_allowed') is not audio: raise LinkError(400,'CONSENT_REQUIRED')
        if audio and not self.audio_enabled: raise LinkError(403,'AUDIO_DISABLED')
        announced=clean_text(consent.get('announced_utc'),64)
        try:
            dt=datetime.fromisoformat(announced.replace('Z','+00:00'))
            if dt.utcoffset() is None or dt.utcoffset().total_seconds()!=0: raise ValueError
        except ValueError: raise LinkError(400,'INVALID_UTC') from None
        req={'session_id':uid(body.get('session_id')),'case_id':self.case_id,'workshop_type':kind,'worksheet_definition_id':'builtin:'+kind.lower()+'/1','capture_source':source,'mode_profile':mode_profile({'UPLOAD':'F_UPLOAD_AND_FILL','TYPED_NOTE':'E_TYPED_NOTES','AUDIO':'A_RECORD_THEN_GENERATE'}[source]),'consent':{'announced_utc':announced,'announced_by':clean_text(consent.get('announced_by')),'text_version':clean_text(consent.get('text_version'),40),'participants_informed':True,'audio_allowed':audio}}
        return self.store.create(req,device)
    def stop(self):
        with self.lock:
            if not self.active: return
            self.active=False; self.devices.clear(); self.last_seen.clear(); self.pending=None; self.audio_enabled=False
            server=self.server; thread=self.thread
        server.shutdown(); server.server_close(); thread.join(10)
    def case_closed(self): self.stop()

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    server_version='EIEMinutes'; sys_version=''
    def log_message(self,*args): pass
    def reply(self,status,data):
        raw=canonical(data).encode('utf-8'); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-store'); self.send_header('Connection','close'); self.end_headers(); self.wfile.write(raw)
    def body(self):
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1: raise LinkError(400,'BAD_LENGTH')
        try: n=int(self.headers['Content-Length'])
        except (TypeError,ValueError): raise LinkError(400,'BAD_LENGTH') from None
        if not 0<n<=MAX_BODY: raise LinkError(413,'BODY_LIMIT')
        if self.headers.get_content_type()!='application/json': raise LinkError(415,'JSON_REQUIRED')
        try:
            def unique(pairs):
                result={}
                for k,v in pairs:
                    if k in result: raise ValueError('duplicate key')
                    result[k]=v
                return result
            b=json.loads(self.rfile.read(n).decode('utf-8'),object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError,UnicodeError,RecursionError): raise LinkError(400,'INVALID_JSON') from None
        if not isinstance(b,dict): raise LinkError(400,'OBJECT_REQUIRED')
        return b
    def audio_upload(self,link,parsed):
        """Stage 4.1: POST /audio?session_id=&seq=&start_offset_ms=&duration_ms=&sha256= with the raw WAV as body.
        Order matters: the device is authenticated BEFORE a byte of the (up to 2 MiB) body is read; audio being switched off is answered after draining the bounded body."""
        from .audio_chunks import parse_meta,check_chunk,add_chunk,MAX_CHUNK_BYTES
        with link.lock:
            link.check(); device=link.auth(self.headers.get('Authorization'))
            try: link.audio_ready(); switched_off=None
            except LinkError as e: switched_off=e
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1: raise LinkError(400,'BAD_LENGTH')
        try: n=int(self.headers['Content-Length'])
        except (TypeError,ValueError): raise LinkError(400,'BAD_LENGTH') from None
        if not 0<n<=MAX_CHUNK_BYTES: raise LinkError(413,'BODY_LIMIT')
        if switched_off is not None:
            self.rfile.read(n)   # Stage 4.3: an authenticated phone is told AUDIO_DISABLED in a readable answer, not by a reset connection (same bound as below)
            raise switched_off
        try:
            if self.headers.get_content_type()!='audio/wav': raise LinkError(415,'WAV_REQUIRED')
            meta=parse_meta(parse_qs(parsed.query),n)
        except LinkError:
            self.rfile.read(n)   # a device that passed authentication and is within the size limit still gets a readable answer, not a reset connection (bounded: n <= 2 MiB, 8 s deadline)
            raise
        raw=self.rfile.read(n)
        if len(raw)!=n: raise LinkError(400,'BODY_SHORT')
        check_chunk(meta,raw)
        with link.lock:
            link.check(); link.audio_ready()
            if device not in link.devices: raise LinkError(401,'UNPAIRED')
            receipt,created=add_chunk(link.store,meta,raw,device)
        return (201 if created else 200),receipt
    def handle_route(self,method):
        link=self.server.link
        try:
            parsed=urlsplit(self.path); path=parsed.path
            if parsed.scheme or parsed.netloc or len(self.path)>1024: raise LinkError(400,'INVALID_PATH')
            # Read a bounded request before lock. Check active/edition again inside lock.
            if method=='POST' and path=='/audio':
                self.reply(*self.audio_upload(link,parsed)); return
            body=self.body() if method=='POST' else None
            with link.lock:
                link.check()
                if method=='GET' and path=='/health': status,data=200,{'status':'READY','version':1,'synthetic_only':link.synthetic}
                elif method=='POST' and path=='/pair': status,data=200,link.pair(body)
                else:
                    device=link.auth(self.headers.get('Authorization'))
                    if path=='/session' and method=='POST':
                        data,created=link.create_session(body,device); status=201 if created else 200
                    elif path=='/session' and method=='GET':
                        q=parse_qs(parsed.query); data=link.store.get(q.get('session_id',[''])[0]); status=200
                    elif path=='/note' and method=='POST':
                        from .typed_notes import add
                        data,created=add(link.store,body,device); status=201 if created else 200
                    elif path=='/notes/status' and method=='GET':
                        from .typed_notes import status as note_status
                        data=note_status(link.store,parse_qs(parsed.query).get('session_id',[''])[0]);status=200
                    elif path=='/audio/gap' and method=='POST':
                        from .audio_chunks import add_gap
                        link.audio_ready(); data,created=add_gap(link.store,body,device); status=201 if created else 200
                    elif path=='/audio/status' and method=='GET':
                        from .audio_chunks import status as audio_status
                        link.audio_ready(); data=audio_status(link.store,parse_qs(parsed.query).get('session_id',[''])[0]); status=200
                    elif path=='/events' and method=='GET':
                        try:
                            cursor=int(parse_qs(parsed.query).get('since_event_id',['0'])[0])
                            if not 0<=cursor<=2**63-1: raise ValueError
                        except ValueError: raise LinkError(400,'INVALID_CURSOR') from None
                        data=link.store.events(cursor); status=200
                    else: raise LinkError(404,'UNKNOWN_ROUTE')
            self.reply(status,data)
        except LinkError as e: self.reply(e.status,{'error':e.code})
        except (OSError,sqlite3.Error,ValueError,TypeError,OverflowError,vault.VaultError):
            try: self.reply(500,{'error':'LINK_ERROR'})
            except OSError: pass
    def do_GET(self): self.handle_route('GET')
    def do_POST(self): self.handle_route('POST')
