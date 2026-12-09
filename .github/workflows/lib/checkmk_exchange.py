"""Upload a Checkmk plugin's MKP to exchange.checkmk.com (D42).

The Exchange has no API for this, so the script speaks the site's own web
protocol: login with a TOTP second factor, new package, new version. It is
loaded from the workflow's own checkout, pinned to job.workflow_sha (D33),
so a caller never carries a copy.
"""

import base64
import hashlib
import hmac
import struct

# Icon labels and ids of the upload form (findings section 9).
ICONS = {
    "Servers": 1,
    "Notifications": 2,
    "Networking": 3,
    "Applications": 4,
    "SNMP": 5,
    "Cloud": 6,
    "Security": 7,
    "Logging": 8,
    "Databases": 9,
    "IOT": 10,
    "Storage": 11,
    "Windows": 12,
    "File Storage": 13,
    "Linux": 14,
    "API": 15,
    "Secrets": 16,
    "Dashboards": 17,
    "Users": 18,
    "Localization": 19,
    "Certificates": 20,
    "Firewall": 21,
    "Routers": 22,
    "Gauge": 23,
    "CPU": 24,
    "Power": 25,
}


class ExchangeError(Exception):
    """A failure the job reports; the message is printed after ::error::."""


def totp(secret, at):
    """The six-digit time-based one-time password of RFC 6238 (SHA-1, 30 s)."""
    cleaned = "".join(secret.split()).upper()
    cleaned += "=" * (-len(cleaned) % 8)
    try:
        key = base64.b32decode(cleaned)
    except ValueError:
        raise ExchangeError("CHECKMK_EXCHANGE_TOTP is not a base32 secret") from None
    digest = hmac.new(key, struct.pack(">Q", int(at) // 30), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 10**6:06d}"
