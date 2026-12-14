"""Encryption of what this program keeps on the PC.

AES-256-GCM with one data key per data folder. The key file is itself protected with Windows DPAPI, so it only opens for the
Windows account that made it. This guards against another user of the PC, a copied folder or a lost disk. It does NOT guard
against software running as the same user. A recovery key can be written down and restored if the Windows account is lost.

Data written before encryption existed (no magic header) is still read as it is.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import secrets
import sys
import threading
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b'EIE1'
TEXT_PREFIX = 'enc1:'
KEY_FILE = 'data.key'
MARKER_FILE = 'ENCRYPTED - keep data.key.txt'
_DPAPI_MAGIC = b'DPAPI1'


class VaultError(RuntimeError):
    pass


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    call.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    call.restype = wintypes.BOOL
    if not call(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(result)):   # 0x1: never show a prompt
        raise VaultError('Windows could not open the data key. It belongs to another Windows account, or the account was reset. Restore it with the recovery key.')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def _protect(key: bytes) -> bytes:
    if sys.platform == 'win32':
        return _DPAPI_MAGIC + _dpapi(key, True)
    return b'PLAIN1' + key          # not Windows: developer use only


def _unprotect(blob: bytes) -> bytes:
    if blob.startswith(_DPAPI_MAGIC):
        return _dpapi(blob[len(_DPAPI_MAGIC):], False)
    if blob.startswith(b'PLAIN1') and sys.platform != 'win32':
        return blob[6:]
    raise VaultError('The data key file is damaged. Restore it with the recovery key.')


class Vault:
    def __init__(self, folder) -> None:
        self.folder = Path(folder)
        self.key_path = self.folder / KEY_FILE
        self._aes = AESGCM(self._load_or_create())

    def _load_or_create(self) -> bytes:
        if self.key_path.exists():
            key = _unprotect(self.key_path.read_bytes())
            if len(key) != 32:
                raise VaultError('The data key file is damaged. Restore it with the recovery key.')
            return key
        if (self.folder / MARKER_FILE).exists():
            raise VaultError(f'The data key file ({self.key_path}) is missing, so the meetings here cannot be opened. Put it back, or restore it with the recovery key.')
        key = secrets.token_bytes(32)
        self._write_key(key)
        return key

    def _write_key(self, key: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.key_path.with_suffix('.tmp')
        tmp.write_bytes(_protect(key))
        os.replace(tmp, self.key_path)
        (self.folder / MARKER_FILE).write_text('The meetings in this folder are encrypted. Without data.key (or your recovery key) they cannot be read.\n', encoding='utf-8')
        self._key_copy = key

    # ---- bytes and files
    def seal(self, plain: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        return MAGIC + nonce + self._aes.encrypt(nonce, plain, MAGIC)

    def open(self, blob: bytes) -> bytes:
        if not blob.startswith(MAGIC):
            return blob
        try:
            return self._aes.decrypt(blob[4:16], blob[16:], MAGIC)
        except (InvalidTag, ValueError):
            raise VaultError('A stored file could not be decrypted: it was changed, damaged, or made with another data key.') from None

    def read_file(self, path) -> bytes:
        return self.open(Path(path).read_bytes())

    def write_file(self, path, plain: bytes) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + '.part')
        with open(part, 'wb') as out:
            out.write(self.seal(plain))
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, path)

    # ---- text held inside databases
    def seal_text(self, text: str) -> str:
        return TEXT_PREFIX + base64.b64encode(self.seal(text.encode('utf-8'))).decode('ascii')

    def open_text(self, value: str) -> str:
        if not value.startswith(TEXT_PREFIX):
            return value
        try:
            blob = base64.b64decode(value[len(TEXT_PREFIX):], validate=True)
        except (binascii.Error, ValueError):
            raise VaultError('A stored entry is damaged.') from None
        return self.open(blob).decode('utf-8')

    # ---- recovery
    def recovery_key(self) -> str:
        raw = _unprotect(self.key_path.read_bytes())
        text = base64.b32encode(raw + hashlib.sha256(raw).digest()[:3]).decode('ascii').rstrip('=')
        return '-'.join(text[i:i + 4] for i in range(0, len(text), 4))


def decode_recovery_key(text: str) -> bytes:
    compact = ''.join(c for c in str(text).upper() if c.isalnum())
    try:
        raw = base64.b32decode(compact + '=' * (-len(compact) % 8))
    except (binascii.Error, ValueError):
        raise VaultError('That is not a recovery key.') from None
    if len(raw) != 35 or hashlib.sha256(raw[:32]).digest()[:3] != raw[32:]:
        raise VaultError('That recovery key has a mistake in it. Check it letter by letter.')
    return raw[:32]


def restore_key(folder, text: str) -> None:
    """Writes the data key again from the recovery key, for this Windows account."""
    key = decode_recovery_key(text)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / KEY_FILE
    if path.exists():
        os.replace(path, path.with_name(f'{KEY_FILE}.replaced-{secrets.token_hex(4)}'))
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(_protect(key))
    os.replace(tmp, path)
    with _lock:
        _cache.pop(str(folder.resolve()), None)


_cache: dict[str, Vault] = {}
_lock = threading.Lock()


def for_folder(folder) -> Vault:
    folder = Path(folder)
    with _lock:
        name = str(folder.resolve())
        vault = _cache.get(name)
        if vault is None or not vault.key_path.exists():
            vault = _cache[name] = Vault(folder)
        return vault
