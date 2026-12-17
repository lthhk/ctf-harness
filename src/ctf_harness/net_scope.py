"""Which hosts a run may talk to.

One rule, used by both the policy check and the tool that sends the request, so
the two can never disagree. A target is either an exact host or a CIDR block;
the scheme stays http/https, because a file or gopher URL is not a web target.
"""
from __future__ import annotations

import ipaddress
import urllib.parse


def _as_network(target: str):
    """An allow-target entry as (host, network-or-None).

    `203.0.113.0/24` is a block; `http://203.0.113.42:32982` is a host and the
    `/24` in a URL would be a path, so the two are told apart before any scheme
    is added.
    """
    text = str(target or "").strip()
    if not text:
        return "", None
    if "://" not in text:
        try:
            return text.split("/", 1)[0], ipaddress.ip_network(text, strict=False)
        except ValueError:
            return text.split("/", 1)[0], None
    host = urllib.parse.urlsplit(text).hostname or ""
    if not host:
        return "", None
    try:
        return host, ipaddress.ip_network(host, strict=False)
    except ValueError:
        return host, None


def target_allowed(url: str, allow_targets: list[str]) -> bool:
    """Whether `url` names a host inside the run's authorised scope."""
    parsed = urllib.parse.urlsplit(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    for target in allow_targets or []:
        allowed_host, network = _as_network(str(target))
        if not allowed_host:
            continue
        if network is not None:
            # A CIDR entry authorises every address in it; a name never matches.
            if address is not None and address in network:
                return True
            continue
        if host == allowed_host.lower():
            return True
    return False


def host_allowed(host: str, allow_targets: list[str]) -> bool:
    """Whether a bare host name is inside the run's authorised scope.

    `target_allowed` insists on an http/https URL, which is right for the web
    tools and wrong for `ssh.exec`, that names its target with a host.
    """
    name = str(host or "").strip().lower()
    if not name:
        return False
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        address = None
    for target in allow_targets or []:
        allowed_host, network = _as_network(str(target))
        if not allowed_host:
            continue
        if network is not None:
            if address is not None and address in network:
                return True
            continue
        if name == allowed_host.lower():
            return True
    return False


def subnet_of(target: str) -> str:
    """The /24 an entry belongs to, for a catalog that only knows the entry host."""
    text = target if "://" in target else f"http://{target}"
    host = urllib.parse.urlsplit(text).hostname or ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return ""
    if address.version != 4:
        return ""
    return str(ipaddress.ip_network(f"{host}/24", strict=False))
