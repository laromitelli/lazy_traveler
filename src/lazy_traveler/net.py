"""HTTP basics for the data jobs. The search's own client (limits, breaker) comes in M3."""

import httpx

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {"User-Agent": UA, "Accept": "application/json"}
WIZZ_HEADERS = {"Origin": "https://wizzair.com", "Referer": "https://wizzair.com/"}
HTML = {"Accept": "text/html"}


def async_client(transport: httpx.AsyncBaseTransport | None = None, timeout: float = 30) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=HEADERS, timeout=timeout, follow_redirects=True, transport=transport)


def sync_client(transport: httpx.BaseTransport | None = None, timeout: float = 30) -> httpx.Client:
    return httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True, transport=transport)
