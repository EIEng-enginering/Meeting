"""The few OpenAI calls this program makes, over HTTPS with the standard library.

Checked against the official API reference on 2026-12-13 (developers.openai.com): GET /v1/models; POST /v1/responses with
`instructions`, `input`, `store: false` and `text.format` of type json_schema; errors 401, 404, 429 and 5xx.
Nothing here names a model, logs a request, or puts the key anywhere but the Authorization header.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

BASE_URL = 'https://api.openai.com/v1'
MAX_REPLY = 16 * 1024 * 1024
# Words in a model's id that show it is not for writing text. Only used to shorten the list; it can be switched off.
NOT_TEXT = ('embedding', 'whisper', 'tts', 'dall-e', 'image', 'moderation', 'audio', 'realtime', 'transcribe', 'sora', 'video')


class AIError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):          # a redirect would carry the key to another address
        return None


class OpenAIClient:
    def __init__(self, key: str, *, base_url: str = BASE_URL, timeout: float = 600.0) -> None:
        if not key:
            raise AIError('wrong_key', 'Add your OpenAI API key in Settings first.')
        if not (base_url.startswith('https://') or base_url.startswith('http://127.0.0.1')):
            raise AIError('request', 'Refusing to send the key without encryption.')
        self._key, self.base_url, self.timeout = key, base_url.rstrip('/'), timeout
        self._open = urllib.request.build_opener(_NoRedirect()).open

    def __repr__(self) -> str:
        return 'OpenAIClient(key hidden)'

    def _call(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode('utf-8')
        headers = {'Authorization': 'Bearer ' + self._key, 'Accept': 'application/json', 'User-Agent': 'EIE-Minutes'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        try:
            request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
            with self._open(request, timeout=timeout or self.timeout) as reply:
                raw = reply.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as exc:
            raise _explain_http(exc) from None
        except (socket.timeout, TimeoutError):
            raise AIError('timeout', 'OpenAI took too long to answer. Try again; for a very long meeting, make the part size smaller in Settings.') from None
        except (urllib.error.URLError, OSError, ValueError):
            raise AIError('offline', 'Could not reach OpenAI. Check the internet connection (and any firewall or proxy), then try again.') from None
        if len(raw) > MAX_REPLY:
            raise AIError('bad_reply', 'The reply from OpenAI was far too large and was not used.')
        try:
            return json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeError):
            raise AIError('bad_reply', 'The reply from OpenAI could not be read.') from None

    def list_models(self, *, text_only: bool = True) -> list[str]:
        """Newest first. This is also how a key is checked: a wrong key is refused here."""
        data = self._call('GET', '/models', timeout=30).get('data')
        if not isinstance(data, list):
            raise AIError('bad_reply', 'OpenAI did not send a list of models.')
        rows = [m for m in data if isinstance(m, dict) and isinstance(m.get('id'), str)]
        rows.sort(key=lambda m: (-(m.get('created') or 0), m['id']))
        return [m['id'] for m in rows if not text_only or not any(word in m['id'].lower() for word in NOT_TEXT)]

    def test_model(self, model: str) -> None:
        """A tiny request that shows the account has credit and may use this model. Sends no meeting data."""
        self.structured(model, 'Reply with ok true.', 'ping', 'ping_reply',
                        {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'], 'additionalProperties': False}, timeout=90)

    def structured(self, model: str, instructions: str, text: str, name: str, schema: dict, timeout: float | None = None) -> tuple[dict, dict]:
        """One request that must answer as JSON matching `schema`. Returns (the object, token use)."""
        if not model:
            raise AIError('no_model', 'Choose a model in Settings first.')
        reply = self._call('POST', '/responses', {
            'model': model, 'instructions': instructions, 'input': text, 'store': False,
            'text': {'format': {'type': 'json_schema', 'name': name, 'schema': schema, 'strict': True}},
        }, timeout=timeout)
        if reply.get('status') == 'incomplete':
            reason = (reply.get('incomplete_details') or {}).get('reason')
            raise AIError('incomplete', f'The model stopped before it finished ({reason or "reason not given"}), so nothing was kept from this part. '
                                        'Make the part size smaller in Settings, or choose another model.')
        if reply.get('status') not in (None, 'completed') or reply.get('error'):
            raise AIError('failed', 'OpenAI could not produce a reply. Try again.')
        pieces = []
        for item in reply.get('output') or []:
            if not isinstance(item, dict) or item.get('type') != 'message':
                continue
            for part in item.get('content') or []:
                if part.get('type') == 'refusal':
                    raise AIError('refused', 'The model declined to write minutes from this text.')
                if part.get('type') == 'output_text':
                    pieces.append(part.get('text') or '')
        try:
            result = json.loads(''.join(pieces))
        except ValueError:
            raise AIError('bad_reply', 'The model did not answer in the expected form. Try again, or choose another model.') from None
        if not isinstance(result, dict):
            raise AIError('bad_reply', 'The model did not answer in the expected form.')
        usage = reply.get('usage') or {}
        return result, {k: int(usage.get(k) or 0) for k in ('input_tokens', 'output_tokens', 'total_tokens')}


def _explain_http(exc: urllib.error.HTTPError) -> AIError:
    """Plain words. OpenAI's own message is not shown: it can repeat part of the key."""
    try:
        error = json.loads(exc.read(65536).decode('utf-8')).get('error') or {}
    except (ValueError, UnicodeError, OSError, AttributeError):
        error = {}
    code, kind, message = str(error.get('code') or ''), str(error.get('type') or ''), str(error.get('message') or '').lower()
    status = exc.code
    if status == 401:
        return AIError('wrong_key', 'OpenAI did not accept the API key. Check it, or make a new one, and save it again in Settings.')
    if status == 429:
        if kind == 'insufficient_quota' or code in ('insufficient_quota', 'credit_balance_exhausted') or code.endswith(('_spend_limit_exceeded', '_usage_limit_exceeded')):
            return AIError('no_credit', 'Your OpenAI account has no credit left or has reached its spending limit. Add credit or raise the limit on the OpenAI website.')
        return AIError('rate_limit', 'OpenAI is limiting how fast this key can be used. Wait a minute and press Retry; finished parts are kept.')
    if status == 404 or code == 'model_not_found' or status == 403:
        return AIError('model', 'This key cannot use that model (it may not exist, or your project has no access). Refresh the list and choose another.')
    if status == 413 or code == 'context_length_exceeded' or (status == 400 and ('context' in message or 'too large' in message or 'maximum' in message and 'token' in message)):
        return AIError('too_large', 'The request is too large for this model. Make the part size smaller in Settings, then try again.')
    if status == 400:
        hint = ' This model may not support structured replies; choose another.' if 'format' in str(error.get('param') or '') or 'json_schema' in message else ''
        return AIError('request', f'OpenAI refused the request ({code or kind or "400"}).' + hint)
    if status >= 500:
        return AIError('service', 'OpenAI has a problem at the moment. Wait a little and press Retry.')
    return AIError('request', f'OpenAI refused the request (HTTP {status}).')
