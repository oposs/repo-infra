import json
import re

import pytest
from fakeexchange import load_exchange, start_fake

exchange = load_exchange()

SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
REMEMBER = "remember_web_abc=eyJ%3D%3D"
HEAD = "abc123"


@pytest.fixture
def fake():
    server = start_fake()
    server.remember = REMEMBER
    yield server
    server.stop()


def pack(pid=919, slug="oposs-zpool-iostat", versions=((1, "0.4.1", 1),)):
    return {
        "id": pid,
        "url_slug": slug,
        "name": slug,
        "enabled": True,
        "versions": {"all": [{"id": i, "version": v, "status": s} for i, v, s in versions]},
    }


def run(fake, tmp_path, name="oposs_zpool_iostat-0.4.2.mkp", version="0.4.2", readme=None, config=None):
    mkp = tmp_path / name
    mkp.write_bytes(b"\x1f\x8b MKP")
    readme_path = tmp_path / "README.md"
    if readme is not None:
        readme_path.write_text(readme)
    config_path = tmp_path / "repo-infra.json"
    if config is not None:
        config_path.write_text(json.dumps(config))
    env = {
        "CHECKMK_EXCHANGE_REMEMBER": REMEMBER,
        "CHECKMK_EXCHANGE_TOTP": SECRET,
        "CHECKMK_EXCHANGE_URL": fake.url,
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "oposs/cmk-oposs_ceph",
    }
    argv = [
        "--mkp", str(mkp), "--version", version, "--head", HEAD,
        "--readme", str(readme_path), "--config", str(config_path),
    ]  # fmt: skip
    return exchange.main(argv, env)


def uploads(fake):
    return [r for r in fake.requests if r["method"] == "POST" and "/packages/" in r["path"]]


def test_a_new_version_of_an_existing_package_is_posted(fake, tmp_path, capsys):
    fake.packages["oposs-zpool-iostat"] = pack()
    assert run(fake, tmp_path) == 0
    [post] = uploads(fake)
    assert post["path"] == "/packages/versions/new"
    assert post["body"]["package_id"] == "919"
    assert capsys.readouterr().out.splitlines() == [
        "::notice::oposs_zpool_iostat-0.4.2.mkp (built from abc123) uploaded to the "
        "Checkmk Exchange as a new version of oposs-zpool-iostat; it waits for review by Checkmk."
    ]


@pytest.mark.parametrize("status,word", [(0, "awaiting review"), (1, "already uploaded")])
def test_a_version_the_exchange_holds_is_not_posted_again(fake, tmp_path, capsys, status, word):
    fake.packages["oposs-zpool-iostat"] = pack(versions=((1, "0.4.2", status),))
    assert run(fake, tmp_path) == 0
    assert uploads(fake) == []
    out = capsys.readouterr().out
    assert out.startswith("::notice::") and word in out


def test_a_missing_package_is_created_with_readme_and_icon(fake, tmp_path, capsys):
    name = "oposs_ceph-1.0.0.mkp"
    assert run(fake, tmp_path, name, "1.0.0", "# Ceph\ntext\n", {"checkmk_exchange_icon": "Storage"}) == 0
    [post] = uploads(fake)
    assert post["path"] == "/packages/new"
    assert post["body"]["description"] == "# Ceph\ntext\n"
    assert post["body"]["icon"] == "11"
    assert "as a new package oposs-ceph;" in capsys.readouterr().out


def test_a_new_package_without_the_icon_key_lists_the_labels(fake, tmp_path, capsys):
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", "# Ceph\n", {}) == 1
    out = capsys.readouterr().out
    assert out.startswith("::error::")
    assert 'set "checkmk_exchange_icon" in .github/repo-infra.json to one of: ' + ", ".join(exchange.ICONS) in out
    assert uploads(fake) == []


def test_an_unknown_icon_label_lists_the_labels(fake, tmp_path, capsys):
    config = {"checkmk_exchange_icon": "Banana"}
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", "# Ceph\n", config) == 1
    out = capsys.readouterr().out
    assert '"Banana"' in out and "Servers, Notifications, Networking" in out
    assert uploads(fake) == []


