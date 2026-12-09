"""Upload a Checkmk plugin's MKP to exchange.checkmk.com (D42).

The Exchange has no API for this, so the script speaks the site's own web
protocol: login with a TOTP second factor, new package, new version. It is
loaded from the workflow's own checkout, pinned to job.workflow_sha (D33),
so a caller never carries a copy.
"""

import argparse
import base64
import hashlib
import hmac
import html
import http.client
import http.cookiejar
import json
import os
import pathlib
import re
import secrets
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "repo-infra ri-publish-checkmk-exchange"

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
    if not cleaned:
        raise ExchangeError("CHECKMK_EXCHANGE_TOTP is empty")
    cleaned += "=" * (-len(cleaned) % 8)
    try:
        key = base64.b32decode(cleaned)
    except ValueError:
        raise ExchangeError("CHECKMK_EXCHANGE_TOTP is not a base32 secret") from None
    digest = hmac.new(key, struct.pack(">Q", int(at) // 30), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 10**6:06d}"


# How often the two-factor login is tried before the job gives up. All
# repositories share one account, so a "release all" can reuse a code or
# meet the site's throttle; each try waits for the next 30 s window.
ATTEMPTS = 5

DATA_PAGE = re.compile(r'data-page="([^"]*)"')


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """The 302 of a post is followed by hand, with the Inertia headers."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Exchange:
    """A logged-in session on the Exchange, spoken the way its frontend does.

    remember is the CHECKMK_EXCHANGE_REMEMBER secret, <name>=<value> of the
    remember_web_* cookie. clock and sleep are time.time and time.sleep,
    replaced in the tests.
    """

    def __init__(self, base, remember, *, clock=time.time, sleep=time.sleep):
        name, eq, value = remember.strip().partition("=")
        if not eq or not name or not value:
            raise ExchangeError(
                "CHECKMK_EXCHANGE_REMEMBER is not a cookie written as <name>=<value>"
            )
        self.base = base.rstrip("/")
        self.clock = clock
        self.sleep = sleep
        self.version = None
        parts = urllib.parse.urlsplit(self.base)
        self.jar = http.cookiejar.CookieJar()
        self.jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=parts.hostname,
                domain_specified=False,
                domain_initial_dot=False,
                path="/",
                path_specified=True,
                secure=parts.scheme == "https",
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": None},
            )
        )
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), _NoRedirects
        )

    # The protocol.

    def _send(self, method, url, headers, body=None):
        """One request; returns status, headers and body, whatever the status."""
        path = urllib.parse.urlsplit(url).path
        headers = {"User-Agent": USER_AGENT, **headers}
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=60) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers, error.read()
        except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
            reason = getattr(error, "reason", error)
            raise ExchangeError(f"{method} {path} failed: {reason}") from None

    def _url(self, location):
        return urllib.parse.urljoin(self.base + "/", location)

    def _xsrf(self):
        for cookie in self.jar:
            if cookie.name == "XSRF-TOKEN":
                return urllib.parse.unquote(cookie.value)
        return ""

    def _visit(self, location):
        """A plain GET, as a browser loads a page: follows redirects and
        reads the Inertia page, and with it the asset version, from the HTML."""
        url = self._url(location)
        for _ in range(ATTEMPTS):
            status, headers, body = self._send(
                "GET", url, {"Accept": "text/html, application/xhtml+xml"}
            )
            if status in (301, 302, 303):
                url = self._url(headers.get("Location", "/"))
                continue
            path = urllib.parse.urlsplit(url).path
            if status != 200:
                raise ExchangeError(f"GET {path} answered {status}")
            match = DATA_PAGE.search(body.decode("utf-8", "replace"))
            if not match:
                raise ExchangeError(f"GET {path} answered {status} without an Inertia page")
            try:
                page = json.loads(html.unescape(match.group(1)))
            except ValueError:
                page = None
            page = self._page(page, "GET", path, status)
            self.version = page.get("version")
            return page
        raise ExchangeError(f"GET {location} redirected more than {ATTEMPTS} times")

    @staticmethod
    def _page(page, method, path, status):
        if not isinstance(page, dict) or not isinstance(page.get("props"), dict):
            raise ExchangeError(f"{method} {path} answered {status} without an Inertia page")
        return page

    def _inertia_once(self, method, url, body, content_type):
        """One XHR of the frontend. Inertia answers a GET with 409 when the
        site was deployed since the last page: read the new asset version and
        send the GET once more. A post is never checked, so never repeated."""
        answer = self._send(method, url, self._inertia_headers(content_type), body)
        status, headers, _ = answer
        if status != 409 or method != "GET":
            return answer
        self._visit(headers.get("X-Inertia-Location") or url)
        return self._send(method, url, self._inertia_headers(content_type), body)

    def _inertia_headers(self, content_type):
        headers = {
            "Accept": "text/html, application/xhtml+xml",
            "X-Requested-With": "XMLHttpRequest",
            "X-Inertia": "true",
            "X-Inertia-Version": self.version or "",
            "X-XSRF-TOKEN": self._xsrf(),
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _inertia(self, method, location, *, body=None, content_type=None, accept=(200,)):
        """An XHR and the GETs of the redirects that follow it.

        Returns the final status and the Inertia page; None for a status in
        accept that carries no page (429)."""
        url = self._url(location)
        for _ in range(ATTEMPTS):
            status, headers, data = self._inertia_once(method, url, body, content_type)
            path = urllib.parse.urlsplit(url).path
            if status in (301, 302, 303):
                method, body, content_type = "GET", None, None
                url = self._url(headers.get("Location", "/"))
                continue
            if status not in accept:
                raise ExchangeError(f"{method} {path} answered {status}")
            if status == 429:
                return status, None
            try:
                page = json.loads(data)
            except ValueError:
                raise ExchangeError(
                    f"{method} {path} answered {status} without an Inertia page"
                ) from None
            return status, self._page(page, method, path, status)
        raise ExchangeError(f"{method} {location} redirected more than {ATTEMPTS} times")

    # What the job does.

    def login(self, totp_secret):
        """Restore the login from the remember cookie and answer the
        two-factor prompt, waiting for a fresh code when one is refused."""
        page = self._visit("/")
        refused = throttled = 0
        while True:
            where = urllib.parse.urlsplit(page.get("url", "")).path
            if where == "/login":
                raise ExchangeError(
                    "the remember cookie in CHECKMK_EXCHANGE_REMEMBER no longer logs in; "
                    "log in on exchange.checkmk.com with Remember me and store the new "
                    "cookie in CHECKMK_EXCHANGE_REMEMBER"
                )
            if where != "/two-factor":
                return
            if refused + throttled == ATTEMPTS:
                raise ExchangeError(self._gave_up(refused, throttled))
            if refused + throttled:
                self.sleep(30 - self.clock() % 30)
            status, answer = self._inertia(
                "POST",
                "/two-factor/challenge",
                body=json.dumps({"code": totp(totp_secret, self.clock())}).encode(),
                content_type="application/json",
                accept=(200, 429),
            )
            if status == 429:
                throttled += 1
                continue
            page = answer
            if urllib.parse.urlsplit(page.get("url", "")).path == "/two-factor":
                refused += 1

    @staticmethod
    def _gave_up(refused, throttled):
        if refused == ATTEMPTS:
            return (
                f"the Exchange refused {ATTEMPTS} codes from CHECKMK_EXCHANGE_TOTP in a row, "
                "each in its own 30 s window; the secret may be wrong"
            )
        if throttled == ATTEMPTS:
            return (
                f"the Exchange answered 429 (too many requests) to {ATTEMPTS} two-factor "
                "logins in a row; run the job again later"
            )
        return (
            f"the two-factor login failed {ATTEMPTS} times: {refused} codes refused, "
            f"{throttled} answers 429 (too many requests)"
        )

    def package(self, slug):
        """props.pack of the package page as its owner sees it, pending
        versions included; None when the Exchange has no such package."""
        status, page = self._inertia("GET", "/p/" + urllib.parse.quote(slug), accept=(200, 404))
        if status == 404:
            if page.get("component") == "error":
                return None
            raise ExchangeError(f"GET /p/{slug} answered 404")
        return self._pack(page, f"GET /p/{slug}")

    def add_version(self, package_id, mkp):
        """Upload mkp as a new version of the package; props.pack of the answer."""
        fields = {"package_id": str(package_id), "description": "", "icon": ""}
        return self._upload("/packages/versions/new", fields, mkp)

    def create_package(self, mkp, description, icon):
        """Upload mkp as a new package with its Markdown text and icon id."""
        fields = {"package_id": "", "description": description, "icon": str(icon)}
        return self._upload("/packages/new", fields, mkp)

    def _upload(self, location, fields, mkp):
        boundary = "----repo-infra-" + secrets.token_hex(16)
        body = bytearray()
        # The order of the frontend's form object.
        for name in ("package_id", "description", "mkp", "icon"):
            body += f"--{boundary}\r\n".encode()
            if name == "mkp":
                body += (
                    f'Content-Disposition: form-data; name="mkp"; filename="{mkp.name}"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode()
                body += mkp.read_bytes()
            else:
                body += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
                body += fields[name].encode("utf-8")
            body += b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        _, page = self._inertia(
            "POST",
            location,
            body=bytes(body),
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        errors = page["props"].get("errors")
        if errors:
            listed = "; ".join(
                f"{key}: {' '.join(value) if isinstance(value, list) else value}"
                for key, value in errors.items()
            )
            raise ExchangeError(f"the Exchange refused the upload: {listed}")
        return self._pack(page, f"POST {location}")

    @staticmethod
    def _pack(page, request):
        pack = page["props"].get("pack")
        if not isinstance(pack, dict):
            raise ExchangeError(f"{request} answered without a package")
        return pack


DEFAULT_URL = "https://exchange.checkmk.com"
ICON_KEY = "checkmk_exchange_icon"
VERSION_STATUS = {0: "awaiting review"}


def _icon_error(reason):
    labels = ", ".join(ICONS)
    return ExchangeError(
        f'{reason}; set "{ICON_KEY}" in .github/repo-infra.json to one of: {labels}'
    )


def _icon_of(config_path):
    """The icon id named by the config file, for a package the Exchange lacks."""
    config = {}
    if config_path.is_file():
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except ValueError:
            raise ExchangeError(f"{config_path} is not valid JSON") from None
    label = config.get(ICON_KEY) if isinstance(config, dict) else None
    if label is None:
        raise _icon_error("the Exchange has no such package yet and needs an icon for it")
    if label not in ICONS:
        raise _icon_error(f'"{label}" is not an icon of the Exchange')
    return ICONS[label]


def _upload(args, env):
    mkp = pathlib.Path(args.mkp)
    suffix = f"-{args.version}.mkp"
    if not mkp.name.endswith(suffix) or len(mkp.name) == len(suffix):
        raise ExchangeError(f"{mkp.name} is not the MKP of version {args.version}")
    slug = mkp.name[: -len(suffix)].replace("_", "-")
    try:
        mkp.read_bytes()
    except OSError as error:
        raise ExchangeError(f"cannot read {mkp}: {error.strerror}") from None
    remember = env.get("CHECKMK_EXCHANGE_REMEMBER", "")
    secret = env.get("CHECKMK_EXCHANGE_TOTP", "")
    exchange = Exchange(env.get("CHECKMK_EXCHANGE_URL") or DEFAULT_URL, remember)
    exchange.login(secret)
    pack = exchange.package(slug)
    built = f"{mkp.name} (built from {args.head})"
    if pack is None:
        readme = pathlib.Path(args.readme)
        text = readme.read_text(encoding="utf-8") if readme.is_file() else ""
        if not text.strip():
            raise ExchangeError(
                f"the Exchange has no package {slug} yet and needs its text from "
                f"{args.readme}, which is missing or empty"
            )
        exchange.create_package(mkp, text, _icon_of(pathlib.Path(args.config)))
        return (
            f"{built} uploaded to the Checkmk Exchange as a new package {slug}; "
            "it waits for review by Checkmk."
        )
    for known in pack.get("versions", {}).get("all", []):
        if known.get("version") == args.version:
            state = VERSION_STATUS.get(known.get("status"), "already uploaded")
            return (
                f"{built} not uploaded again: version {args.version} of {slug} "
                f"is on the Checkmk Exchange, {state}."
            )
    exchange.add_version(pack["id"], mkp)
    return (
        f"{built} uploaded to the Checkmk Exchange as a new version of {slug}; "
        "it waits for review by Checkmk."
    )


def main(argv, env):
    """Upload the MKP; print the outcome as workflow commands; return the exit code."""
    parser = argparse.ArgumentParser(description="Upload an MKP to the Checkmk Exchange")
    for name in ("mkp", "version", "head", "readme", "config"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    try:
        notice = _upload(args, env)
    except ExchangeError as error:
        print(f"::error::{error}")
        return 1
    print(f"::notice::{notice}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ))
