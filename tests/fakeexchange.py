"""A stand-in for exchange.checkmk.com, for the tests of checkmk_exchange.py.

FakeExchange answers as the findings record the site
(docs/superpowers/specs/2026-12-09-checkmk-exchange-findings.md): Laravel
sessions with an XSRF-TOKEN cookie, a 419 for a post without the matching
X-XSRF-TOKEN, 302 after each post, Inertia pages as JSON for an X-Inertia
request and as HTML with data-page otherwise.

The tests steer it through attributes:

- remember: the remember cookie as name=value; remember_valid: whether it
  still logs in. GET / is the public home page whatever the cookie: it never
  leads to /two-factor, and with a live cookie it too shows auth.user null
  until the two-factor login is done. Every other page leads to /login with a
  dead cookie and to /two-factor with a live one. Every page carries
  props.auth.user: the account once the two-factor login is done, null
  before. The first proof run (oposs/cmk-oposs_zpool_iostat run 48418173638)
  failed because the fake used to send a live cookie from / to /two-factor.
- codes_refused: how many challenge posts answer "Your code is invalid".
- challenge_errors: props.errors of the answer to the next challenge post,
  instead of a login (a message other than "Your code is invalid").
- throttle: how many challenge posts answer 429.
- inertia_version: the asset version; an Inertia request with another one
  gets 409 and X-Inertia-Location.
- deploy_once: the site is deployed right after the next post, so the GET
  that follows its 302 carries a stale asset version; deploy_always: the site
  is deployed before every Inertia request. As Inertia does, only a GET is
  checked against the asset version.
- redirect_loop: every request after the XSRF check answers 302 to /loop.
- conflict_post: every post answers 409 with X-Inertia-Location, which
  Inertia never sends to a post; it shows that a post is not repeated.
- packages: slug -> pack, as props.pack of /p/<slug> shows it to the owner.
- upload_errors: props.errors of the answer to the next upload.
- broken: 500, 502 or "html": every request answers that status, or 200 with
  an HTML page that carries no Inertia page.

requests records each request: method, path, headers (lower-case names) and
the parsed body (JSON, or the multipart fields with a file as
(filename, content type, bytes)).
"""

import email.parser
import email.policy
import html
import importlib.util
import itertools
import json
import pathlib
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = (
    pathlib.Path(__file__).resolve().parent.parent
    / ".github"
    / "workflows"
    / "lib"
    / "checkmk_exchange.py"
)

SESSION = "checkmk_exchange_session"
INVALID = "Your code is invalid"
DESCRIPTION_TOO_LONG = "The description field must not be greater than 5000 characters."
MARKDOWN_NOT_ALLOWED = "The description field contains Markdown that is not allowed."
DISALLOWED = re.compile(
    r"!\[|(?<!\\)<[A-Za-z/][^>]*>|\]\((?!(https?|mailto|tel):|#)[^)]*\)"
)


def _outside_code(text):
    text = re.sub(r"(?ms)^ {0,3}(```|~~~).*?^ {0,3}\1[^\n]*$", "", text)
    return re.sub(r"`[^`\n]*`", "", text)
USER = {
    "name": "OETIKER+PARTNER AG",
    "two_fa": {"set": True, "requested": False, "available": True, "confirm_seconds": 0},
}


def load_exchange():
    """Load the script as a module; it lives outside any package."""
    spec = importlib.util.spec_from_file_location("checkmk_exchange", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def start_fake():
    """Start a FakeExchange on 127.0.0.1 at a free port; stop() ends it."""
    fake = FakeExchange()
    fake.start()
    return fake


def parse_multipart(content_type, body):
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body
    )
    fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        data = part.get_payload(decode=True)
        filename = part.get_filename()
        if filename is None:
            fields[name] = data.decode("utf-8")
        else:
            fields[name] = (filename, part.get_content_type(), data)
    return fields


