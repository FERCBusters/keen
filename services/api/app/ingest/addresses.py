"""The addresses an outbound collection request may connect to.

One rule for every transport that reaches a configured source: built-in HTTP
collectors (``app.ingest.http``), custom API collectors
(``app.integrations.transport``) and IMAP (``app.ingest.imap_support``), which
runs in a subprocess, so this module imports only the standard library.

Some addresses are never a source's, whatever networks the deployment allows:
loopback, link-local, multicast, unspecified and reserved addresses, and
0.0.0.0/8, which names this host's own network and is a source address only.
An IPv6 address that carries an IPv4 address for a tunnel or translator to
deliver to (IPv4-mapped, 6to4 or Teredo) is judged by that address too.
Other addresses that are not global, such as private and shared address
space, are reached only within the allowed networks a transport names.
"""

import ipaddress
from collections.abc import Iterable

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_THIS_NETWORK = ipaddress.IPv4Network("0.0.0.0/8")

PROHIBITED = "prohibited"
PRIVATE = "private"


def _carried(ip: Address) -> list[Address]:
    """``ip`` and each IPv4 address it carries for delivery."""
    found: list[Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            found.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            found.append(ip.sixtofour)
        if ip.teredo is not None:
            found.extend(ip.teredo)
    return found


def prohibited(ip: Address) -> bool:
    """Whether no allowed network can admit ``ip``."""
    return any(
        address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
        or (isinstance(address, ipaddress.IPv4Address) and address in _THIS_NETWORK)
        for address in _carried(ip)
    )


def refusal(
    address: str | int, networks: Iterable[Network], *, empty_permits_private: bool
) -> str | None:
    """Why a request may not connect to ``address``, as ``getaddrinfo`` gives
    it: PROHIBITED, PRIVATE (not global and outside ``networks``), or None
    when it may.

    With ``empty_permits_private``, an empty ``networks`` admits every address
    that is not prohibited.
    """
    ip = ipaddress.ip_address(address)
    if prohibited(ip):
        return PROHIBITED
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    networks = list(networks)
    if ip.is_global or any(ip in network for network in networks):
        return None
    if empty_permits_private and not networks:
        return None
    return PRIVATE
