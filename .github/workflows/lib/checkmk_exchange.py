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
import posixpath
import random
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
# repositories share one account, so a "release all" (up to 16 jobs) can
# reuse a code or meet the site's throttle. Each try waits for the next 30 s
# window plus 0 to EXTRA_WINDOWS more, drawn at random so that the jobs
# spread out; LOGIN_DEADLINE ends the tries 11 minutes after the first, well
# inside the job's 15-minute timeout.
ATTEMPTS = 20
EXTRA_WINDOWS = 3
LOGIN_DEADLINE = 11 * 60

# How many redirects one request may lead through.
MAX_REDIRECTS = 5

# The first page of the login; it needs a logged-in account.
LOGIN_PAGE = "/packages/new"

INVALID_CODE = "Your code is invalid"

DEAD_COOKIE = (
    "the remember cookie in CHECKMK_EXCHANGE_REMEMBER no longer logs in; "
    "log in on exchange.checkmk.com with Remember me and store the new "
    "cookie in CHECKMK_EXCHANGE_REMEMBER"
)

DATA_PAGE = re.compile(r'data-page="([^"]*)"')


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """The 302 of a post is followed by hand, with the Inertia headers."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Exchange:
    """A logged-in session on the Exchange, spoken the way its frontend does.

    remember is the CHECKMK_EXCHANGE_REMEMBER secret, <name>=<value> of the
    remember_web_* cookie. clock and sleep are time.time and time.sleep, rng
    a random.Random for the extra windows of the two-factor tries; the tests
    replace all three.
    """

    def __init__(self, base, remember, *, clock=time.time, sleep=time.sleep, rng=None):
        name, eq, value = remember.strip().partition("=")
        if not eq or not name or not value:
            raise ExchangeError(
                "CHECKMK_EXCHANGE_REMEMBER is not a cookie written as <name>=<value>"
            )
        self.base = base.rstrip("/")
        self.clock = clock
        self.sleep = sleep
        self.rng = rng if rng is not None else random.Random()
        self.version = None
        parts = urllib.parse.urlsplit(self.base)
        # Cookies, the remember cookie first, go to the exact host only,
        # never to a subdomain of it.
        policy = http.cookiejar.DefaultCookiePolicy(
            strict_ns_domain=http.cookiejar.DefaultCookiePolicy.DomainStrictNonDomain
        )
        self.jar = http.cookiejar.CookieJar(policy)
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
        for _ in range(MAX_REDIRECTS):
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
        raise ExchangeError(f"GET {location} redirected more than {MAX_REDIRECTS} times")

    @staticmethod
    def _page(page, method, path, status):
        """The Inertia page, checked; a login page means the cookie is dead."""
        if not isinstance(page, dict) or not isinstance(page.get("props"), dict):
            raise ExchangeError(f"{method} {path} answered {status} without an Inertia page")
        if _where(page) == "/login":
            raise ExchangeError(
                f"{DEAD_COOKIE} (the Exchange answered {method} with its login page)"
            )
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
        first = method
        for _ in range(MAX_REDIRECTS):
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
        raise ExchangeError(f"{first} {location} redirected more than {MAX_REDIRECTS} times")

    # What the job does.

    def login(self, totp_secret):
        """Restore the login from the remember cookie and answer the
        two-factor prompt, waiting for a fresh code when one is refused."""
        # A page that needs the login: a live cookie leads from it to
        # /two-factor, a dead one to /login. The home page / is public and
        # answers both the same way, with no user until the two-factor login
        # is done; the first proof run (cmk-oposs_zpool_iostat v0.5.0) took a
        # live cookie for a dead one there.
        page = self._visit(LOGIN_PAGE)
        start = self.clock()
        refused = throttled = 0
        while True:
            if _where(page) != "/two-factor":
                # After the challenge the site goes back to a page of its
                # choice; it shows the account once the login is done.
                if not _user(page):
                    raise ExchangeError(
                        f"{DEAD_COOKIE} (the Exchange answered with {_where(page) or 'a page'}, "
                        "showing no account)"
                    )
                return
            tries = refused + throttled
            if tries:
                if tries == ATTEMPTS:
                    raise ExchangeError(self._gave_up(refused, throttled))
                now = self.clock()
                wait = 30 - now % 30 + 30 * self.rng.randrange(EXTRA_WINDOWS + 1)
                if now + wait - start > LOGIN_DEADLINE:
                    raise ExchangeError(self._gave_up(refused, throttled))
                self.sleep(wait)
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
            if _where(page) != "/two-factor":
                continue
            errors = _errors(page, "POST /two-factor/challenge")
            if errors.get("code") == INVALID_CODE:
                refused += 1
                continue
            raise ExchangeError(
                "the Exchange refused the two-factor login: "
                + (_listed(errors) or "the prompt came back without a reason")
            )

    @staticmethod
    def _gave_up(refused, throttled):
        if not throttled:
            return (
                f"the Exchange refused {refused} codes from CHECKMK_EXCHANGE_TOTP in a row, "
                "each in its own 30 s window; the secret may be wrong"
            )
        if not refused:
            return (
                f"the Exchange answered 429 (too many requests) to {throttled} two-factor "
                "logins in a row; run the job again later"
            )
        return (
            f"the two-factor login failed {refused + throttled} times: {refused} codes "
            f"refused, {throttled} answers 429 (too many requests)"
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
        errors = _errors(page, f"POST {location}")
        if errors:
            raise ExchangeError(f"the Exchange refused the upload: {_listed(errors)}")
        return self._pack(page, f"POST {location}")

    @staticmethod
    def _pack(page, request):
        pack = page["props"].get("pack")
        if not isinstance(pack, dict) or "id" not in pack:
            raise ExchangeError(f"{request} answered without a package")
        return pack


def _where(page):
    url = page.get("url")
    return urllib.parse.urlsplit(url).path if isinstance(url, str) else ""


def _user(page):
    auth = page["props"].get("auth")
    return auth.get("user") if isinstance(auth, dict) else None


def _errors(page, request):
    errors = page["props"].get("errors")
    if errors is None:
        return {}
    if not isinstance(errors, dict):
        raise ExchangeError(f"{request} answered with errors the job cannot read")
    return errors


def _listed(errors):
    return "; ".join(
        f"{key}: {' '.join(map(str, value)) if isinstance(value, list) else value}"
        for key, value in errors.items()
    )


def command(kind, message):
    """A workflow command such as ::error::, its message escaped so that a
    newline or a % in it cannot end or change the command."""
    text = str(message).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::{kind}::{text}"


DEFAULT_URL = "https://exchange.checkmk.com"
ICON_KEY = "checkmk_exchange_icon"
VERSION_STATUS = {0: "awaiting review"}
# The longest package text the Exchange takes, in characters: "The
# description field must not be greater than 5000 characters." (the first
# bgp_mon upload, a README of 5294 characters).
DESCRIPTION_LIMIT = 5000
HEADING = re.compile(r" {0,3}#{1,6}(\s|$)")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")


def _icon_error(reason):
    labels = ", ".join(ICONS)
    return ExchangeError(
        f'{reason}; set "{ICON_KEY}" in .github/repo-infra.json to one of: {labels}'
    )


def _icon_of(config_path):
    """The icon id named by the config file, for a package the Exchange lacks."""
    config = {}
    if config_path.is_file():
        text = _read_text(config_path)
        try:
            config = json.loads(text)
        except ValueError:
            raise ExchangeError(f"{config_path} is not valid JSON") from None
    label = config.get(ICON_KEY) if isinstance(config, dict) else None
    if label is None:
        raise _icon_error("the Exchange has no such package yet and needs an icon for it")
    if label not in ICONS:
        raise _icon_error(f'"{label}" is not an icon of the Exchange')
    return ICONS[label]


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ExchangeError(f"{path} is not UTF-8 text") from None
    except OSError as error:
        raise ExchangeError(f"cannot read {path}: {error.strerror}") from None


# What the Exchange's Markdown allows (its editor's markdown-config: no img,
# links with http, https, mailto or tel only, no raw HTML); the second bgp_mon
# upload was refused with "The description field contains Markdown that is
# not allowed." Code is left alone. One pass over each line, so that no rule
# rewrites what another one wrote (a review found [t](<https://x>) turned
# into a nested link when autolinks were a pass of their own).
# A tag as the Exchange sees one, in code too: "<" before a letter, "/", "!" or
# "?", up to the next ">" on the line. Its text may hold none (D42).
TAG = r"<+[A-Za-z/!?][^<>\n]*>*"
TEXT = r"(?:\\.|[^\[\]\n\\])*"
INLINE = r"\((?:[^()\n]|\([^()\n]*\))*\)"
REF = r"\[[^\]\n]*\]"
INLINE_MARKDOWN = re.compile(
    rf"(?P<badge>\[!\[(?P<ba>{TEXT})\](?:{INLINE}|{REF})?\](?P<bt>{INLINE}|{REF}))"
    rf"|(?P<image>!\[(?P<ia>{TEXT})\](?P<it>{INLINE}|{REF})?)"
    rf"|(?P<link>(?<![\\!])\[(?P<la>{TEXT})\](?P<lt>{INLINE}))"
    r"|(?P<comment><!--.*?-->)"
    r"|(?P<auto><(?P<au>[A-Za-z][A-Za-z0-9+.-]{1,31}:[^<>\s]+|[^@<>\s:]+@[^@<>\s]+\.[^@<>\s]+)>)"
    r"|(?P<tag>\\?" + TAG + ")"
)
DEFINITION = re.compile(
    r"(?P<head> {0,3}\[[^\]\n]+\]:[ \t]*)(?P<url><[^>\n]*>|\S+)(?P<rest>.*)", re.S
)
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
ALLOWED_SCHEMES = ("http", "https", "mailto", "tel")
CODE_SPAN = re.compile(r"(`+).*?\1")
CODE_TAG = re.compile(TAG)


def _prose_lines(text):
    """The lines of text, each with whether it is prose: not inside a fenced
    code block. A fence closes only with its own character, at least as long
    and with nothing after it, as CommonMark has it."""
    fence = None
    for line in text.splitlines(keepends=True):
        m = FENCE.match(line)
        if fence is None:
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = (m.group(1)[0], len(m.group(1)))
                yield line, False
            else:
                yield line, True
        else:
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= fence[1]
                and not m.group(2).strip()
            ):
                fence = None
            yield line, False


def _guillemets(tag):
    """tag with its angle brackets made guillemets: the Exchange refuses any
    tag in the text ("must not contain HTML markup"), and in code &lt; shows
    as itself."""
    return tag.replace("<", "‹").replace(">", "›")


def _bare(url):
    """An angle-bracket link target without the brackets the Exchange would
    read as a tag; a space in it encoded."""
    return url.replace(" ", "%20")


def _adapt(text, blob):
    """README.md in the Markdown the Exchange takes: an image becomes a link
    to it (a linked badge its link), a relative link points at the release
    commit under blob, a link with another scheme becomes its text, an
    autolink becomes a link, a raw tag text and an HTML comment goes. Returns
    the text and the count of each change."""
    counts = dict.fromkeys(ADAPTED, 0)

    def absolute(url):
        """url as the Exchange takes it; None for a scheme it refuses."""
        if not url or url.startswith("#"):
            return url
        scheme = SCHEME.match(url)
        if scheme:
            return url if scheme.group(0)[:-1].lower() in ALLOWED_SCHEMES else None
        path = posixpath.normpath(url.lstrip("/"))
        while path == ".." or path.startswith("../"):
            path = path[3:]
        counts["links"] += 1
        return blob + ("" if path in (".", "") else path)

    def target(inline):
        """The inline target (url "title") with its url made absolute; None
        when the url has a scheme the Exchange refuses."""
        inner = inline[1:-1].strip()
        if inner.startswith("<") and ">" in inner:
            end = inner.index(">")
            url, rest, angle = inner[1:end], inner[end + 1 :], True
        else:
            url, _, rest = inner.partition(" ")
            rest, angle = (" " + rest if rest else ""), False
        fixed = absolute(url)
        if fixed is None:
            return None
        return f"({_bare(fixed)}{rest})" if angle else f"({fixed}{rest})"

    def one(m):
        if m.group("badge"):
            counts["images"] += 1
            to = m.group("bt")
            to = target(to) if to.startswith("(") else to
            return m.group("ba") if to is None else f"[{m.group('ba')}]{to}"
        if m.group("image"):
            counts["images"] += 1
            alt, to = m.group("ia"), m.group("it") or ""
            if to.startswith("("):
                fixed = target(to)
                if fixed is None:
                    return alt
                return f"[{alt or to[1:-1].strip()}]{fixed}"
            return f"[{alt}]{to}"
        if m.group("link"):
            fixed = target(m.group("lt"))
            if fixed is None:
                counts["text"] += 1
                return m.group("la")
            return f"[{m.group('la')}]{fixed}"
        if m.group("comment"):
            counts["comments"] += 1
            return ""
        if m.group("auto"):
            to = m.group("au")
            if "@" in to and not SCHEME.match(to):
                counts["autolinks"] += 1
                return f"[{to}](mailto:{to})"
            if absolute(to) is None:
                counts["tags"] += 1
                return _guillemets(m.group(0))
            counts["autolinks"] += 1
            return f"[{to}]({to})"
        counts["tags"] += 1
        return _guillemets(m.group(0).lstrip("\\"))

    def code(text):
        def tag(m):
            counts["tags"] += 1
            return _guillemets(m.group(0))

        return CODE_TAG.sub(tag, text)

    out = []
    for line, prose in _prose_lines(text):
        if not prose:
            out.append(code(line))
            continue
        definition = DEFINITION.fullmatch(line)
        if definition:
            url = definition.group("url")
            angle = url.startswith("<")
            fixed = absolute(url[1:-1] if angle else url)
            if fixed is not None:
                url = _bare(fixed) if angle else fixed
            out.append(definition.group("head") + url + definition.group("rest"))
            continue
        pieces, last = [], 0
        for m in CODE_SPAN.finditer(line):
            pieces += [INLINE_MARKDOWN.sub(one, line[last : m.start()]), code(m.group(0))]
            last = m.end()
        out.append("".join(pieces) + INLINE_MARKDOWN.sub(one, line[last:]))
    return "".join(out), counts


ADAPTED = {
    "images": ("image made a link", "images made links"),
    "links": ("relative link made absolute", "relative links made absolute"),
    "autolinks": ("autolink made a link", "autolinks made links"),
    "tags": ("tag put in ‹ ›", "tags put in ‹ ›"),
    "comments": ("HTML comment removed", "HTML comments removed"),
    "text": ("link with another scheme made text", "links with another scheme made text"),
}


def _description(text, link):
    """The package text from README.md: whole when it fits the Exchange,
    else cut before the last heading that leaves room for a line linking the
    full README. Returns the text and whether it was cut."""
    if len(text) <= DESCRIPTION_LIMIT:
        return text, False
    note = f"\n\nThe full README is on [GitHub]({link}).\n"
    cut = None
    position = 0
    for line, prose in _prose_lines(text):
        if prose and position and HEADING.match(line):
            if len(text[:position].rstrip()) + len(note) > DESCRIPTION_LIMIT:
                break
            cut = position
        position += len(line)
    if cut is None:
        raise ExchangeError(
            f"README.md has {len(text)} characters, the Exchange takes at most "
            f"{DESCRIPTION_LIMIT} for the text of a new package, and no heading in it "
            "comes early enough to cut there; shorten its first section"
        )
    return text[:cut].rstrip() + note, True


def _versions(pack, slug):
    """versions.all of the package; an answer of another shape is an error,
    never an empty list, which would post the version a second time."""
    versions = pack.get("versions")
    known = versions.get("all") if isinstance(versions, dict) else None
    if not isinstance(known, list) or not all(isinstance(v, dict) for v in known):
        raise ExchangeError(f"GET /p/{slug} answered without the list of its versions")
    return known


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
        text = _read_text(readme) if readme.is_file() else ""
        if not text.strip():
            raise ExchangeError(
                f"the Exchange has no package {slug} yet and needs its text from "
                f"{args.readme}, which is missing or empty"
            )
        server = env.get("GITHUB_SERVER_URL") or "https://github.com"
        repository = f"{server}/{env.get('GITHUB_REPOSITORY', '')}"
        adapted, counts = _adapt(text, f"{repository}/blob/{args.head}/")
        description, cut = _description(adapted, f"{repository}#readme")
        exchange.create_package(mkp, description, _icon_of(pathlib.Path(args.config)))
        changes = [f"{n} {ADAPTED[k][n > 1]}" for k, n in counts.items() if n]
        shortened = ""
        if changes:
            shortened = f", README.md adapted for the Exchange ({', '.join(changes)})"
        if cut:
            shortened += (
                f", README.md cut at a heading to {len(description)} of {len(adapted)} characters"
            )
        return (
            f"{built} uploaded to the Checkmk Exchange as a new package {slug}{shortened}; "
            "it waits for review by Checkmk."
        )
    for known in _versions(pack, slug):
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
        print(command("error", error))
        return 1
    print(command("notice", notice))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ))