def test_a_new_package_without_a_readme_is_refused(fake, tmp_path, capsys):
    config = {"checkmk_exchange_icon": "Storage"}
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", None, config) == 1
    assert "README" in capsys.readouterr().out
    assert uploads(fake) == []


def test_a_readme_that_is_not_utf8_is_one_error_line(fake, tmp_path, capsys):
    (tmp_path / "README.md").write_bytes(b"# Ceph \xff\xfe\n")
    config = {"checkmk_exchange_icon": "Storage"}
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", None, config) == 1
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].startswith("::error::")
    assert out[0].endswith("README.md is not UTF-8 text")
    assert uploads(fake) == []


def test_a_config_that_is_not_utf8_is_one_error_line(fake, tmp_path, capsys):
    (tmp_path / "repo-infra.json").write_bytes(b'{"checkmk_exchange_icon": "\xff"}')
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", "# Ceph\n") == 1
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].endswith("repo-infra.json is not UTF-8 text")
    assert uploads(fake) == []


@pytest.mark.parametrize("versions", [None, [], {"all": None}, {"all": {}}, {"all": ["0.4.2"]}])
def test_a_package_without_its_list_of_versions_posts_nothing(fake, tmp_path, capsys, versions):
    shape = pack()
    if versions is None:
        del shape["versions"]
    else:
        shape["versions"] = versions
    fake.packages["oposs-zpool-iostat"] = shape
    assert run(fake, tmp_path) == 1
    assert capsys.readouterr().out.splitlines() == [
        "::error::GET /p/oposs-zpool-iostat answered without the list of its versions"
    ]
    assert uploads(fake) == []


def test_a_site_error_with_a_newline_and_percent_stays_one_command(fake, tmp_path, capsys):
    fake.packages["oposs-zpool-iostat"] = pack()
    fake.upload_errors = {"mkp": "100% broken\r\n::notice::not a command"}
    assert run(fake, tmp_path) == 1
    assert capsys.readouterr().out.splitlines() == [
        "::error::the Exchange refused the upload: "
        "mkp: 100%25 broken%0D%0A::notice::not a command"
    ]


def test_the_name_splits_at_the_last_dash(fake, tmp_path):
    fake.packages["oposs-eltek-sp2"] = pack(7, "oposs-eltek-sp2", versions=())
    assert run(fake, tmp_path, "oposs_eltek_sp2-1.0.0.mkp", "1.0.0") == 0
    assert ("GET", "/p/oposs-eltek-sp2") in [(r["method"], r["path"]) for r in fake.requests]


def test_an_mkp_of_another_version_is_refused_before_login(fake, tmp_path, capsys):
    assert run(fake, tmp_path, version="0.4.3") == 1
    assert capsys.readouterr().out.startswith("::error::")
    assert fake.requests == []


def test_no_secret_appears_in_any_output(fake, tmp_path, capsys):
    fake.packages["oposs-zpool-iostat"] = pack()
    run(fake, tmp_path)
    run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", "# Ceph\n", {"checkmk_exchange_icon": "Storage"})
    run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", "# Ceph\n", {})
    run(fake, tmp_path, version="9")
    fake.remember_valid = False
    run(fake, tmp_path)
    captured = capsys.readouterr()
    shown = captured.out + captured.err
    assert "no longer logs in" in shown
    assert "eyJ" not in shown and SECRET not in shown
    for post in fake.requests:
        if post["path"] == "/two-factor/challenge" and post["body"]:
            assert post["body"]["code"] not in shown


REPO_URL = "https://github.com/oposs/cmk-oposs_ceph#readme"
ICON = {"checkmk_exchange_icon": "Storage"}


def section(title, size):
    """A README section of exactly size characters."""
    head = f"## {title}\n\n"
    return head + "x" * (size - len(head) - 1) + "\n"


def test_a_readme_of_the_limit_is_sent_whole(fake, tmp_path, capsys):
    readme = "# Ceph\n\n" + section("A", 5000 - len("# Ceph\n\n"))
    assert len(readme) == 5000
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", readme, ICON) == 0
    [post] = uploads(fake)
    assert post["body"]["description"] == readme
    assert "cut" not in capsys.readouterr().out


