"""ri-publish-cpan (D41): the release tarball uploaded to PAUSE.

The steps' own shell runs here, with `gh` and `cpan-upload` replaced by
stand-ins: `gh` answers from JSON fixtures through the real jq, and
`cpan-upload` records its arguments and its config file and answers as PAUSE
would.
"""

import json
import os
import pathlib
import shutil
import stat
import subprocess

import pytest
import yaml

from repo_infra import callers

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIECE = ROOT / ".github/workflows/ri-publish-cpan.yml"
BLOCK = "publish-cpan"
PASSWORD = "s3cret pass"


def workflow():
    return yaml.safe_load(PIECE.read_text(encoding="utf-8"))


def job():
    return workflow()["jobs"][BLOCK]


def step(name):
    return next(s for s in job()["steps"] if s.get("name") == name)


def test_the_piece_declares_its_one_job():
    assert list(workflow()["jobs"]) == [BLOCK]


def test_the_interface_is_release_id_head_and_two_required_secrets():
    call = workflow()[True]["workflow_call"]  # PyYAML reads `on` as true
    assert set(call["inputs"]) == {"release_id", "head"}
    assert all(i["required"] is True and i["type"] == "string"
               for i in call["inputs"].values())
    assert set(call["secrets"]) == {"PAUSE_USER", "PAUSE_PASSWORD"}
    assert all(s["required"] is True and s["description"] for s in call["secrets"].values())
    assert "outputs" not in call


def test_it_can_see_the_draft():
    # A token that cannot push cannot see a draft release or its assets.
    assert workflow()["permissions"] == {"contents": "read"}
    assert job()["permissions"] == {"contents": "write"}


def test_the_call_snippet_waits_for_publish_and_honours_the_guard():
    text = PIECE.read_text(encoding="utf-8")
    assert "#     needs: [publish]\n" in text
    assert "#     if: needs.publish.outputs.release_id != ''\n" in text
    assert "#       PAUSE_PASSWORD: ${{ secrets.PAUSE_PASSWORD }}\n" in text
    assert "needs" not in job() and "if" not in job()


def test_a_failed_upload_keeps_the_release_a_draft():
    publish = {"uses": "./.github/workflows/ri-publish-tag.yml"}
    cpan = {"uses": "./.github/workflows/ri-publish-cpan.yml", "needs": ["publish"]}
    docs = {"release-publish.yml": {"jobs": {
        "publish": publish, "cpan": cpan, "finalize": {"needs": ["publish"]}}}}
    found = callers.closing_problems(docs)
    assert found and "finalize does not need cpan" in found[0][1]
    docs["release-publish.yml"]["jobs"]["finalize"]["needs"] = ["publish", "cpan"]
    assert callers.closing_problems(docs) == []


def test_the_secrets_reach_only_the_steps_that_need_them():
    holders = [s.get("name") for s in job()["steps"]
               if "secrets." in json.dumps(s)]
    assert holders == ["Check the PAUSE credentials", "Upload to PAUSE"]
    for name in holders:
        assert "secrets." not in step(name)["run"], name


def test_the_uploader_is_installed_without_a_cache():
    setup = next(s for s in job()["steps"]
                 if s.get("uses") == "shogo82148/actions-setup-perl@v1")
    assert setup["with"]["install-modules"] == "CPAN::Uploader"
    assert setup["with"]["enable-modules-cache"] is False


def test_the_upload_never_runs_verbose_and_never_passes_the_password_as_an_option():
    script = step("Upload to PAUSE")["run"]
    upload = next(line for line in script.splitlines() if "cpan-upload " in line)
    assert "--verbose" not in upload and " -v" not in upload
    assert "--password" not in upload and " -p " not in upload


# --- running the steps --------------------------------------------------------

def _bash():
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    return bash