class FakeExchange:
    def __init__(self):
        self.remember = "remember_web_fake=value"
        self.remember_valid = True
        self.codes_refused = 0
        self.challenge_errors = None
        self.throttle = 0
        self.inertia_version = "2ae81d14e5102d1a77345865f7daed2b"
        self.deploy_once = False
        self.deploy_always = False
        self.conflict_post = False
        self.redirect_loop = False
        self.packages = {}
        self.upload_errors = None
        self.broken = None
        self.requests = []
        self.sessions = {}
        self._ids = itertools.count(5000)
        self._deploys = itertools.count(1)

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.handle(self)

            def do_POST(self):
                fake.handle(self)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    # What the tests ask about the fake's state.

    def logged_in(self):
        return any(s["two_fa"] for s in self.sessions.values())

    def xsrf_token(self, request):
        """The decoded XSRF token of the session the request belonged to."""
        return self.sessions[self._cookies(request["headers"]).get(SESSION)]["xsrf"]

    # The site.

    @staticmethod
    def _cookies(headers):
        pairs = (c.split("=", 1) for c in headers.get("cookie", "").split("; ") if "=" in c)
        return dict(pairs)

    def handle(self, handler):
        path = urllib.parse.urlsplit(handler.path).path
        headers = {k.lower(): v for k, v in handler.headers.items()}
        body = handler.rfile.read(int(headers.get("content-length") or 0))
        parsed = None
        if body and headers.get("content-type", "").startswith("multipart/form-data"):
            parsed = parse_multipart(headers["content-type"], body)
        elif body:
            parsed = json.loads(body)
        request = {"method": handler.command, "path": path, "headers": headers, "body": parsed}
        self.requests.append(request)

        cookies = self._cookies(headers)
        sid = cookies.get(SESSION)
        if sid not in self.sessions:
            sid = "s%d" % next(self._ids)
            self.sessions[sid] = {
                "remembered": False,
                "two_fa": False,
                "errors": {},
                "xsrf": "tok%d==" % next(self._ids),
            }
        session = self.sessions[sid]
        pair = self.remember.split("=", 1)
        if self.remember_valid and cookies.get(pair[0]) == pair[1]:
            session["remembered"] = True

        answer = Answer(self, handler, session, sid)
        if self.broken is not None:
            if self.broken == "html":
                return answer.send(200, b"<html><body>Down for maintenance</body></html>")
            return answer.send(self.broken, b"<html><body>Server Error</body></html>")

        inertia = headers.get("x-inertia") == "true"
        if handler.command == "POST":
            if headers.get("x-xsrf-token") != session["xsrf"]:
                return answer.send(419, b"<html>Page Expired</html>")
            if self.conflict_post:
                return answer.send(409, b"", {"X-Inertia-Location": self.url + path})
        if self.redirect_loop:
            return answer.redirect("/loop")
        if inertia and self.deploy_always:
            self.inertia_version = "deploy%d" % next(self._deploys)
        if inertia and handler.command == "GET":
            if headers.get("x-inertia-version") != self.inertia_version:
                return answer.send(409, b"", {"X-Inertia-Location": self.url + path})
        if handler.command == "POST" and self.deploy_once:
            self.deploy_once = False
            self.inertia_version = "deploy%d" % next(self._deploys)

        route = (handler.command, path)
        if route == ("POST", "/two-factor/challenge"):
            return self.challenge(answer, session, parsed or {})
        if route == ("POST", "/packages/versions/new"):
            return self.upload(answer, session, parsed, new=False)
        if route == ("POST", "/packages/new"):
            return self.upload(answer, session, parsed, new=True)
        if handler.command != "GET":
            return answer.send(405, b"")
        if path == "/login":
            return answer.page("auth/login", path, inertia)
        if path == "/" and not session["two_fa"]:
            return answer.page("home", path, inertia)
        if not session["remembered"]:
            return answer.redirect("/login")
        if not session["two_fa"]:
            if path != "/two-factor":
                return answer.redirect("/two-factor")
            errors, session["errors"] = session["errors"], {}
            return answer.page("auth/verify-2fa-code", path, inertia, errors=errors)
        if path == "/two-factor":
            return answer.redirect("/")
        if path == "/":
            return answer.page("home", path, inertia)
        if path in ("/packages/new",) or path.endswith("/versions/new"):
            errors, session["errors"] = session["errors"], {}
            return answer.page("packages/upload", path, inertia, errors=errors)
        if path.startswith("/p/"):
            slug = path[len("/p/") :]
            if slug in self.packages:
                return answer.page("packages/view", path, inertia, pack=self.packages[slug])
            return answer.page("error", path, inertia, status=404, code=404)
        return answer.page("error", path, inertia, status=404, code=404)

    def challenge(self, answer, session, body):
        if not session["remembered"]:
            return answer.redirect("/login")
        if self.throttle > 0:
            self.throttle -= 1
            return answer.send(429, b"Too Many Attempts.")
        if self.challenge_errors:
            session["errors"], self.challenge_errors = self.challenge_errors, None
            return answer.redirect("/two-factor")
        if self.codes_refused > 0 or not body.get("code"):
            self.codes_refused -= 1
            session["errors"] = {"code": INVALID}
            return answer.redirect("/two-factor")
        session["two_fa"] = True
        return answer.redirect("/")

    def upload(self, answer, session, fields, new):
        if not session["two_fa"]:
            return answer.redirect("/login")
        filename = fields["mkp"][0]
        name, _, version = filename.removesuffix(".mkp").rpartition("-")
        if new:
            back = "/packages/new"
        else:
            pack = next(p for p in self.packages.values() if str(p["id"]) == fields["package_id"])
            back = "/packages/%s/versions/new" % pack["url_slug"]
        if self.upload_errors:
            session["errors"], self.upload_errors = self.upload_errors, None
            return answer.redirect(back)
        # The limit the site answered the first bgp_mon upload with
        # (oposs/cmk-oposs_bgp_mon run 48421293188, a README of 5294 characters).
        if new and len(fields["description"]) > 5000:
            session["errors"] = {"description": [DESCRIPTION_TOO_LONG]}
            return answer.redirect(back)
        # The second bgp_mon upload (run 48422203143) was refused for its
        # Markdown: images, relative links, an autolink. The fake refuses the
        # constructs the job rewrites, outside code.
        if new and DISALLOWED.search(_outside_code(fields["description"])):
            session["errors"] = {"description": [MARKDOWN_NOT_ALLOWED]}
            return answer.redirect(back)
        if new:
            slug = name.replace("_", "-")
            pack = {
                "id": next(self._ids),
                "url_slug": slug,
                "name": name,
                "enabled": False,
                "description": fields["description"],
                "icon": int(fields["icon"]),
                "versions": {"all": []},
            }
            self.packages[slug] = pack
        version_entry = {"id": next(self._ids), "version": version, "status": 0}
        pack["versions"]["all"].insert(0, version_entry)
        return answer.redirect("/p/%s" % pack["url_slug"])