def test_a_long_readme_is_cut_at_the_last_heading_that_fits(fake, tmp_path, capsys):
    readme = "# Ceph\n\n" + section("A", 2000) + section("B", 2000) + section("C", 2000)
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", readme, ICON) == 0
    [post] = uploads(fake)
    sent = post["body"]["description"]
    kept = ("# Ceph\n\n" + section("A", 2000) + section("B", 2000)).rstrip()
    assert sent == kept + f"\n\nThe full README is on [GitHub]({REPO_URL}).\n"
    assert len(sent) <= 5000
    out = capsys.readouterr().out
    assert f"README.md cut at a heading to {len(sent)} of {len(readme)} characters" in out
    assert "as a new package oposs-ceph" in out


def test_a_heading_inside_a_code_block_is_no_place_to_cut(fake, tmp_path, capsys):
    block = "## Setup\n\n```sh\n" + "y" * 2500 + "\n## not a heading\n" + "y" * 2500 + "\n```\n"
    readme = "# Ceph\n\n" + section("A", 1000) + block + section("C", 3000)
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", readme, ICON) == 0
    [post] = uploads(fake)
    sent = post["body"]["description"]
    assert sent.startswith(("# Ceph\n\n" + section("A", 1000)).rstrip() + "\n\nThe full README")


def test_a_first_section_too_long_to_cut_is_refused(fake, tmp_path, capsys):
    readme = "# Ceph\n\n" + "z" * 6000 + "\n" + section("B", 100)
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", readme, ICON) == 1
    out = capsys.readouterr().out
    assert out.startswith("::error::")
    assert "5000" in out and "README.md" in out
    assert uploads(fake) == []


BLOB = "https://github.com/oposs/cmk-oposs_ceph/blob/abc123/"


def created_text(fake, tmp_path, readme):
    assert run(fake, tmp_path, "oposs_ceph-1.0.0.mkp", "1.0.0", readme, ICON) == 0
    [post] = uploads(fake)
    return post["body"]["description"]


def test_an_image_becomes_a_link_and_a_badge_its_link(fake, tmp_path, capsys):
    readme = (
        "# Ceph\n\n[![CI](https://x/badge.svg)](https://x/ci)\n\n"
        "![Overview](https://x/shot.png)\n"
    )
    assert created_text(fake, tmp_path, readme) == (
        "# Ceph\n\n[CI](https://x/ci)\n\n[Overview](https://x/shot.png)\n"
    )
    assert "2 images made links" in capsys.readouterr().out


def test_a_relative_link_points_at_the_release_commit(fake, tmp_path, capsys):
    readme = "# Ceph\n\nSee [LICENSE](LICENSE), [docs](./docs/a.md) and [top](#ceph).\n"
    assert created_text(fake, tmp_path, readme) == (
        f"# Ceph\n\nSee [LICENSE]({BLOB}LICENSE), [docs]({BLOB}docs/a.md) and [top](#ceph).\n"
    )
    assert "2 relative links made absolute" in capsys.readouterr().out


def test_autolinks_become_links_and_raw_tags_text(fake, tmp_path, capsys):
    readme = "# Ceph\n\nMail <tobi@oetiker.ch> or see <https://x/y>.\nService <device> (<serial>)\n"
    assert created_text(fake, tmp_path, readme) == (
        "# Ceph\n\nMail [tobi@oetiker.ch](mailto:tobi@oetiker.ch) or see [https://x/y](https://x/y).\n"
        "Service ‹device› (‹serial›)\n"
    )
    out = capsys.readouterr().out
    assert "2 autolinks made links" in out and "2 tags put in ‹ ›" in out


def test_one_change_is_named_in_the_singular(fake, tmp_path, capsys):
    created_text(fake, tmp_path, "# Ceph\n\nMail <tobi@oetiker.ch>.\n")
    assert "(1 autolink made a link)" in capsys.readouterr().out


