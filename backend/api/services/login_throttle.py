"""Failed-login throttle for `POST /auth/login`.

The only limit on login was the global 120 per minute per IP, so one client could try passwords for
any account at that rate, and its failures got the API's own egress IP throttled by Supabase, which
blocked every login. Failed attempts are now counted over a 15-minute window per client IP (a spray
across accounts) and per account from that IP (guessing one password). The account count is keyed by
IP on purpose: counted per email alone, anyone could lock any account, including the one-click demo
account whose email ships in the public bundle, with five wrong passwords. Only a wrong password
counts (see routers/auth.py). Fails open if Redis is unreachable, like the global limiter: a cache
outage must not lock everyone out.
"""

import hashlib

import structlog

log = structlog.get_logger(__name__)

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_IP = 20
MAX_FAILURES_PER_ACCOUNT = 5  # per account, from one IP


def _keys(ip: str, email: str) -> tuple[str, str]:
    # The email is hashed so the key space never holds an address in clear text.
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]
    return f"kairos:login_fail:ip:{ip}", f"kairos:login_fail:account:{digest}:ip:{ip}"


async def reserve(redis, ip: str, email: str) -> bool:
    """Count this attempt before Supabase is asked, then compare: True when it is over a limit.

    Checking first and counting after the Supabase call let a parallel burst pass the check
    together, so one burst got up to the global per-IP rate in guesses against one account.
    An attempt that turns out not to be a wrong password gives its count back (`release`).
    """
    counts = []
    try:
        for key in _keys(ip, email):
            counts.append(await redis.incr(key))
            # Every time, not only on the first count: an expiry lost after the first INCR would
            # otherwise leave a counter that never resets. NX keeps the window from sliding.
            await redis.expire(key, WINDOW_SECONDS, nx=True)
    except Exception as exc:  # noqa: BLE001 — fail open
        log.warning("login_throttle.redis_unavailable", error=str(exc))
        return False
    return counts[0] > MAX_FAILURES_PER_IP or counts[1] > MAX_FAILURES_PER_ACCOUNT


async def _give_back(redis, key: str) -> None:
    # A counter that expired after this attempt was reserved comes back from DECR at -1 with no
    # expiry, which would hand out an extra guess for good: floor it at 0 and give it a window.
    if await redis.decr(key) < 0:
        await redis.incr(key)
    await redis.expire(key, WINDOW_SECONDS, nx=True)


async def release(redis, ip: str, email: str) -> None:
    """Give back a reserved attempt that was not a wrong password (an outage, Supabase's own 429)."""
    try:
        for key in _keys(ip, email):
            await _give_back(redis, key)
    except Exception as exc:  # noqa: BLE001 — fail open
        log.warning("login_throttle.redis_unavailable", error=str(exc))


async def clear_account(redis, ip: str, email: str) -> None:
    """A successful sign-in clears this account's count from this IP and gives back its own reserved
    IP attempt (the IP's earlier failures stay: one success must not reset a spray)."""
    ip_key, email_key = _keys(ip, email)
    try:
        await redis.delete(email_key)
        await _give_back(redis, ip_key)
    except Exception as exc:  # noqa: BLE001 — fail open
        log.warning("login_throttle.redis_unavailable", error=str(exc))
