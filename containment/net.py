"""Shared HTTPS setup."""
import os
import ssl
import urllib.request


def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or certifi.where())
    except ImportError:
        return ssl.create_default_context()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def opener(redirects: bool = True) -> urllib.request.OpenerDirector:
    """Requests that carry an API key don't follow redirects, so the key can't
    be passed on to another host."""
    h = [urllib.request.HTTPSHandler(context=ssl_context())]
    if not redirects:
        h.append(_NoRedirect())
    return urllib.request.build_opener(*h)