class Answer:
    """One response, with the cookies every answer of the site sets."""

    def __init__(self, fake, handler, session, sid):
        self.fake, self.handler, self.session, self.sid = fake, handler, session, sid

    def send(self, status, body, headers=None, content_type="text/html; charset=UTF-8"):
        h = self.handler
        h.send_response(status)
        h.send_header("Content-Type", content_type)
        h.send_header("Content-Length", str(len(body)))
        xsrf = urllib.parse.quote(self.session["xsrf"], safe="")
        h.send_header("Set-Cookie", "XSRF-TOKEN=%s; path=/; samesite=lax" % xsrf)
        h.send_header("Set-Cookie", "%s=%s; path=/; httponly; samesite=lax" % (SESSION, self.sid))
        for name, value in (headers or {}).items():
            h.send_header(name, value)
        h.end_headers()
        h.wfile.write(body)

    def redirect(self, path):
        return self.send(302, b"", {"Location": self.fake.url + path})

    def page(self, component, url, inertia, code=200, **props):
        page = {
            "component": component,
            "props": {
                "errors": props.pop("errors", {}),
                "auth": {"user": USER if self.session["two_fa"] else None},
                "flash": None,
                **props,
            },
            "url": url,
            "version": self.fake.inertia_version,
        }
        data = json.dumps(page)
        if inertia:
            return self.send(
                code,
                data.encode(),
                {"X-Inertia": "true", "Vary": "X-Inertia"},
                content_type="application/json",
            )
        div = '<div id="app" data-page="%s"></div>' % html.escape(data, quote=True)
        return self.send(code, ("<!DOCTYPE html><html><body>%s</body></html>" % div).encode())
