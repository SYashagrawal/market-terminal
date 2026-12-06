"""Same-origin check for state-changing requests (CSRF defence for Basic-auth sessions).
Browsers resend Basic credentials automatically, so a hostile page could POST to /api/positions/{id}/close.
Browsers always attach Origin (or at least Referer) on cross-site POSTs; non-browser clients (curl, CI) send neither and still need the password."""
from urllib.parse import urlparse
import os

UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}

def _host(url):
    try:
        return (urlparse(url).netloc or '').lower()
    except ValueError:
        return ''

def request_allowed(method, headers, host):
    """headers: mapping with lower-case keys. host: public host (X-Forwarded-Host or Host)."""
    if method.upper() not in UNSAFE:
        return True
    extra = {h.strip().lower() for h in os.getenv('ALLOWED_ORIGINS', '').split(',') if h.strip()}
    allowed = {(host or '').lower()} | extra
    origin = headers.get('origin')
    if origin is not None:
        return _host(origin) in allowed          # "null" origin -> '' -> rejected
    referer = headers.get('referer')
    if referer is not None:
        return _host(referer) in allowed
    return True
