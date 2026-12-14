"""Request policy and an opt-in, in-memory list of contacted hosts."""
import re
import threading
from urllib.parse import urljoin, urlsplit

import requests

REDIRECTS = {301, 302, 303, 307, 308}
LINK = re.compile(r'\b(?:https?|ftp)://\S+', re.I)
SECRET = re.compile(r'\b(?:bearer\s+|(?:authorization|cookie|authkey|api[_-]?key|(?:access[_-]?)?token|password)\s*[:=]\s*).*', re.I)


def endpoint(address, allow_http=False):
    if not isinstance(address, str) or '\\' in address or any(ord(c) <= 32 or ord(c) == 127 for c in address):
        return None
    try:
        parts = urlsplit(address)
        port = parts.port
        if (parts.scheme == 'https' or allow_http and parts.scheme == 'http') and parts.hostname and '@' not in parts.netloc and port != 0:
            return parts.scheme, parts.hostname.encode('idna').decode('ascii').lower(), port or (443 if parts.scheme == 'https' else 80)
    except (ValueError, UnicodeError):
        pass
    return None


def display(text):
    return SECRET.sub('[private]', LINK.sub('[link hidden]', str(text)))


class Network:
    def __init__(self, transport=None):
        self.transport = transport or requests.request
        self._lock = threading.Lock()
        self._observing = False
        self._hosts = {}

    def observe(self, enabled):
        with self._lock:
            self._observing = enabled
            self._hosts.clear()

    def observed(self):
        with self._lock:
            return self._observing, list(self._hosts)

    def contact(self, origin):
        with self._lock:
            if self._observing and len(self._hosts) < 32:
                self._hosts[origin[1]] = None

    def open(self, url, *, body=None, timeout=(10, 18), headers=None, fixed=False,
             method=None, allow_http=False, origin_headers=None, source_origin=None):
        method = method or ('POST' if body is not None else 'GET')
        for _ in range(6):
            origin = endpoint(url, allow_http)
            if not origin:
                raise ValueError('This source requires a valid HTTPS address.')
            if origin[0] == 'https':
                allow_http = False
            outgoing = dict(headers or {})
            if origin[0] == 'https' and origin == source_origin and origin_headers:
                outgoing.update(origin_headers)
            self.contact(origin)
            # A fresh Session prevents cookies received on one request from following a redirect.
            response = self.transport(method, url, json=body, headers=outgoing, timeout=timeout,
                                      stream=True, allow_redirects=False)
            if response.status_code in REDIRECTS:
                location = response.headers.get('Location')
                response.close()
                if body is not None or fixed or not location:
                    raise ValueError('This request cannot follow a redirect.')
                url = urljoin(url, location)
                continue
            try:
                response.raise_for_status()
            except Exception:
                response.close()
                raise
            return response
        raise ValueError('Too many redirects.')


NETWORK = Network(lambda *args, **kwargs: requests.request(*args, **kwargs))