def test_code_is_left_alone(fake, tmp_path, capsys):
    readme = "# Ceph\n\nRun `cat file` or:\n\n```sh\necho 2>&1 a < b ![a](b) [c](d)\n```\n"
    assert created_text(fake, tmp_path, readme) == readme
    assert "README.md adapted" not in capsys.readouterr().out


# The Exchange refuses a text with a tag in it, in code too: "The description
# field must not contain HTML markup" (cmk-oposs_cisco_temperature 0.5.2).


def test_a_tag_in_code_is_put_in_guillemets(fake, tmp_path, capsys):
    readme = (
        "# Ceph\n\nRun `cat <file>` or:\n\n```sh\nmkp install oposs_ceph-<version>.mkp\n"
        "grep '<<<oposs_ceph>>>' </dev/null\n```\n"
    )
    assert created_text(fake, tmp_path, readme) == (
        "# Ceph\n\nRun `cat ‹file›` or:\n\n```sh\nmkp install oposs_ceph-‹version›.mkp\n"
        "grep '‹‹‹oposs_ceph›››' ‹/dev/null\n```\n"
    )
    assert "4 tags put in ‹ ›" in capsys.readouterr().out


def test_an_escaped_tag_loses_its_backslash():
    assert adapt("a \\<b> c\n")[0] == "a ‹b› c\n"


def test_no_text_sent_holds_a_tag():
    readme = (
        "# T\n\n<b>x</b> <!-- c --> <javascript:x> [l](<https://x/y>) [m](<docs/my file.md>)\n"
        "[r]: <https://x/r>\n`<a>`\n```\n<i>\n```\n"
    )
    text = adapt(readme)[0]
    assert not re.search(r"<[A-Za-z/!?]", text), text


# The cases of the review of the proof fixes.


def adapt(text):
    return exchange._adapt(text, BLOB)


def test_an_angle_bracket_target_stays_one_link():
    assert adapt("[l](<https://x/y>) [t](<docs/my file.md>)\n")[0] == (
        f"[l](https://x/y) [t]({BLOB}docs/my%20file.md)\n"
    )


def test_a_fence_closes_only_with_its_own_kind():
    readme = "````markdown\n```\n<b>in code</b>\n````\nafter <b>x</b>\n~~~\n```\n<i>\n~~~\n"
    assert adapt(readme)[0] == (
        "````markdown\n```\n‹b›in code‹/b›\n````\nafter ‹b›x‹/b›\n~~~\n```\n‹i›\n~~~\n"
    )


def test_the_cut_does_not_land_inside_a_code_block():
    readme = "# T\n\n" + "a" * 100 + "\n## Code\n```\n~~~\n# inside\n" + "b" * 5000 + "\n```\n## Next\n"
    text, cut = exchange._description(readme, "https://x#readme")
    assert cut and text.startswith("# T\n\n" + "a" * 100 + "\n\nThe full README")


def test_reference_badges_images_and_definitions():
    readme = (
        "[![CI][badge]][ci] ![Shot][s] [Doc][d]\n\n"
        "[badge]: https://x/b.svg\n[ci]: https://x/ci\n[s]: shots/a.png\n[d]: <docs/x.md>\n"
    )
    text, counts = adapt(readme)
    assert text == (
        "[CI][ci] [Shot][s] [Doc][d]\n\n"
        f"[badge]: https://x/b.svg\n[ci]: https://x/ci\n[s]: {BLOB}shots/a.png\n[d]: {BLOB}docs/x.md\n"
    )
    assert counts["images"] == 2 and counts["links"] == 2


def test_a_link_with_another_scheme_becomes_its_text():
    text, counts = adapt("[f](ftp://x/y) and <ftp://x/z>\n")
    assert text == "f and ‹ftp://x/z›\n"
    assert counts["text"] == 1 and counts["links"] == 0


def test_a_parent_path_keeps_the_commit():
    assert adapt("[t](../x.md)\n")[0] == f"[t]({BLOB}x.md)\n"


def test_an_html_comment_is_removed():
    text, counts = adapt("a <!-- hidden --> b\n")
    assert text == "a  b\n" and counts["comments"] == 1
