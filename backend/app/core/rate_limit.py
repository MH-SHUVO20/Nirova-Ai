"""Shared SlowAPI rate limiter instance.

SlowAPI decorators need a single limiter configured on the FastAPI app state and
middleware added in app.main.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address


def _proxy_aware_remote_address(request):
    """Prefer X-Forwarded-For so limits stay per-user behind proxies
    (Cloud Run, Render, nginx). Without this, every visitor shares the
    proxy's IP and trips the limits collectively."""
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return get_remote_address(request)


limiter = Limiter(key_func=_proxy_aware_remote_address)
