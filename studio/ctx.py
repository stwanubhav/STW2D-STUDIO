"""Request/thread user context and version counter for /api/sync polling."""
import collections
import contextlib
import contextvars

from . import config

_uid = contextvars.ContextVar("stw_uid", default=config.LOCAL_USER)
_ver = collections.defaultdict(int)


def uid() -> str:
    return _uid.get() or config.LOCAL_USER


def uid_or_none():
    return _uid.get()


@contextlib.contextmanager
def as_user(u: str):
    token = _uid.set(u or config.LOCAL_USER)
    try:
        yield
    finally:
        _uid.reset(token)


def bind(fn):
    u = uid()

    def run(*a, **k):
        with as_user(u):
            return fn(*a, **k)

    return run


def bump(u: str = None):
    _ver[u or uid()] += 1


def version(u: str = None) -> int:
    return _ver[u or uid()]
