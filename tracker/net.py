"""Network helpers."""

from __future__ import annotations

import socket

_original_getaddrinfo = socket.getaddrinfo


def prefer_ipv4() -> None:
    """Try IPv4 addresses before IPv6 ones.

    Some home networks announce IPv6 but cannot reach every IPv6 host; Python
    then waits for a timeout on each IPv6 address before falling back to IPv4,
    which made every Notion request take 30+ seconds.
    """

    def getaddrinfo(*args, **kwargs):
        infos = _original_getaddrinfo(*args, **kwargs)
        return sorted(infos, key=lambda i: i[0] != socket.AF_INET)

    socket.getaddrinfo = getaddrinfo
