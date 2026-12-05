"""IP address -> country / city / coordinates, from the city database that ships with CTF (DB-IP Lite)."""
import ipaddress
from functools import lru_cache

_reader = None


def _db():
    global _reader
    if _reader is None:
        import maxminddb
        from flask import current_app
        try:
            import geoacumen_city
            default = geoacumen_city.db_path
        except Exception:  # noqa: BLE001
            default = None
        path = current_app.config.get("GEOIP_DATABASE_PATH") or default
        _reader = maxminddb.open_database(path) if path else False
    return _reader


def private(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback or a.is_link_local or a.is_reserved
    except ValueError:
        return True


@lru_cache(maxsize=20000)
def _lookup(ip):
    if not ip or private(ip):
        return None
    db = _db()
    if not db:
        return None
    try:
        r = db.get(ip) or {}
    except (ValueError, TypeError):
        return None
    country = (r.get("country") or {}).get("iso_code")
    if not country:
        return None
    loc = r.get("location") or {}
    subs = r.get("subdivisions") or [{}]
    return (country, ((r.get("city") or {}).get("names") or {}).get("en"),
            ((subs[0] or {}).get("names") or {}).get("en"), loc.get("latitude"), loc.get("longitude"))


def lookup(ip):
    """{'country': 'NG', 'city': 'Lagos', 'region': 'Lagos', 'lat': 6.4, 'lon': 3.4} or None (private/unknown)."""
    hit = _lookup((ip or "").strip())
    if hit is None:
        return None
    return {"country": hit[0], "city": hit[1], "region": hit[2], "lat": hit[3], "lon": hit[4]}
