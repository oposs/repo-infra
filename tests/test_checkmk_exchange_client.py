import pytest
from fakeexchange import load_exchange, start_fake

exchange = load_exchange()

SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
REMEMBER = "remember_web_abc=eyJ%3D%3D"
START = 1_000_000_007  # 17 s into its 30 s window
INERTIA = ("accept", "x-requested-with", "x-inertia", "x-inertia-version", "x-xsrf-token")


class Clock:
    """A stand-in for time.time and time.sleep: sleeping advances the clock."""

    def __init__(self, now=START):
        self.now = now
        self.slept = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def fake():
    server = start_fake()
    server.remember = REMEMBER
    yield server
    server.stop()


@pytest.fixture
def clock():
    return Clock()


def client(fake, clock, remember=REMEMBER):
    return exchange.Exchange(fake.url, remember, clock=clock.time, sleep=clock.sleep)


def logged_in(fake, clock):
    ex = client(fake, clock)
    ex.login(SECRET)
    fake.requests.clear()
    return ex


def posts(fake, path):
    return [r for r in fake.requests if r["method"] == "POST" and r["path"] == path]


def mkp(tmp_path, name="oposs_vertiv_ups-2.0.0.mkp", data=b"\x1f\x8b MKP \x00\xff"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def pack(pid=957, slug="oposs-vertiv-ups", versions=((2080, "1.0.1", 1),)):
    return {
        "id": pid,
        "url_slug": slug,
        "name": "OPOSS Vertiv UPS",
        "enabled": True,
        "versions": {"all": [{"id": i, "version": v, "status": s} for i, v, s in versions]},
    }


def test_login_sends_the_remember_cookie_unchanged_and_answers_the_challenge(fake, clock):
    client(fake, clock).login(SECRET)
    first = fake.requests[0]
    assert (first["method"], first["path"]) == ("GET", "/")
    assert "x-inertia" not in first["headers"]
    assert REMEMBER in first["headers"]["cookie"].split("; ")
    assert {r["headers"]["user-agent"] for r in fake.requests} == {
        "repo-infra ri-publish-checkmk-exchange"
    }
    [challenge] = posts(fake, "/two-factor/challenge")
    assert challenge["body"] == {"code": exchange.totp(SECRET, START)}
    assert challenge["headers"]["content-type"] == "application/json"
    assert {k: challenge["headers"][k] for k in INERTIA} == {
        "accept": "text/html, application/xhtml+xml",
        "x-requested-with": "XMLHttpRequest",
        "x-inertia": "true",
        "x-inertia-version": fake.inertia_version,
        "x-xsrf-token": fake.xsrf_token(challenge),
    }
    assert fake.logged_in()
    assert clock.slept == []


def test_the_inertia_version_is_read_from_the_first_page(fake, clock):
    fake.inertia_version = "0123456789abcdef"
    client(fake, clock).login(SECRET)
    [challenge] = posts(fake, "/two-factor/challenge")
    assert challenge["headers"]["x-inertia-version"] == "0123456789abcdef"


def test_a_post_without_the_xsrf_token_is_refused_by_the_fake(fake, clock):
    # The fake's 419 is what makes the header assertions above mean something.
    import urllib.error
    import urllib.request

    request = urllib.request.Request(fake.url + "/two-factor/challenge", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(request)
    assert e.value.code == 419


def test_a_dead_remember_cookie_names_the_secret_and_the_fix(fake, clock):
    fake.remember_valid = False
    with pytest.raises(exchange.ExchangeError) as e:
        client(fake, clock).login(SECRET)
    message = str(e.value)
    assert "CHECKMK_EXCHANGE_REMEMBER" in message
    assert "Remember me" in message
    assert "eyJ" not in message
    assert posts(fake, "/two-factor/challenge") == []


@pytest.mark.parametrize("remember", ["", "   ", "no-equals-sign", "=value"])
def test_a_remember_secret_not_shaped_name_value_is_refused(fake, clock, remember):
    with pytest.raises(exchange.ExchangeError) as e:
        client(fake, clock, remember)
    assert "CHECKMK_EXCHANGE_REMEMBER" in str(e.value)
    assert fake.requests == []


def test_a_refused_code_waits_for_the_next_window_and_tries_again(fake, clock):
    fake.codes_refused = 2
    client(fake, clock).login(SECRET)
    challenges = posts(fake, "/two-factor/challenge")
    assert len(challenges) == 3
    assert clock.slept == [13, 30]
    assert [c["body"]["code"] for c in challenges] == [
        exchange.totp(SECRET, t) for t in (START, START + 13, START + 43)
    ]
    assert fake.logged_in()


def test_a_throttled_login_tries_again_and_gives_up_after_five(fake, clock):
    fake.throttle = 99
    with pytest.raises(exchange.ExchangeError) as e:
        client(fake, clock).login(SECRET)
    assert len(posts(fake, "/two-factor/challenge")) == 5
    assert clock.slept == [13, 30, 30, 30]
    assert "429" in str(e.value)
    assert "secret may be wrong" not in str(e.value)


def test_a_throttled_login_that_clears_succeeds(fake, clock):
    fake.throttle = 1
    client(fake, clock).login(SECRET)
    assert len(posts(fake, "/two-factor/challenge")) == 2
    assert fake.logged_in()


def test_five_refused_codes_say_the_secret_may_be_wrong(fake, clock):
    fake.codes_refused = 99
    with pytest.raises(exchange.ExchangeError) as e:
        client(fake, clock).login(SECRET)
    assert len(posts(fake, "/two-factor/challenge")) == 5
    message = str(e.value)
    assert "CHECKMK_EXCHANGE_TOTP" in message
    assert "secret may be wrong" in message
    assert SECRET not in message
    assert "429" not in message


def test_package_returns_the_owner_view_with_pending_versions(fake, clock):
    fake.packages["oposs-vertiv-ups"] = pack(versions=((3110, "2.0.0", 0), (2080, "1.0.1", 1)))
    ex = logged_in(fake, clock)
    got = ex.package("oposs-vertiv-ups")
    assert got["id"] == 957
    assert [v["status"] for v in got["versions"]["all"]] == [0, 1]
    [request] = fake.requests
    assert (request["method"], request["path"]) == ("GET", "/p/oposs-vertiv-ups")
    assert request["headers"]["x-inertia"] == "true"


def test_package_of_an_unknown_slug_is_none(fake, clock):
    assert logged_in(fake, clock).package("no-such-package") is None


def test_add_version_posts_the_multipart_form_of_the_findings(fake, clock, tmp_path):
    fake.packages["oposs-vertiv-ups"] = pack()
    ex = logged_in(fake, clock)
    file = mkp(tmp_path)
    got = ex.add_version(957, file)
    [post] = posts(fake, "/packages/versions/new")
    assert post["headers"]["content-type"].startswith("multipart/form-data; boundary=")
    assert post["body"] == {
        "package_id": "957",
        "description": "",
        "mkp": ("oposs_vertiv_ups-2.0.0.mkp", "application/octet-stream", file.read_bytes()),
        "icon": "",
    }
    assert set(INERTIA) <= set(post["headers"])
    assert got["id"] == 957
    assert [v["version"] for v in got["versions"]["all"]] == ["2.0.0", "1.0.1"]


def test_create_package_posts_utf8_markdown_and_the_icon_id(fake, clock, tmp_path):
    ex = logged_in(fake, clock)
    file = mkp(tmp_path, "oposs_ceph-0.2.1.mkp")
    got = ex.create_package(file, "# Ceph\n\nÜberwachung ✓", 11)
    [post] = posts(fake, "/packages/new")
    assert post["body"] == {
        "package_id": "",
        "description": "# Ceph\n\nÜberwachung ✓",
        "mkp": ("oposs_ceph-0.2.1.mkp", "application/octet-stream", file.read_bytes()),
        "icon": "11",
    }
    assert got["url_slug"] == "oposs-ceph"
    assert [v["version"] for v in got["versions"]["all"]] == ["0.2.1"]


def test_errors_in_the_answer_become_an_exchange_error(fake, clock, tmp_path):
    fake.packages["oposs-vertiv-ups"] = pack()
    fake.upload_errors = {"mkp": "structure invalid"}
    ex = logged_in(fake, clock)
    with pytest.raises(exchange.ExchangeError) as e:
        ex.add_version(957, mkp(tmp_path))
    assert "mkp: structure invalid" in str(e.value)


def test_a_deploy_after_the_post_repeats_the_get_and_posts_once(fake, clock, tmp_path):
    fake.packages["oposs-vertiv-ups"] = pack()
    ex = logged_in(fake, clock)
    old = fake.inertia_version
    fake.deploy_once = True
    got = ex.add_version(957, mkp(tmp_path))
    [post] = posts(fake, "/packages/versions/new")
    assert post["headers"]["x-inertia-version"] == old
    inertia_gets = [
        r for r in fake.requests if r["path"] == "/p/oposs-vertiv-ups" and "x-inertia" in r["headers"]
    ]
    assert [r["headers"]["x-inertia-version"] for r in inertia_gets] == [
        old,
        fake.inertia_version,
    ]
    assert fake.inertia_version != old
    assert [v["version"] for v in got["versions"]["all"]] == ["2.0.0", "1.0.1"]


def test_a_second_deploy_is_an_error_not_a_loop(fake, clock, tmp_path):
    fake.packages["oposs-vertiv-ups"] = pack()
    ex = logged_in(fake, clock)
    fake.deploy_always = True
    with pytest.raises(exchange.ExchangeError) as e:
        ex.add_version(957, mkp(tmp_path))
    assert str(e.value) == "GET /p/oposs-vertiv-ups answered 409"
    assert len(posts(fake, "/packages/versions/new")) == 1


@pytest.mark.parametrize("broken", [500, 502, "html"])
def test_a_broken_answer_is_one_error_line_without_secrets(fake, clock, broken):
    ex = logged_in(fake, clock)
    fake.broken = broken
    with pytest.raises(exchange.ExchangeError) as e:
        ex.package("oposs-ceph")
    message = str(e.value)
    assert message.startswith("GET /p/oposs-ceph answered ")
    assert str(500 if broken == 500 else 502 if broken == 502 else 200) in message
    assert "\n" not in message
    for secret in ("eyJ", SECRET, "XSRF", "session"):
        assert secret not in message


def test_an_unreachable_exchange_is_one_error_line(clock):
    server = start_fake()
    server.stop()
    with pytest.raises(exchange.ExchangeError) as e:
        exchange.Exchange(server.url, REMEMBER, clock=clock.time, sleep=clock.sleep).login(SECRET)
    assert str(e.value).startswith("GET / failed: ")
    assert "\n" not in str(e.value)
