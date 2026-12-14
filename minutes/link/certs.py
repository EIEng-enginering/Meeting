"""Stage 3 (Grok Rev A): ephemeral self-signed TLS identity for the synthetic Workshop Link.

The phone trusts ONLY the exact leaf SHA-256 carried in the one-time QR, so no CA, no
hostname trust and no system trust store is involved. The private key never leaves the PC
and is never placed in the QR, logs or session store. A fresh identity per PC session is
the default; rotating it simply means phones must re-pair (pin mismatch is refused).

Backends: the optional `cryptography` package (preferred on Windows) or the OpenSSL CLI.
Windows note: key files are written to the caller's directory with default user-profile
ACLs; hardened ACL/DPAPI protection is an open Stage 8 item.
"""
from __future__ import annotations
from pathlib import Path
import hashlib, os, shutil, ssl, subprocess

class CertError(RuntimeError): pass

def leaf_sha256(certfile) -> str:
    pem=Path(certfile).read_text(encoding='ascii')
    first=pem.split('-----END CERTIFICATE-----')[0]+'-----END CERTIFICATE-----\n'
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(first)).hexdigest()

def _restrict(path:Path):
    try: os.chmod(path,0o600)
    except OSError: pass

def generate(directory, *, days:int=2, common_name:str='eie-minutes-link', backend:str='auto'):
    """Create cert.pem/key.pem in `directory` (created if missing). Returns (cert, key, pin)."""
    if type(days) is not int or not 1<=days<=30: raise CertError('days must be 1..30')
    d=Path(directory); d.mkdir(parents=True,exist_ok=True)
    cert=d/'wlink-cert.pem'; key=d/'wlink-key.pem'
    for p in (cert,key):
        if p.is_symlink(): raise CertError('Refusing symlinked certificate path')
    use=backend
    if use=='auto':
        try:
            import cryptography  # noqa: F401
            use='cryptography'
        except ImportError:
            use='openssl'
    if use=='cryptography': _gen_cryptography(cert,key,days,common_name)
    elif use=='openssl': _gen_openssl(cert,key,days,common_name)
    else: raise CertError('Unknown backend')
    _restrict(key)
    return cert,key,leaf_sha256(cert)

def _gen_cryptography(cert,key,days,cn):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    k=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)])
    t=datetime.now(timezone.utc)
    c=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
       .serial_number(x509.random_serial_number()).not_valid_before(t-timedelta(minutes=5))
       .not_valid_after(t+timedelta(days=days))
       .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
       .sign(k,hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))

def _find_openssl():
    """The OpenSSL on PATH, else (Windows) the copy Git for Windows installs under Program Files, which Git does not put on PATH."""
    found=shutil.which('openssl')
    if found or os.name!='nt': return found
    for base in (os.environ.get('ProgramW6432'),os.environ.get('ProgramFiles')):
        if base:
            p=Path(base)/'Git'/'mingw64'/'bin'/'openssl.exe'
            if p.is_file(): return str(p)
    return None

def _gen_openssl(cert,key,days,cn):
    exe=_find_openssl()
    if not exe: raise CertError('Neither the cryptography package nor the OpenSSL CLI is available')
    r=subprocess.run([exe,'req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1','-nodes',
                      '-keyout',str(key),'-out',str(cert),'-days',str(days),'-subj','/CN='+cn],capture_output=True)
    if r.returncode!=0: raise CertError('OpenSSL certificate generation failed')
