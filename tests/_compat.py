"""Lets characterization tests import project modules where fastapi is not installed.
Under the real requirements.txt the genuine fastapi is used; the shim never replaces it."""
import sys, os, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import fastapi  # noqa
    SHIMMED = False
except ModuleNotFoundError:
    m = types.ModuleType('fastapi')
    class HTTPException(Exception):
        def __init__(self, status_code, detail=None, headers=None):
            super().__init__(detail); self.status_code = status_code; self.detail = detail
    m.HTTPException = HTTPException
    sys.modules['fastapi'] = m
    SHIMMED = True
