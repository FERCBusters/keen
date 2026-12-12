"""Every transport to a configured source admits addresses by one rule.

Built-in HTTP collectors, custom API collectors and IMAP each resolve a
source's name and check every address before connecting. The addresses no
allowed network admits, and the private networks each transport reaches, are
decided in ``app.ingest.addresses`` alone, so the three cannot drift apart.
"""

import ast
import ipaddress
import socket
import textwrap

import pytest
from app.core.config import settings
from app.ingest import addresses, http
from app.ingest.imap_support import transport as imap
from app.integrations import transport as custom

from tests.source_tree import API, name_in

APP = API / "app"
EVERYWHERE = "0.0.0.0/0,::/0"

# Addresses no allowed network admits, with what makes each so.
PROHIBITED = [
    "127.0.0.1",  # loopback
    "::1",
    "::ffff:127.0.0.1",  # IPv4-mapped loopback
    "169.254.169.254",  # link-local: instance metadata
    "fe80::1",
    "224.0.0.1",  # multicast
    "0.0.0.0",  # unspecified
    "::",
    "240.0.0.1",  # reserved
    "0.0.0.1",  # this network: a source address only
    "0.255.255.255",
    "::ffff:0.0.0.1",
    "2002:7f00:1::",  # 6to4 carrying 127.0.0.1
    "2002:a9fe:a9fe::",  # 6to4 carrying 169.254.169.254
    "2001:0:4136:e378:8000:63bf:80ff:fffe",  # Teredo carrying 127.0.0.1
    "64:ff9b::7f00:1",  # NAT64 (reserved space)
]
# Addresses that are not global: reached only within allowed networks.
PRIVATE = ["10.1.2.3", "::ffff:10.1.2.3", "100.64.0.1", "192.168.0.1", "fc00::1"]
PUBLIC = ["8.8.8.8", "2001:4860:4860::8888", "::ffff:8.8.8.8"]


@pytest.mark.parametrize("address", PROHIBITED)
def test_no_allowed_network_admits_a_prohibited_address(address):
    for permissive in (True, False):
        for networks in ([], [ipaddress.ip_network("0.0.0.0/0")]):
            assert (
                addresses.refusal(address, networks, empty_permits_private=permissive)
                == addresses.PROHIBITED
            )


@pytest.mark.parametrize("address", PRIVATE)
def test_private_addresses_are_reached_within_allowed_networks(address):
    inside = [ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("::/0")]
    inside.append(ipaddress.ip_network(ipaddress.ip_address(address)))
    other = [ipaddress.ip_network("203.0.113.0/24")]
    assert addresses.refusal(address, inside, empty_permits_private=False) is None
    assert (
        addresses.refusal(address, other, empty_permits_private=True)
        == addresses.PRIVATE
    )
    assert addresses.refusal(address, [], empty_permits_private=True) is None
    assert (
        addresses.refusal(address, [], empty_permits_private=False) == addresses.PRIVATE
    )


@pytest.mark.parametrize("address", PUBLIC)
def test_global_addresses_need_no_allowed_network(address):
    other = [ipaddress.ip_network("10.0.0.0/8")]
    for permissive in (True, False):
        for networks in ([], other):
            assert (
                addresses.refusal(address, networks, empty_permits_private=permissive)
                is None
            )


def _resolve_to(monkeypatch, module, address):
    monkeypatch.setattr(
        module.socket,
        "getaddrinfo",
        lambda *a, **k: [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (address, 443),
            )
        ],
    )


@pytest.mark.parametrize("address", PROHIBITED)
def test_every_transport_refuses_a_prohibited_address_whatever_it_allows(
    monkeypatch, address
):
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", EVERYWHERE)
    _resolve_to(monkeypatch, http, address)
    with pytest.raises(
        ValueError, match="^Ingestion destination address is prohibited$"
    ):
        http.destination("https://source.example/feed")

    _resolve_to(monkeypatch, imap, address)
    with pytest.raises(ValueError, match="^Prohibited IMAP destination$"):
        imap.addresses("mail.example", 993, EVERYWHERE)

    monkeypatch.setenv("KEEN_INTEGRATION_ALLOWED_HOSTS", "source.example")
    monkeypatch.setenv("KEEN_INTEGRATION_PRIVATE_CIDRS", EVERYWHERE)
    _resolve_to(monkeypatch, custom, address)
    with pytest.raises(ValueError, match="^Destination address is prohibited$"):
        custom.destination("https://source.example/api")


def test_each_transport_keeps_its_own_private_network_default(monkeypatch):
    # Built-in collectors reach private networks while no allowed network is
    # set; IMAP and custom API collectors need one named.
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    monkeypatch.setenv("KEEN_INTEGRATION_ALLOWED_HOSTS", "source.example")
    monkeypatch.delenv("KEEN_INTEGRATION_PRIVATE_CIDRS", raising=False)
    for module in (http, imap, custom):
        _resolve_to(monkeypatch, module, "100.64.0.1")
    assert http.destination("https://source.example/feed") == ["100.64.0.1"]
    with pytest.raises(ValueError, match="^Private IMAP destination requires"):
        imap.addresses("mail.example", 993, "")
    with pytest.raises(ValueError, match="^Private destination requires"):
        custom.destination("https://source.example/api")
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "10.0.0.0/8")
    with pytest.raises(ValueError, match="^Ingestion destination is outside"):
        http.destination("https://source.example/feed")


# Attributes of an address that classify it for an outbound request.
CLASSES = {
    "is_global",
    "is_link_local",
    "is_loopback",
    "is_multicast",
    "is_private",
    "is_reserved",
    "is_unspecified",
}


def address_class_checks(root):
    """Each place under ``root``, outside ingest/addresses.py, that reads an
    address's class."""
    found = []
    for path in sorted(root.rglob("*.py")):
        where = name_in(path, root).as_posix()
        if where == "ingest/addresses.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and node.attr in CLASSES:
                found.append(f"{where}:{node.lineno}: {node.attr}")
    return found


def test_outbound_addresses_are_classified_in_one_place():
    assert address_class_checks(APP) == []


def test_the_check_finds_a_hand_rolled_address_rule(tmp_path):
    (tmp_path / "ingest").mkdir()
    (tmp_path / "ingest/addresses.py").write_text("ip.is_loopback\n")
    (tmp_path / "collector.py").write_text(
        textwrap.dedent(
            """
            import ipaddress

            def allowed(value):
                ip = ipaddress.ip_address(value)
                return not (ip.is_loopback or ip.is_link_local) and ip.is_global
            """
        )
    )
    assert sorted(address_class_checks(tmp_path)) == [
        "collector.py:6: is_global",
        "collector.py:6: is_link_local",
        "collector.py:6: is_loopback",
    ]
