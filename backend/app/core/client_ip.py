from ipaddress import ip_address, ip_network

from fastapi import Request

from app.core.config import settings


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    networks = [ip_network(entry.strip()) for entry in settings.TRUSTED_PROXIES.split(",")]

    def trusted(address):
        return any(address.version == network.version and address in network for network in networks)

    try:
        peer_address = ip_address(peer)
    except ValueError:
        return peer
    if not trusted(peer_address):
        return peer

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded is not None:
        last = peer
        for entry in reversed(forwarded.split(",")):
            try:
                address = ip_address(entry.strip())
            except ValueError:
                return last
            last = str(address)
            if not trusted(address):
                return last
        return last

    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        try:
            return str(ip_address(real_ip.strip()))
        except ValueError:
            pass
    return peer
