"""Phase timing for a single Requests session, without process-wide socket hooks."""
from contextvars import ContextVar
from http.client import HTTPResponse
from ipaddress import ip_address
import socket
import sys
from time import monotonic
from urllib.parse import urlsplit

import requests
from urllib3 import connection, connectionpool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError
from urllib3.util.connection import allowed_gai_family


def origin(url):
    """Never put the returned key in a log. Paths may contain credentials."""
    try:
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return parsed.scheme, (parsed.hostname or "").rstrip(".").lower(), port
    except (ValueError, UnicodeError):
        return None


def ms(start):
    return round(max(0, monotonic() - start) * 1000, 2)


_current = ContextVar("kcpa_phase", default=None)


def _address(address):
    # Only public destination IPs may leave the process. Strip IPv6 zone IDs.
    ip = ip_address(address.split("%", 1)[0])
    return {"family": ip.version, "ip": str(ip) if ip.is_global and not ip.is_multicast else None}


def _direct_leg():
    data = _current.get()
    return None if data is None or data.get("redirects") else data


def _response_hook(response, **kwargs):
    data = _current.get()
    if data is not None and response.is_redirect:
        data["redirects"] = data.get("redirects", 0) + 1


class _Response(HTTPResponse):
    def begin(self):
        data = _direct_leg()
        if data is not None and self.headers is None:
            data["phase"] = "first_byte"
            start = monotonic()
            # The standard HTTPResponse owns this buffered reader. Peek consumes
            # no bytes and is subject to the same socket read timeout as readline.
            try:
                if self.fp.peek(1):
                    data["first_byte_ms"] = ms(start)
                    data["phase"] = "headers"
            finally:
                if data["phase"] == "first_byte":
                    data["first_byte_wait_ms"] = ms(start)
        super().begin()
        if data is not None:
            data["phase"] = "body"
            data["received_http"] = self.status


class _Connect:
    response_class = _Response

    def _new_conn(self):
        data = _direct_leg()
        if data is None:
            return super()._new_conn()
        data["phase"] = "dns"
        start = monotonic()
        try:
            rows = socket.getaddrinfo(self._dns_host, self.port, allowed_gai_family(),
                                      socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise NameResolutionError(self.host, self, exc) from exc
        finally:
            data["dns_ms"] = ms(start)
        data["answers"] = len(rows)
        data["tcp"] = []
        data["phase"] = "tcp"
        last = None
        for family, kind, proto, _, addr in rows:
            sock = None
            attempt = _address(addr[0])
            start = monotonic()
            try:
                sock = socket.socket(family, kind, proto)
                for opt in self.socket_options or ():
                    sock.setsockopt(*opt)
                sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(addr)
            except OSError as exc:
                if sock is not None:
                    sock.close()
                last = exc
                attempt["result"] = "timeout" if isinstance(exc, TimeoutError) else "error"
                attempt["errno"] = exc.errno
            else:
                attempt["result"] = "connected"
                sys.audit("http.client.connect", self, self.host, self.port)
                data["phase"] = "send"
                return sock
            finally:
                attempt["ms"] = ms(start)
                data["tcp"].append(attempt)
                data["tcp"] = data["tcp"][-8:]
        if isinstance(last, TimeoutError):
            raise ConnectTimeoutError("TCP connection timed out") from last
        raise NewConnectionError(self, "TCP connection failed") from last


class _HTTP(_Connect, connection.HTTPConnection):
    pass


class _HTTPS(_Connect, connection.HTTPSConnection):
    def _new_conn(self):
        sock = super()._new_conn()
        data = _direct_leg()
        if data is not None:
            data["phase"] = "tls"
            self._tls_started = monotonic()
        return sock

    def connect(self):
        data = _direct_leg()
        self._tls_started = None
        try:
            super().connect()  # urllib3 owns SNI, CA verification and hostname checks.
        finally:
            if data is not None and self._tls_started is not None:
                data["tls_ms"] = ms(self._tls_started)
        if data is not None:
            data["phase"] = "send"


class _HTTPPool(connectionpool.HTTPConnectionPool):
    ConnectionCls = _HTTP


class _HTTPSPool(connectionpool.HTTPSConnectionPool):
    ConnectionCls = _HTTPS


class _Adapter(requests.adapters.HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        # Do not mutate urllib3's shared pool_classes_by_scheme mapping.
        self.poolmanager.pool_classes_by_scheme = {"http": _HTTPPool, "https": _HTTPSPool}


def send(method, url, data, *, phases, **kwargs):
    if not phases:
        data["mode"] = "summary"
        return (requests.post if method == "POST" else requests.get)(url, **kwargs)
    # Follow standard Requests proxy, authentication, redirect and CA rules.
    # Proxy paths use the original adapter and are never labelled as direct TCP.
    if requests.utils.select_proxy(url, requests.utils.get_environ_proxies(url)):
        data["mode"] = "proxy_summary"
        return (requests.post if method == "POST" else requests.get)(url, **kwargs)
    with requests.Session() as session:
        data["mode"] = "direct"
        adapter = _Adapter()
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        session.hooks["response"].append(_response_hook)
        token = _current.set(data)
        try:
            return session.request(method, url, **kwargs)
        finally:
            _current.reset(token)
