"""ri-publish-checkmk-exchange (D42): the release MKP uploaded to the Checkmk Exchange.

The steps' own shell runs here with `gh` replaced by a stand-in that answers
from JSON fixtures through the real jq, and serves README.md and
.github/repo-infra.json from a fixture tree, 404 for a file the tree lacks.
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
PIECE = ROOT / ".github/workflows/ri-publish-checkmk-exchange.yml"
BLOCK = "publish-checkmk-exchange"
CHECK = "Check the Exchange credentials"
FETCH = "Fetch the MKP, README and config of the release"
UPLOAD = "Upload to the Checkmk Exchange"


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
    assert set(call["secrets"]) == {"CHECKMK_EXCHANGE_REMEMBER", "CHECKMK_EXCHANGE_TOTP"}
    assert all(s["required"] is True and s["description"] for s in call["secrets"].values())
    assert "outputs" not in call


def test_it_reads_only():
    # The release is published by the time the job runs.
    assert workflow()["permissions"] == {"contents": "read"}
    assert job()["permissions"] == {"contents": "read"}


def test_the_call_snippet_runs_after_finalize():
    text = PIECE.read_text(encoding="utf-8")
    assert "#     needs: [publish, finalize]\n" in text
    assert ("#     if: needs.publish.outputs.release_id != '' && "
            "needs.publish.outputs.checkmk_exchange != 'false'\n") in text
    assert ("#       CHECKMK_EXCHANGE_TOTP: ${{ secrets.CHECKMK_EXCHANGE_TOTP }}\n"
            in text)
    assert "needs" not in job() and "if" not in job()


def test_a_caller_with_the_job_after_finalize_has_no_closing_problem():
    publish = {"uses": "./.github/workflows/ri-publish-tag.yml"}
    finalize = {"needs": ["publish"]}
    exchange = {"uses": "./.github/workflows/ri-publish-checkmk-exchange.yml",
                "needs": ["publish", "finalize"]}
    docs = {"release-publish.yml": {"jobs": {
        "publish": publish, "finalize": finalize, "checkmk-exchange": exchange}}}
    assert callers.closing_problems(docs) == []


def test_the_secrets_reach_only_the_check_and_the_upload():
    holders = [s.get("name") for s in job()["steps"]
               if "secrets." in json.dumps(s)]
    assert holders == [CHECK, UPLOAD]
    for name in holders:
        assert "secrets." not in step(name)["run"], name


def test_the_script_is_run_isolated_from_the_pinned_library():
    steps = job()["steps"]
    checkouts = [s for s in steps if s.get("uses", "").startswith("actions/checkout")]
    assert checkouts == [{
        "uses": "actions/checkout@v7",
        "with": {
            "repository": "${{ job.workflow_repository }}",
            "ref": "${{ job.workflow_sha }}",
            "path": ".repo-infra",
            "sparse-checkout": ".github/workflows/lib",
        },
    }]
    assert steps.index(checkouts[0]) < steps.index(step(UPLOAD))
    assert ("python3 -I .repo-infra/.github/workflows/lib/checkmk_exchange.py"
            in step(UPLOAD)["run"])


def test_the_upload_hands_the_fetched_files_to_the_script():
    env = step(UPLOAD)["env"]
    assert env["MKP"] == "${{ steps.fetch.outputs.mkp }}"
    assert env["VERSION"] == "${{ steps.fetch.outputs.version }}"
    assert env["README"] == "${{ steps.fetch.outputs.readme }}"
    assert env["CONFIG"] == "${{ steps.fetch.outputs.config }}"
    assert env["HEAD"] == "${{ inputs.head }}"
    assert "CHECKMK_EXCHANGE_URL" not in env
    script = step(UPLOAD)["run"]
    for option in ('--mkp "$MKP"', '--version "$VERSION"', '--head "$HEAD"',
                   '--readme "$README"', '--config "$CONFIG"'):
        assert option in script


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


@pytest.mark.parametrize("remember,code,named", [
    ("", "JBSWY3DPEHPK3PXP", ["CHECKMK_EXCHANGE_REMEMBER"]),
    ("remember_web=abc", "", ["CHECKMK_EXCHANGE_TOTP"]),
    ("", "", ["CHECKMK_EXCHANGE_REMEMBER", "CHECKMK_EXCHANGE_TOTP"]),
])
def test_an_empty_secret_fails_the_job_and_is_named(tmp_path, remember, code, named):
    proc = _run(tmp_path, CHECK,
                {"CHECKMK_EXCHANGE_REMEMBER": remember, "CHECKMK_EXCHANGE_TOTP": code})
    assert proc.returncode == 1
    errors = [line for line in proc.stdout.splitlines() if line.startswith("::error::")]
    assert [e.split()[2] for e in errors] == named


def test_set_secrets_pass_the_check(tmp_path):
    proc = _run(tmp_path, CHECK, {"CHECKMK_EXCHANGE_REMEMBER": "remember_web=abc",
                                  "CHECKMK_EXCHANGE_TOTP": "JBSWY3DPEHPK3PXP"})
    assert proc.returncode == 0, proc.stdout


# `gh api [--paginate] [-H h] <path> [--jq expr]`: the release and its asset list
# come from fixtures, filtered by the real jq; an asset download prints
# "bytes of <id>"; a contents path asks for the raw file and prints the file of
# that path under $FIXTURES/contents, or fails as gh does on a 404 ($MISSING
# replaces the 404 by another status); $ASSETS_FAIL makes the asset listing fail.
GH = r'''
jq_expr=''; accept=''
while [ $# -gt 0 ]; do
  case "$1" in
    api|--paginate) ;;
    -H) shift; accept="$1" ;;
    --jq) shift; jq_expr="$1" ;;
    *) path="$1" ;;
  esac
  shift
done
echo "$path" >> "$FIXTURES/gh.log"
case "$path" in
  */contents/*)
    [ "$accept" = "Accept: application/vnd.github.raw" ] || { echo "not raw" >&2; exit 2; }
    file="$FIXTURES/contents/${path#*/contents/}"
    file="${file%%\?ref=*}"
    if [ -f "$file" ]; then cat "$file"; exit 0; fi
    echo '{"message":"Not Found","status":"404"}'
    echo "gh: ${MISSING:-Not Found (HTTP 404)}" >&2
    exit 1 ;;
  */releases/assets/*) printf 'bytes of %s' "${path##*/}"; exit 0 ;;
  */assets)
    if [ -n "${ASSETS_FAIL:-}" ]; then echo "gh: $ASSETS_FAIL" >&2; exit 1; fi
    json="$FIXTURES/assets.json" ;;
  */releases/*) json="$FIXTURES/release.json" ;;
esac
jq -r "$jq_expr" "$json"
'''

README = "# Ceph\n\nMonitors Ceph.\n"
CONFIG = '{"checkmk_exchange_icon": "Storage"}\n'


def _fetch(tmp_path, assets, tag="v1.2.0", files=None, missing=None, assets_fail=None):
    if shutil.which("jq") is None:
        pytest.skip("jq is not installed")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "release.json").write_text(json.dumps({"id": 7, "tag_name": tag, "draft": False}))
    (fixtures / "assets.json").write_text(json.dumps(
        [{"id": 100 + i, "name": name} for i, name in enumerate(assets)]))
    for path, text in (files or {}).items():
        target = fixtures / "contents" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    env = {"GH_TOKEN": "t", "RELEASE_ID": "7", "HEAD": "abc123", "FIXTURES": str(fixtures)}
    if missing:
        env["MISSING"] = missing
    if assets_fail:
        env["ASSETS_FAIL"] = assets_fail
    proc = _run(tmp_path, FETCH, env, {"gh": GH})
    proc.gh = (fixtures / "gh.log").read_text().split() if (fixtures / "gh.log").exists() else []
    return proc


def test_the_one_mkp_readme_and_config_are_fetched(tmp_path):
    proc = _fetch(tmp_path, ["oposs_ceph-1.2.0.mkp", "CHANGES.md"],
                  files={"README.md": README, ".github/repo-infra.json": CONFIG})
    assert proc.returncode == 0, proc.stderr
    where = proc.temp / "checkmk-exchange"
    assert proc.outputs == {
        "mkp": str(where / "oposs_ceph-1.2.0.mkp"),
        "version": "1.2.0",
        "readme": str(where / "README.md"),
        "config": str(where / "repo-infra.json"),
    }
    assert pathlib.Path(proc.outputs["mkp"]).read_text() == "bytes of 100"
    assert pathlib.Path(proc.outputs["readme"]).read_text() == README
    assert pathlib.Path(proc.outputs["config"]).read_text() == CONFIG
    assert proc.gh == ["repos/oposs/demo/releases/7", "repos/oposs/demo/releases/7/assets",
                       "repos/oposs/demo/releases/assets/100",
                       "repos/oposs/demo/contents/README.md?ref=abc123",
                       "repos/oposs/demo/contents/.github/repo-infra.json?ref=abc123"]


@pytest.mark.parametrize("assets,message", [
    ([], "the release v1.2.0 carries no .mkp"),
    (["CHANGES.md"], "the release v1.2.0 carries no .mkp"),
    (["oposs_ceph-1.2.0.mkp", "oposs_rgw-1.2.0.mkp"], "carries more than one .mkp"),
    (["oposs_ceph-1.1.0.mkp"],
     "unexpected MKP name: 'oposs_ceph-1.1.0.mkp', expected <name>-1.2.0.mkp"),
    (["oposs ceph-1.2.0.mkp"],
     "unexpected MKP name: 'oposs ceph-1.2.0.mkp', expected <name>-1.2.0.mkp"),
])
def test_a_release_without_exactly_one_mkp_of_its_version_uploads_nothing(
        tmp_path, assets, message):
    proc = _fetch(tmp_path, assets, files={"README.md": README})
    assert proc.returncode == 1 and message in proc.stderr, proc.stderr
    assert "mkp" not in proc.outputs
    assert not any("/releases/assets/" in p for p in proc.gh)


def test_a_failing_asset_listing_fails_the_fetch_as_itself(tmp_path):
    proc = _fetch(tmp_path, ["oposs_ceph-1.2.0.mkp"], assets_fail="Server Error (HTTP 502)")
    assert proc.returncode == 1
    assert "HTTP 502" in proc.stderr, proc.stderr
    assert "carries no .mkp" not in proc.stderr
    assert "mkp" not in proc.outputs
    assert not any("/releases/assets/" in p for p in proc.gh)


def test_a_repository_without_readme_or_config_still_fetches_the_mkp(tmp_path):
    proc = _fetch(tmp_path, ["oposs_ceph-1.2.0.mkp"])
    assert proc.returncode == 0, proc.stderr
    where = proc.temp / "checkmk-exchange"
    assert proc.outputs["mkp"] == str(where / "oposs_ceph-1.2.0.mkp")
    assert proc.outputs["readme"] == str(where / "README.md")
    assert proc.outputs["config"] == str(where / "repo-infra.json")
    assert not (where / "README.md").exists()
    assert not (where / "repo-infra.json").exists()


def test_a_contents_error_other_than_404_fails_the_fetch(tmp_path):
    proc = _fetch(tmp_path, ["oposs_ceph-1.2.0.mkp"], missing="Server Error (HTTP 502)")
    assert proc.returncode == 1
    assert "README.md" in proc.stderr and "HTTP 502" in proc.stderr, proc.stderr
    assert "readme" not in proc.outputs
