"""ri-release-perl-mkpl-tarball (D41): the CPAN tarball built before the merge (D28)."""

import pathlib
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIECE = ROOT / ".github/workflows/ri-release-perl-mkpl-tarball.yml"


def _doc():
    return yaml.safe_load(PIECE.read_text(encoding="utf-8"))


def _job():
    return _doc()["jobs"]["release-perl-mkpl-tarball"]


def test_the_tarball_piece_takes_the_release_build_inputs():
    inputs = _doc()[True]["workflow_call"]["inputs"]  # PyYAML reads `on` as true
    assert set(inputs) == {"version", "ref", "repository"}
    assert inputs["version"]["required"] is True
    assert inputs["ref"]["required"] is True
    assert inputs["repository"]["required"] is False
    assert inputs["repository"]["default"] == "${{ github.repository }}"
    assert _doc()["permissions"] == {"contents": "read"}
    assert "permissions" not in _job()


def test_the_job_builds_at_ref_like_ci_and_then_runs_make_dist():
    steps = _job()["steps"]
    assert steps[0]["uses"] == "actions/checkout@v7"
    assert steps[0]["with"] == {"repository": "${{ inputs.repository }}",
                                "ref": "${{ inputs.ref }}"}
    assert steps[1]["uses"] == "shogo82148/actions-setup-perl@v1"
    assert steps[2]["run"] == "perl Makefile.PL"
    assert steps[3]["name"] == "Prepare the tree (D39)"
    assert "make thirdparty" in steps[4]["run"]
    assert steps[5]["run"] == "make dist"
    assert steps[6]["name"] == "Locate the tarball"
    assert steps[6]["env"] == {"VERSION": "${{ inputs.version }}"}
    upload = steps[7]
    assert upload["uses"] == "actions/upload-artifact@v7"
    assert upload["with"] == {"name": "release-asset-source",
                              "path": "${{ runner.temp }}/release-asset-source/",
                              "if-no-files-found": "error"}
    assert len(steps) == 8


def test_the_job_restores_no_cache():
    # The release is built from its own downloads, not from a cache that a
    # CI run on another branch saved.
    assert not [s for s in _job()["steps"] if "actions/cache" in s.get("uses", "")]


def test_the_header_names_the_artifact_and_the_asset_pattern():
    text = PIECE.read_text(encoding="utf-8")
    assert ("# Produces: The artifact release-asset-source (`*.tar.gz`); "
            "list `*.tar.gz` in release_assets.\n") in text


def _locate(tmp_path, tarballs, version="0.62.3"):
    """Run the job's Locate step in a directory holding `tarballs`."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    script = next(s["run"] for s in _job()["steps"] if s.get("name") == "Locate the tarball")
    work, temp = tmp_path / "src", tmp_path / "runner-temp"
    work.mkdir()
    temp.mkdir()
    for name in tarballs:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("x")
    proc = subprocess.run([bash, "-c", script], cwd=work, capture_output=True, text=True,
                          env={"RUNNER_TEMP": str(temp), "VERSION": version,
                               "PATH": "/usr/bin:/bin"})
    out = temp / "release-asset-source"
    moved = sorted(p.name for p in out.glob("*")) if out.is_dir() else []
    return proc, moved, sorted(p.name for p in work.glob("*"))


def test_the_job_uploads_exactly_one_tarball(tmp_path):
    proc, moved, left = _locate(tmp_path, ["CallBackery-0.62.3.tar.gz"])
    assert proc.returncode == 0, proc.stderr
    assert moved == ["CallBackery-0.62.3.tar.gz"]
    assert left == []


def test_the_job_ignores_tarballs_below_the_source_root(tmp_path):
    # make thirdparty leaves the tarballs cpanm fetched under thirdparty/.
    proc, moved, _ = _locate(tmp_path, ["CallBackery-0.62.3.tar.gz",
                                        "thirdparty/work/Mojolicious-9.39.tar.gz"])
    assert proc.returncode == 0, proc.stderr
    assert moved == ["CallBackery-0.62.3.tar.gz"]


@pytest.mark.parametrize("tarballs,message", [
    ([], "make dist produced no tarball"),
    (["A-0.62.3.tar.gz", "B-0.62.3.tar.gz"], "more than one tarball in the source root"),
    (["CallBackery-0.62.2.tar.gz"],
     "unexpected tarball name: 'CallBackery-0.62.2.tar.gz', expected <name>-0.62.3.tar.gz"),
    (["Call Backery-0.62.3.tar.gz"], "unexpected tarball name: 'Call Backery-0.62.3.tar.gz'"),
    (["CallBackery-10.62.3.tar.gz"], "unexpected tarball name"),
])
def test_the_job_refuses_a_missing_extra_or_misnamed_tarball(tmp_path, tarballs, message):
    proc, moved, _ = _locate(tmp_path, tarballs)
    assert proc.returncode == 1 and message in proc.stderr, proc.stderr
    assert moved == []


def test_a_tarball_of_another_version_names_version_files(tmp_path):
    proc, _, _ = _locate(tmp_path, ["CallBackery-0.62.2.tar.gz"])
    assert "version_files" in proc.stderr
