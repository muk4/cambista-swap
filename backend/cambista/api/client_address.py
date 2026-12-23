from ipaddress import IPv6Address, IPv6Network, ip_address
from typing import TYPE_CHECKING

from starlette.datastructures import Headers

if TYPE_CHECKING:
    from starlette.types import Scope


class ClientAddress:
    def __init__(self, proxy_header: str, ipv6_prefix_bits: int) -> None:
        self._proxy_header = proxy_header
        self._ipv6_prefix_bits = ipv6_prefix_bits

    def of(self, scope: Scope) -> str:
        sender = scope["client"][0] if scope.get("client") else ""

        for given in (*Headers(scope=scope).getlist(self._proxy_header)[-1:], sender):
            try:
                return self._counted_as(given)
            except ValueError:
                continue

        return sender

    def _counted_as(self, given: str) -> str:
        address = ip_address(given)

        if not isinstance(address, IPv6Address):
            return str(address)

        if address.ipv4_mapped:
            return str(address.ipv4_mapped)

        return str(IPv6Network((int(address), self._ipv6_prefix_bits), strict=False))