def _stub(directory, name, body):
    path = directory / name
    path.write_text("#!/bin/bash\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _run(tmp_path, name, env, stubs=None):
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir(exist_ok=True)
    for stub, body in (stubs or {}).items():
        _stub(stub_dir, stub, body)
    temp = tmp_path / "runner-temp"
    temp.mkdir(exist_ok=True)
    output = tmp_path / "github-output"
    output.touch()
    full = {"PATH": "%s:%s" % (stub_dir, os.environ["PATH"]), "RUNNER_TEMP": str(temp),
            "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "oposs/demo", **env}
    proc = subprocess.run([_bash(), "-e", "-c", step(name)["run"]], cwd=tmp_path, env=full,
                          capture_output=True, text=True, timeout=60)
    proc.outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    proc.temp = temp
    return proc


@pytest.mark.parametrize("user,password,named", [
    ("", PASSWORD, ["PAUSE_USER"]),
    ("OETIKER", "", ["PAUSE_PASSWORD"]),
    ("", "", ["PAUSE_USER", "PAUSE_PASSWORD"]),
])
def test_an_empty_secret_fails_the_job_and_is_named(tmp_path, user, password, named):
    proc = _run(tmp_path, "Check the PAUSE credentials",
                {"PAUSE_USER": user, "PAUSE_PASSWORD": password})
    assert proc.returncode == 1
    errors = [line for line in proc.stdout.splitlines() if line.startswith("::error::")]
    assert [e.split()[2] for e in errors] == named


def test_set_secrets_pass_the_check(tmp_path):
    proc = _run(tmp_path, "Check the PAUSE credentials",
                {"PAUSE_USER": "OETIKER", "PAUSE_PASSWORD": PASSWORD})
    assert proc.returncode == 0, proc.stdout


# `gh api [--paginate] [-H h] <path> [--jq expr]`: the release and its asset list
# come from fixtures, filtered by the real jq; an asset download prints
# "bytes of <id>".
GH = r'''
args=(); jq_expr=''
while [ $# -gt 0 ]; do
  case "$1" in
    api|--paginate) ;;
    -H) shift ;;
    --jq) shift; jq_expr="$1" ;;
    *) path="$1" ;;
  esac
  shift
done
echo "$path" >> "$FIXTURES/gh.log"
if [ -n "${GH_FAIL:-}" ] && [[ "$path" == $GH_FAIL ]]; then
  echo "HTTP 502: Bad Gateway" >&2; exit 1
fi
case "$path" in
  */releases/assets/*) printf 'bytes of %s' "${path##*/}"; exit 0 ;;
  */assets) json="$FIXTURES/assets.json" ;;
  */releases/*) json="$FIXTURES/release.json" ;;
esac
jq -r "$jq_expr" "$json"
'''


def _fetch(tmp_path, assets, tag="v0.62.3", fail=""):
    if shutil.which("jq") is None:
        pytest.skip("jq is not installed")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "release.json").write_text(json.dumps({"id": 7, "tag_name": tag, "draft": True}))
    (fixtures / "assets.json").write_text(json.dumps(
        [{"id": 100 + i, "name": name} for i, name in enumerate(assets)]))
    proc = _run(tmp_path, "Fetch the tarball from the draft release",
                {"GH_TOKEN": "t", "RELEASE_ID": "7", "FIXTURES": str(fixtures), "GH_FAIL": fail},
                {"gh": GH})
    proc.gh = (fixtures / "gh.log").read_text().split() if (fixtures / "gh.log").exists() else []
    return proc


def test_the_one_tarball_of_the_release_is_fetched_by_asset_id(tmp_path):
    proc = _fetch(tmp_path, ["CallBackery-0.62.3.tar.gz", "CallBackery-0.62.3.zip"])
    assert proc.returncode == 0, proc.stderr
    path = pathlib.Path(proc.outputs["file"])
    assert path == proc.temp / "cpan" / "CallBackery-0.62.3.tar.gz"
    assert path.read_text() == "bytes of 100"
    assert proc.gh == ["repos/oposs/demo/releases/7", "repos/oposs/demo/releases/7/assets",
                       "repos/oposs/demo/releases/assets/100"]


@pytest.mark.parametrize("assets,message", [
    ([], "the release v0.62.3 carries no .tar.gz"),
    (["CHANGES.md"], "the release v0.62.3 carries no .tar.gz"),
    (["A-0.62.3.tar.gz", "B-0.62.3.tar.gz"], "carries more than one .tar.gz"),
    (["CallBackery-0.62.2.tar.gz"],
     "unexpected tarball name: 'CallBackery-0.62.2.tar.gz', expected <name>-0.62.3.tar.gz"),
])
def test_a_release_without_exactly_one_tarball_of_its_version_uploads_nothing(
        tmp_path, assets, message):
    proc = _fetch(tmp_path, assets)
    assert proc.returncode == 1 and message in proc.stderr, proc.stderr
    assert "file" not in proc.outputs
    assert not any("/releases/assets/" in p for p in proc.gh)


def test_a_failed_asset_listing_fails_the_job_as_itself(tmp_path):
    proc = _fetch(tmp_path, ["CallBackery-0.62.3.tar.gz"], fail="*/assets")
    assert proc.returncode != 0
    assert "HTTP 502: Bad Gateway" in proc.stderr
    assert "carries no .tar.gz" not in proc.stderr, proc.stderr
    assert "file" not in proc.outputs


# The stand-in for cpan-upload records its arguments and the config file it was
# given, then answers as CPAN::Uploader does for PAUSE's status in $PAUSE_STATUS.
CPAN_UPLOAD = r'''
printf '%s\n' "$@" > "$RECORD/args"
conf="$2"
cp "$conf" "$RECORD/conf"
stat -c %a "$conf" > "$RECORD/mode"
case "$PAUSE_STATUS" in
  200) echo "registering upload with PAUSE web server"; exit 0 ;;
  *) echo "registering upload with PAUSE web server"
     echo "request failed with error code $PAUSE_STATUS" >&2
     echo "  Message: Conflict" >&2
     exit 255 ;;
esac
'''


def _upload(tmp_path, status):
    record = tmp_path / "record"
    record.mkdir()
    tarball = tmp_path / "CallBackery-0.62.3.tar.gz"
    tarball.write_text("x")
    proc = _run(tmp_path, "Upload to PAUSE",
                {"FILE": str(tarball), "HEAD": "abc123", "PAUSE_USER": "OETIKER",
                 "PAUSE_PASSWORD": PASSWORD, "PAUSE_STATUS": str(status),
                 "RECORD": str(record)},
                {"cpan-upload": CPAN_UPLOAD})
    proc.record = record
    return proc


def test_the_upload_hands_the_password_over_in_a_private_config_file(tmp_path):
    proc = _upload(tmp_path, 200)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (proc.record / "args").read_text().splitlines()
    assert args == ["--config", str(proc.temp / "pause.conf"),
                    str(tmp_path / "CallBackery-0.62.3.tar.gz")]
    assert (proc.record / "conf").read_text() == "user OETIKER\npassword %s\n" % PASSWORD
    assert (proc.record / "mode").read_text().strip() == "600"
    assert PASSWORD not in proc.stdout + proc.stderr
    assert "::notice::CallBackery-0.62.3.tar.gz (built from abc123) uploaded to PAUSE" in proc.stdout


def test_a_file_pause_already_holds_counts_as_uploaded(tmp_path):
    proc = _upload(tmp_path, 409)
    assert proc.returncode == 0, proc.stdout
    assert ("::notice::PAUSE already holds CallBackery-0.62.3.tar.gz for OETIKER"
            in proc.stdout)


@pytest.mark.parametrize("status", [401, 500])
def test_any_other_refusal_fails_the_job(tmp_path, status):
    proc = _upload(tmp_path, status)
    assert proc.returncode == 1
    assert "request failed with error code %d" % status in proc.stdout
    assert "::error::cpan-upload could not upload CallBackery-0.62.3.tar.gz" in proc.stdout
