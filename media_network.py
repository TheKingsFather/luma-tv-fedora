"""Serve mpv through a private loopback URL so provider headers stay at their origin."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import secrets
import threading
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import requests

from network import NETWORK, endpoint

MANIFEST_LIMIT = 4 * 1024 * 1024
HEADER = re.compile(r'[a-zA-Z0-9_-]{1,80}')
URI = re.compile(r'(?<![\w-])(?:[A-Z0-9-]*URI)="([^"]+)"')
RANGE = re.compile(r'bytes=(?:\d+-\d*|-\d+)')
RESERVED = {'host', 'connection', 'content-length', 'transfer-encoding', 'te', 'trailer', 'upgrade',
            'expect', 'accept-encoding', 'range', 'forwarded', 'via', 'user-agent'}


def provider_headers(stream):
    hints = stream.get('behaviorHints') or {}
    headers = (hints.get('proxyHeaders') or {}).get('request') or {}
    if not isinstance(headers, dict):
        return {}
    return {name: value for name, value in headers.items()
            if HEADER.fullmatch(name) and isinstance(value, str)
            and name.lower() not in RESERVED and not name.lower().startswith(('proxy-', 'x-forwarded-'))
            and all(c == '\t' or ' ' <= c <= '~' for c in value)}


class MediaRelay:
    def __init__(self, stream, allow_http=False, network=NETWORK):
        address = stream['url']
        self.origin = endpoint(address, allow_http)
        if self.origin is None:
            raise ValueError('This source requires HTTPS.')
        self.allow_http = self.origin[0] == 'http'
        self.network = network
        self.headers = provider_headers(stream)
        self.secret = secrets.token_urlsafe(24)
        self._routes = {}
        self._prefixes = {}
        self._lock = threading.Lock()
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                relay.serve(self)

            def do_HEAD(self):
                relay.serve(self)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.base = f'http://127.0.0.1:{self.server.server_port}/{self.secret}/'
        self.url = self.route(address, self.allow_http)
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        self.worker.start()

    def route(self, address, allow_http):
        if endpoint(address, allow_http) is None:
            # The blocked route fails on demand, which allows other playlist variants to play.
            return self.base + 'blocked'
        parts = urlsplit(address)
        root = urlunsplit((parts.scheme, parts.netloc, '/', '', ''))
        key = root, allow_http
        with self._lock:
            if key not in self._prefixes:
                token = secrets.token_urlsafe(16)
                self._prefixes[key] = token
                self._routes[token] = key
            token = self._prefixes[key]
        return self.base + token + '/' + parts.path.lstrip('/') + (('?' + parts.query) if parts.query else '')

    def playlist(self, payload, address, allow_http):
        lines = []
        for line in payload.decode('utf-8-sig').splitlines():
            if line and not line.startswith('#'):
                line = self.route(urljoin(address, line.strip()), allow_http)
            elif line.startswith('#EXT'):
                # Attributes may include keys, alternate tracks, partial segments and init maps.
                line = URI.sub(lambda match: match[0][:match.start(1)-match.start()] + self.route(urljoin(address, match[1]), allow_http) + '"', line)
            lines.append(line)
        return ('\n'.join(lines) + '\n').encode()

    def dash(self, payload, address, allow_http):
        root = ElementTree.fromstring(payload)
        ns = '{' + root.tag.split('}')[0][1:] + '}' if root.tag.startswith('{') else ''

        def visit(element, base):
            bases = [child for child in element if child.tag == ns + 'BaseURL']
            effective = urljoin(base, (bases[0].text or '').strip()) if bases else base
            for child in bases:
                child.text = self.route(urljoin(base, (child.text or '').strip()), allow_http)
            for name, value in element.attrib.items():
                if name.split('}')[-1] in ('media', 'initialization', 'index', 'sourceURL', 'href'):
                    element.set(name, self.route(urljoin(effective, value), allow_http))
            if element.tag in {ns + name for name in ('Location', 'PatchLocation')} and element.text:
                element.text = self.route(urljoin(base, element.text.strip()), allow_http)
            for child in element:
                if child not in bases:
                    visit(child, effective)

        visit(root, address)
        if not any(child.tag == ns + 'BaseURL' for child in root):
            child = ElementTree.Element(ns + 'BaseURL')
            child.text = self.route(urljoin(address, '.'), allow_http)
            root.insert(0, child)
        return ElementTree.tostring(root, encoding='utf-8', xml_declaration=True)

    def serve(self, handler):
        supplied = urlsplit(handler.path)
        path = supplied.path.split('/', 3)
        if len(path) != 4 or not secrets.compare_digest(path[1], self.secret):
            handler.send_error(404)
            return
        with self._lock:
            entry = self._routes.get(path[2])
        if entry is None:
            handler.send_error(404)
            return
        root, allow_http = entry
        # The request path cannot override the registered upstream authority.
        address = root + quote(path[3], safe="/%:@!$&'()+,;=-._~") + (('?' + supplied.query) if supplied.query else '')
        headers = {'User-Agent': 'LumaTV Desktop', 'Accept-Encoding': 'identity'}
        byte_range = handler.headers.get('Range', '')
        if RANGE.fullmatch(byte_range):
            headers['Range'] = byte_range
        try:
            response = self.network.open(address, method=handler.command, headers=headers, allow_http=allow_http,
                                         source_origin=self.origin, origin_headers=self.headers)
        except (requests.RequestException, ValueError, OSError):
            handler.send_error(502, 'The source could not be opened')
            return
        try:
            with response:
                self.respond(handler, response, allow_http)
        except (OSError, requests.RequestException, ValueError, ElementTree.ParseError):
            # An interrupted stream has already sent its response headers.
            handler.close_connection = True

    def respond(self, handler, response, allow_http):
        content_type = response.headers.get('Content-Type', 'application/octet-stream')
        address = response.url
        suffix = urlsplit(address).path.lower()
        chunks = response.iter_content(64 * 1024)
        first = next(chunks, b'') if handler.command == 'GET' else b''
        hls = 'mpegurl' in content_type.lower() or suffix.endswith('.m3u8') or first.lstrip(b'\xef\xbb\xbf \r\n').startswith(b'#EXTM3U')
        dash = 'dash+xml' in content_type.lower() or suffix.endswith('.mpd') or b'<MPD ' in first[:2048]
        if (hls or dash) and handler.command == 'GET':
            payload = bytearray(first)
            for chunk in chunks:
                payload.extend(chunk)
                if len(payload) > MANIFEST_LIMIT:
                    handler.send_error(502, 'The playlist is too large')
                    return
            allow_http = allow_http and urlsplit(address).scheme == 'http'
            result = self.playlist(payload, address, allow_http) if hls else self.dash(payload, address, allow_http)
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/vnd.apple.mpegurl' if hls else 'application/dash+xml')
            handler.send_header('Content-Length', str(len(result)))
            handler.end_headers()
            handler.wfile.write(result)
            return
        handler.send_response(response.status_code)
        handler.send_header('Content-Type', content_type)
        for name in ('Content-Range', 'Accept-Ranges', 'Content-Length'):
            if name in response.headers and (name != 'Content-Length' or response.headers.get('Content-Encoding', 'identity') == 'identity'):
                handler.send_header(name, response.headers[name])
        handler.end_headers()
        if first:
            handler.wfile.write(first)
        for chunk in chunks:
            handler.wfile.write(chunk)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
