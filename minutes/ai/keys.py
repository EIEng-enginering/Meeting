"""The customer's OpenAI API key. It is kept in Windows Credential Manager, or read from OPENAI_API_KEY.
It is never written to a file, a log, an error message or an export; on screen only its last four characters are shown."""
from __future__ import annotations

import os

SERVICE = 'EIE Minutes'
ACCOUNT = 'openai_api_key'
ENV = 'OPENAI_API_KEY'


class KeyError_(RuntimeError):
    pass


def _keyring():
    try:
        import keyring
        return keyring
    except ImportError:
        return None


def get_key() -> tuple[str, str]:
    """(key, where it came from) or ('', ''). A key saved in the program wins over the environment variable."""
    ring = _keyring()
    if ring is not None:
        try:
            saved = ring.get_password(SERVICE, ACCOUNT)
        except Exception:
            saved = None
        if saved:
            return saved, 'Windows Credential Manager'
    value = os.environ.get(ENV, '').strip()
    return (value, f'the {ENV} environment variable') if value else ('', '')


def save_key(key: str) -> None:
    key = key.strip()
    if len(key) < 20 or len(key) > 500 or not key.isascii() or any(c.isspace() for c in key):
        raise KeyError_('That does not look like an API key. Copy the whole key, with no spaces.')
    ring = _keyring()
    if ring is None:
        raise KeyError_('Windows Credential Manager is not available on this PC.')
    try:
        ring.set_password(SERVICE, ACCOUNT, key)
    except Exception:
        raise KeyError_('Windows Credential Manager would not save the key.') from None


def remove_key() -> None:
    ring = _keyring()
    if ring is not None:
        try:
            ring.delete_password(SERVICE, ACCOUNT)
        except Exception:
            pass


def masked(key: str) -> str:
    return f'…{key[-4:]}' if len(key) >= 8 else '…'


def describe() -> str:
    key, source = get_key()
    return f'Using the key ending {masked(key)} from {source}.' if key else 'No API key yet.'
