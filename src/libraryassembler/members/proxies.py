"""Trusted proxies and the client address (spec 4.1 and section 8, #87).

A household's library usually sits behind a reverse proxy, so the address a request arrives from is the proxy's, and
the client's own address is in the ``X-Forwarded-For`` header. Anybody can write that header, so it counts only when
the request really comes from a proxy the household listed in ``config.toml``. From any other address the connecting
address is used and the header is ignored.

Where the header counts, it is read from the right: each proxy adds the address it was contacted from, so the
entries a trusted proxy wrote are the rightmost ones, and the first address from the right that is not itself a
trusted proxy is the client. Anything to the left of it was supplied by the client and is never believed.
"""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse(entries: Iterable[str]) -> tuple[Network, ...]:
    """The proxies listed in the configuration, as networks. An entry is an address or a range such as 10.0.0.0/24.

    Raises ``ValueError`` naming the entry that is neither, because the library refuses to start on a bad setting
    (ADR 0006).
    """
    networks = []
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(str(entry).strip(), strict=False))
        except ValueError:
            raise ValueError(f"trusted_proxies has {entry!r}, which is not an IP address or a range like "
                             "10.0.0.0/24") from None
    return tuple(networks)


_HEADER_NAME = re.compile(r"[A-Za-z0-9]+(-[A-Za-z0-9]+)*")


def check_header_name(name: str) -> str:
    """The header a proxy sends the signed-in username in, or ``ValueError`` if the setting is not a header name."""
    if not _HEADER_NAME.fullmatch(name or ""):
        raise ValueError(f"proxy_header {name!r} is not an HTTP header name such as Remote-User")
    return name


def username_from_header(value: str | None) -> str | None:
    """The username a proxy sent. Servers hand a header over as Latin-1, so UTF-8 bytes are put back together."""
    if value is None or not value.strip():
        return None
    try:
        value = value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return value.strip()


def _address(text: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        address = ipaddress.ip_address((text or "").strip())
    except ValueError:
        return None
    return address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped else address


def _trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address, proxies: Iterable[Network]) -> bool:
    return any(address.version == network.version and address in network for network in proxies)


def is_trusted(remote_addr: str | None, proxies: Iterable[Network]) -> bool:
    """Whether the connecting address is one of the listed proxies."""
    address = _address(remote_addr)
    return address is not None and _trusted(address, proxies)


def client_address(remote_addr: str | None, forwarded_for: str | None, proxies: Iterable[Network]) -> str:
    """The address of the client: the connecting address, or the forwarded one when a listed proxy forwarded it."""
    proxies = tuple(proxies)
    connecting = _address(remote_addr)
    if connecting is None:
        return (remote_addr or "unknown").strip() or "unknown"
    if not forwarded_for or not _trusted(connecting, proxies):
        return str(connecting)
    for part in reversed(forwarded_for.split(",")):
        candidate = _address(part)
        if candidate is None:
            return str(connecting)  # garbage in the chain: believe none of it
        if not _trusted(candidate, proxies):
            return str(candidate)
    return str(connecting)  # every entry was a proxy: nobody beyond them is named


__all__ = ["Network", "check_header_name", "client_address", "is_trusted", "parse", "username_from_header"]
