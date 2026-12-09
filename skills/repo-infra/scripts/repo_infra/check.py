"""check (D30): the state of every piece, the callers, the config and the
administration items.

It reports and never writes, and it never refuses a repository because
nothing matched it: choosing pieces is the AI's judgement. A piece is
identified by its bytes against every published version, never by its
marker: the marker says which version a file claims to be, the bytes say
whether it is one.
"""

import hashlib
import json
import pathlib
import posixpath
import re
import tomllib
from collections import namedtuple

from . import callers, fragments
from .markers import parse_markers
from .pieces import (
    ASSETS,
    DIRECTORY,
    ECOSYSTEMS,
    load_pieces,
    load_published,
    published_base,
    render,
)
from .report import Item

PieceState = namedtuple("PieceState", "state installed edited")

CONFIG = ".github/repo-infra.json"
# What the borrowed release machinery reads (release-pr.yml, lib/*.js), and
# the exceptions the shape review reads (D32), and the command the pieces run
# before their first make (D39), and the icon label of a new Exchange package (D42).
KEYS = ("version_files", "release_assets", "release_files", "gitea_packages",
        "moving_major_tag", "rust", "exceptions", "dependabot", "prepare",
        "checkmk_exchange_icon")
OBSOLETE = ("ecosystems", "ci", "ci_local", "publish", "build", "publish_local",
            "release_build", "release_build_local", "answers")
# D30 removed `skip`; D32 gave its purpose to `exceptions`, keyed by rule id.
RENAMED = {"skip": "exceptions"}
SCANNED = (".github", "build", "m4")
REQUIRED_WORKFLOWS = ("ci.yml", "changelog.yml")
# D33: pieces that left the store, and how a consumer's copy of each is found.
RETIRED = {"changelog": ".github/workflows/changelog.yml",
           "release-pr": ".github/workflows/release-pr.yml",
           "ri-ci-lib": ".github/workflows/ri-ci-lib.yml"}
LIBRARY = "workflow-lib"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


# Files installed by repo-infra v0.3.1 carry ` sha256=<hex>` on the first line
# that is a marker (line 2 when the file starts with `name:`). The bytes of the
# published version have no such suffix. The marker pattern mirrors markers.py.
_MARKER_LINE = re.compile(
    rb"^\s*(?:#|//|--|dnl\b)\s*repo-infra:\s+[a-z0-9][a-z0-9-]*\s+v\d+(?:\s.*)?$")
_STAMP = re.compile(rb" sha256=[0-9a-f]+(?=\r?$)")


def unstamped(data):
    lines = data.split(b"\n")
    for i, line in enumerate(lines):
        if _MARKER_LINE.match(line.rstrip(b"\r")):
            lines[i] = _STAMP.sub(b"", line, count=1)
            break
    return b"\n".join(lines)


def piece_state(repo_root, piece, history):
    root = pathlib.Path(repo_root)
    paths = sorted(set(history) | set(piece.files))
    installed = {p: unstamped((root / p).read_bytes()) for p in paths if (root / p).is_file()}
    if not installed:
        return PieceState("absent", None, [])
    versions, edited = {}, []
    for path, data in installed.items():
        digest = _digest(published_base(piece.name, data))
        matches = [v for v, d in history.get(path, {}).items() if d == digest]
        if matches:
            versions[path] = max(matches)
        else:
            edited.append(path)
    if edited:
        markers = parse_markers(installed[edited[0]].decode("utf-8", errors="replace"))
        claimed = next((m.version for m in markers if m.asset == piece.name), None)
        return PieceState("edited", claimed, edited)
    # The bytes too: a dependabot file of the current version can list the
    # ecosystems of other callers (#92).
    current = (set(installed) == set(piece.files)
               and all(versions[p] == piece.version
                       and installed[p] == piece.files[p].encode("utf-8")
                       for p in piece.files))
    return PieceState("current" if current else "outdated", min(versions.values()), [])


def is_home(repo_root):
    """True in repo-infra itself, the repository that ships the pieces (D33):
    its pieces are local and called through ./, and its library is the
    library."""
    return (pathlib.Path(repo_root) / "skills/repo-infra/assets/manifest.json").is_file()


def missing_dependencies(pieces, states, called=None, built=frozenset()):
    """[(dependency, user)] for each requirement no piece meets. Without
    `called` only the installed pieces use others and a remote alternative
    counts as met: apply passes nothing, so it never tries to install a remote
    piece. With the remote pieces the callers call (D-a), those use others
    too, and a remote alternative is met only when it is called. A user in
    `built` waits for the project's own archive build (#150), which meets a
    requirement of remote pieces only."""
    users = [name for name, state in sorted(states.items()) if state.state != "absent"]
    if called is not None:
        users = sorted(set(users) | set(called))

    def met(dep):
        if dep in states:
            return states[dep].state != "absent"
        return called is None or dep in called

    found = {}
    for name in users:
        for alternatives in pieces[name].requires:
            if name in built and all(pieces[dep].remote for dep in alternatives):
                continue
            if not any(met(dep) for dep in alternatives):
                found.setdefault(alternatives[0], name)
    return sorted(found.items())


def edited_detail(piece, state):
    files = ", ".join(state.edited)
    if state.installed and state.installed > piece.version:
        return (f"{files} says v{state.installed}, newer than this plugin's "
                f"v{piece.version}; update the plugin")
    if state.installed == piece.version:
        # A finished --from merge ends here. apply writes no file that claims
        # the current version, so the way back to published bytes is to
        # remove the file and install the piece again.
        return (f"{files} claims v{piece.version}, the current version, but matches no "
                f"published version of {piece.name}. Pieces are used as published: move "
                f"the change into a caller, then delete {files} and run "
                f"`apply --item {piece.name}` to restore it")
    return (f"{files} matches no published version of {piece.name}. Pieces are used as "
            "published: move the change into a caller. apply stops here with the files "
            "for a hand merge")


def unknown_items(repo_root, pieces):
    root = pathlib.Path(repo_root)
    items = []
    for top in SCANNED:
        base = root / top
        if not base.is_dir():
            continue
        for path in sorted(p for p in base.rglob("*") if p.is_file()):
            try:
                markers = parse_markers(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, OSError):
                continue
            # A retired piece is the v1 layout, layout_items' to report (D33).
            if (markers and markers[0].asset not in pieces
                    and markers[0].asset not in RETIRED and markers[0].asset != LIBRARY):
                first = markers[0]
                items.append(Item(
                    "pieces", first.asset, "unknown",
                    f"{path.relative_to(root).as_posix()} carries `repo-infra: {first.asset} "
                    f"v{first.version}` and repo-infra ships no such piece. A file of the "
                    "assembled standard (ci, release-build, release-publish) is a caller "
                    "now: rewrite it from references/onboarding.md"))
    return items


def layout_items(repo_root, pieces):
    """The files of the v1 layout (D30) in a consumer (D33): copies of the
    pieces it now calls, the library they load from repo-infra, and the
    retired pieces."""
    root = pathlib.Path(repo_root)
    items = []
    for name, piece in sorted(pieces.items()):
        if piece.remote and (root / piece.target).is_file():
            items.append(Item("pieces", name, "outdated",
                              f"{piece.target} is a copy (v1 layout); repositories call "
                              f"{piece.uses}. Run apply to migrate (D33)"))
    if (root / ".github/workflows/lib").is_dir():
        items.append(Item("pieces", LIBRARY, "outdated",
                          ".github/workflows/lib/ is a copy of the library (v1 layout); the "
                          "pieces load it from repo-infra. Run apply to migrate (D33)"))
    for name, path in RETIRED.items():
        target = root / path
        if not target.is_file():
            continue
        markers = parse_markers(target.read_text(encoding="utf-8", errors="replace"))
        # changelog.yml and release-pr.yml are callers in v2 and carry no
        # marker; ri-ci-lib.yml has no v2 form at all.
        if name == "ri-ci-lib" or (markers and markers[0].asset == name):
            fate = ("repositories no longer test a library of their own"
                    if name == "ri-ci-lib" else "it is a caller now")
            items.append(Item("pieces", name, "outdated",
                              f"{path} is the v1 {name} piece; {fate}. Run apply to "
                              "migrate (D33)"))
    return items


def core_call_items(docs, pieces):
    """A core remote piece is used by calling it (D33). Before D33 an absent
    core piece read missing and apply installed it."""
    return [Item("pieces", name, "missing",
                 f"no workflow calls it; every repository calls {piece.uses} "
                 "(see its Call: in the catalogue)")
            for name, piece in sorted(pieces.items())
            if piece.remote and piece.core
            and not callers.calls(docs, pathlib.PurePosixPath(piece.target).name)]


def _calls(docs, pieces):
    """(piece, directory) for each job of `docs` that calls a remote piece of
    the calling repository, through ./ or at @v2 (D33). A call that passes
    `repository` builds another repository's code: repo-infra's
    gate-mtuspy.yml calls ri-ci-rust for mtuspy. `directory` is "." for the
    top level."""
    for name, directory, _all_jobs, _job in _call_jobs(docs, pieces):
        yield name, directory


def _call_jobs(docs, pieces):
    """_calls, with the jobs of the calling file and the calling job."""
    files = {pathlib.PurePosixPath(piece.target).name: name
             for name, piece in pieces.items() if piece.remote}
    for doc in docs.values():
        all_jobs = callers.jobs(doc)
        for job in all_jobs.values():
            target = callers.normal_uses(job.get("uses"))
            given = job.get("with") if isinstance(job.get("with"), dict) else {}
            # The parser returns YAML's null spellings as text; the piece reads
            # null and "" as the top level.
            directory = given.get("directory") or "."
            if directory in ("null", "Null", "NULL", "~"):
                directory = "."
            if target in files and not given.get("repository"):
                yield files[target], str(pathlib.PurePosixPath(directory)), all_jobs, job


def called_pieces(docs, pieces):
    """The remote pieces a job of `docs` calls at the top level. A call that
    passes a `directory` below the top builds the project there, and check
    reads only the top level (D-a2): repo-infra's own `container` job builds
    tests/fixtures/container-make."""
    return {name for name, directory in _calls(docs, pieces) if directory == "."}


# The artifacts a binaries piece uploads and the release pieces read.
RELEASE_ASSET = "release-asset-"


def built_by_project(repo_root, docs, pieces):
    """The remote pieces whose every top-level call waits, through needs:, for
    a job that calls a workflow of the project's own uploading release-asset-
    artifacts (#150): lectover builds its archives in release-build-local.yml
    and ri-release-homebrew reads only those artifacts. A piece's file called
    through ./ is not the project's own."""
    files = {pathlib.PurePosixPath(piece.target).name for piece in pieces.values()
             if piece.remote}
    folder = pathlib.Path(repo_root) / callers.WORKFLOWS

    def builds(job):
        local = callers.local_target(job.get("uses"))
        if local is None or local in files or not (folder / local).is_file():
            return False
        return RELEASE_ASSET in (folder / local).read_text(errors="replace")

    verdicts = {}
    for name, directory, all_jobs, job in _call_jobs(docs, pieces):
        if directory != ".":
            continue
        seen, todo = set(), list(callers.needs(job))
        while todo:
            other = todo.pop()
            if other not in seen and other in all_jobs:
                seen.add(other)
                todo += callers.needs(all_jobs[other])
        met = any(builds(all_jobs[other]) for other in seen)
        verdicts[name] = verdicts.get(name, True) and met
    return {name for name, met in verdicts.items() if met}


def ecosystems_below(docs, pieces):
    """{ecosystem: [directory]} for the CI pieces a job calls in a directory
    below the top (#151): ri-ci-node-pnpm with `directory: player` builds
    an npm project at /player, which Dependabot then watches. A directory
    given as an expression names no directory before the run, and is left
    out."""
    found = {}
    for name, directory in _calls(docs, pieces):
        where = "/" + directory.removeprefix("./")
        if (name in ECOSYSTEMS and directory != "." and DIRECTORY.fullmatch(where)
                and not {".", ".."} & set(where.split("/")[1:])):
            found.setdefault(ECOSYSTEMS[name], [])
            if where not in found[ECOSYSTEMS[name]]:
                found[ECOSYSTEMS[name]].append(where)
    return found


def read_config(repo_root):
    """The object in .github/repo-infra.json, or {} when there is none."""
    path = pathlib.Path(repo_root) / CONFIG
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return config if isinstance(config, dict) else {}


def dependabot_problems(value, called, below=None):
    """What is wrong with the "dependabot" key of repo-infra.json (#117): an
    object of Dependabot ecosystems, each with the directories besides / its
    entry covers. An ecosystem needs an entry to add them to, so one of the
    callers' CI pieces must build it."""
    where = f'"dependabot" in {CONFIG}'
    if not isinstance(value, dict):
        return [f"{where} must be an object that maps an ecosystem to a list of "
                "directories"]
    built = {ECOSYSTEMS[name] for name in called if name in ECOSYSTEMS} | set(below or {})
    problems = []
    for ecosystem, directories in value.items():
        key = f'"dependabot.{ecosystem}" in {CONFIG}'
        builders = sorted(name for name, e in ECOSYSTEMS.items() if e == ecosystem)
        if ecosystem == "github-actions":
            problems.append(f"{key}: the github-actions entry is the piece's own text "
                            "and stays at directory /")
            continue
        if not builders:
            problems.append(f"{key}: {ecosystem} is no ecosystem the pieces write an entry "
                            f"for; the keys are {', '.join(sorted(set(ECOSYSTEMS.values())))}")
            continue
        if ecosystem not in built:
            problems.append(f"{key}: no caller calls {' or '.join(builders)}, so "
                            f"there is no {ecosystem} entry to add directories to")
            continue
        if not isinstance(directories, list) or not all(
                isinstance(d, str) for d in directories):
            problems.append(f"{key} must be a list of directories")
            continue
        if not directories:
            problems.append(f"{key} is empty; list a directory or remove the key")
        seen = set()
        for directory in directories:
            if directory == "/":
                problems.append(f'{key}: "/" is in the entry when a caller builds '
                                f"{ecosystem} at the top; list only the other directories")
            elif not DIRECTORY.fullmatch(directory) or {".", ".."} & set(
                    directory.split("/")):
                problems.append(f'{key}: "{directory}" must start with /, end without /, '
                                "hold no . or .. and use only letters, digits and . _ - *")
            elif directory in seen:
                problems.append(f'{key}: "{directory}" is listed twice')
            seen.add(directory)
    return problems


def dependabot_directories(config, called, below=None):
    """The directories per ecosystem `render` adds to the dependabot entries:
    the "dependabot" key of `config`, or none while check reports it."""
    value = (config or {}).get("dependabot")
    if value is None or dependabot_problems(value, called, below):
        return {}
    return value


def rendered(pieces, docs, config=None):
    """`pieces` as the repository whose workflows are `docs` and whose
    repo-infra.json is `config` holds them (#92): dependabot lists the
    ecosystems of the pieces the callers call, each with the directories the
    config lists for it (#117)."""
    called, below = called_pieces(docs, pieces), ecosystems_below(docs, pieces)
    directories = dependabot_directories(config, called, below)
    return {name: render(piece, called, directories, below)
            for name, piece in pieces.items()}


def piece_items(repo_root, pieces, published, called=None, built=frozenset()):
    states = {name: piece_state(repo_root, piece, published.get(name, {}))
              for name, piece in pieces.items() if not piece.remote}
    items = []
    for name, state in sorted(states.items()):
        piece = pieces[name]
        if state.state == "absent":
            if piece.core:
                items.append(Item("pieces", name, "missing",
                                  "not installed; every repository carries it"))
        elif state.state == "current":
            items.append(Item("pieces", name, "current", f"v{piece.version}"))
        elif state.state == "outdated":
            gone = [f for f in piece.files if not (pathlib.Path(repo_root) / f).is_file()]
            if gone and state.installed == piece.version:
                detail = f"{', '.join(gone)} is missing; apply restores it"
            elif state.installed == piece.version:
                detail = (f"{piece.target} lists other ecosystems or directories than the "
                          f"callers' CI pieces and \"dependabot\" in {CONFIG} ask for; "
                          "apply rewrites it")
            else:
                detail = (f"v{state.installed} installed, v{piece.version} available; "
                          "apply replaces it")
            items.append(Item("pieces", name, "outdated", detail))
        else:
            items.append(Item("pieces", name, "edited", edited_detail(piece, state)))
    reported = {i.name for i in items if i.state == "missing"}
    for dep, user in missing_dependencies(pieces, states, called, built):
        if dep in reported:
            continue
        detail = f"{user} needs it"
        if pieces[dep].remote:
            detail += (f"; no caller job calls {pieces[dep].uses} (see its Call: in the "
                       "catalogue)")
        items.append(Item("pieces", dep, "missing", detail))
    return items + unknown_items(repo_root, pieces)


# GNU make reads the first of these it finds.
MAKE_FILES = ("GNUmakefile", "makefile", "Makefile")
AUTOTOOLS_DRIVER = ("container", "container-m4")
PERL_CI = ("ri-ci-perl-mkpl", "ri-ci-perl-autotools")
_INCLUDE = re.compile(r"^\s*-?s?include\s+\S*container-make\.mk\b", re.MULTILINE)
_GUARD = re.compile(r"^ifeq\s*\(\s*\$[({]CONTAINER_DRIVER[)}]\s*,\s*no\s*\)$")
_OPEN = re.compile(r"^(ifeq|ifneq|ifdef|ifndef)\b")
_RULE = re.compile(r"^([^:=#\t][^:=#]*?)::?(?!=)")


def unguarded_check_lines(text):
    """Line numbers of `check:` rules outside `ifeq ($(CONTAINER_DRIVER),no)`."""
    if not _INCLUDE.search(text):
        return []
    stack, found = [], []
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("\t"):
            continue
        code = line.split("#", 1)[0].strip()
        if _OPEN.match(code):
            stack.append(bool(_GUARD.match(code)))
        elif code.startswith("else") and stack:
            stack[-1] = bool(_GUARD.match(code[4:].strip()))
        elif code == "endif" and stack:
            stack.pop()
        else:
            rule = _RULE.match(code)
            if (rule and "check" in rule[1].split() and "=" not in code[rule.end():]
                    and not any(stack)):
                found.append(number)
    return found


def toolchain_pin_missing(toolchain, containerfile):
    """The channel of rust-toolchain.toml when the Containerfile does not
    install it (D-d): in a `RUN` line that calls rustup, or as the tag of a
    `rust:` base image. None when there is nothing to compare."""
    try:
        channel = tomllib.loads(toolchain).get("toolchain", {}).get("channel")
    except (tomllib.TOMLDecodeError, AttributeError):
        return None
    if not isinstance(channel, str) or not channel:
        return None
    token = re.compile(rf"(?<![\w.-]){re.escape(channel)}(?![\w.])")
    image = re.compile(rf"\brust:{re.escape(channel)}(?![\w.])")
    # Docker drops comment lines first and joins continuations after, so a
    # comment inside a RUN continuation does not end the RUN.
    kept = [line for line in containerfile.splitlines() if not line.lstrip().startswith("#")]
    for line in re.sub(r"\\\n", " ", "\n".join(kept)).splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == "RUN" and "rustup" in line and token.search(line):
            return None
        if words[0].upper() == "FROM" and image.search(line):
            return None
    return channel


def container_make_items(repo_root, pieces, published, called):
    """container-make used where it cannot work (#94)."""
    root = pathlib.Path(repo_root)

    def state(name):
        if name not in pieces:
            return "absent"
        return piece_state(root, pieces[name], published.get(name, {})).state

    if state("container-make") == "absent":
        return []
    items = []

    def report(kind, detail):
        items.append(Item("pieces", "container-make", kind, detail))

    driver = pieces["container-make"].target
    if any(state(name) != "absent" for name in AUTOTOOLS_DRIVER):
        report("conflict",
               f"{driver} and {' or '.join(pieces[name].target for name in AUTOTOOLS_DRIVER)} "
               "are installed together. An autotools project keeps container + "
               "container-m4, any other project keeps container-make; remove the other")
    for name in sorted(set(PERL_CI) & set(called)):
        report("conflict",
               f"the callers call {name} and {driver} is installed. A generated Perl "
               "Makefile runs its tests on the runner, so container-make has no check "
               "rule to take over; remove one of the two")
    path = next((root / name for name in MAKE_FILES if (root / name).is_file()), None)
    if path is not None:
        lines = unguarded_check_lines(path.read_text(encoding="utf-8", errors="replace"))
        if lines:
            where = ", ".join(map(str, lines))
            report("problem",
                   f"{path.name} includes container-make.mk and has a check: rule outside "
                   f"ifeq ($(CONTAINER_DRIVER),no) on line {where}; the fragment's own "
                   "check would be overridden. Move the project's check: inside that block")
    toolchain, containerfile = root / "rust-toolchain.toml", root / "Containerfile"
    if toolchain.is_file() and containerfile.is_file():
        channel = toolchain_pin_missing(
            toolchain.read_text(encoding="utf-8", errors="replace"),
            containerfile.read_text(encoding="utf-8", errors="replace"))
        if channel:
            report("problem",
                   f"rust-toolchain.toml pins channel {channel} and the Containerfile does "
                   f"not install it; the check would run another toolchain. Add "
                   f"`RUN rustup toolchain install {channel}` or base it on rust:{channel}")
    return items


# The JS `refusedReleaseFiles` in workflows/lib/release.js enforces the same rule; change both.
def refused_release_files(entries, version_files, fragment_dir=None):
    """release_files entries that would reopen the channel D26 closes.

    The read-only build writes the repository only through the files `finish`
    commits. A path that is, after normalising, CHANGES.md, a version file or
    anything under .github/ would let it rewrite the changelog, a version or a
    workflow. In fragment mode (D40) the same holds for the fragment directory
    the note in CHANGES.md names: the release pull request rolls and deletes the
    fragments, so one written by the build would land unreleased. `finish`
    checks the same rule at run time (release.js).
    """
    versions = {posixpath.normpath(f["path"]) for f in version_files or []
                if isinstance(f, dict) and isinstance(f.get("path"), str)}
    refused = []
    for entry in entries:
        if not isinstance(entry, str) or entry == "":
            refused.append((entry, "is empty"))
            continue
        if entry.startswith("/"):
            refused.append((entry, "is an absolute path"))
            continue
        path = posixpath.normpath(entry)
        if path == ".." or path.startswith("../"):
            refused.append((entry, "points outside the repository"))
        elif path == "CHANGES.md":
            refused.append((entry, "is CHANGES.md, which the release pull request rolls"))
        elif path in versions:
            refused.append((entry, "is a version file, which the release pull request bumps"))
        elif fragment_dir is not None and (path == fragment_dir
                                           or path.startswith(f"{fragment_dir}/")):
            refused.append(
                (entry, f"is under {fragment_dir}/, which the release pull request rolls"))
        elif path == ".github" or path.startswith(".github/"):
            refused.append((entry, "is under .github/"))
    return refused


def _changes_text(repo_root):
    path = pathlib.Path(repo_root) / "CHANGES.md"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def changes_note(repo_root):
    """(text, directory, error) of CHANGES.md: the fragment directory its note
    names, or the refusal of the note. Read once per run and handed to
    changelog_items and config_items, which would otherwise each parse it."""
    text = _changes_text(repo_root)
    if text is None:
        return (None, None, None)
    try:
        return (text, fragments.note_dir(text), None)
    except ValueError as error:
        return (text, None, error)


def changelog_items(repo_root, note=None):
    """The changelog mode (D40) and, in fragment mode, what breaks its rules."""
    text, directory, error = note or changes_note(repo_root)
    if text is None:
        return []
    if error is not None:
        return [Item("changelog", "changelog-mode", "problem", str(error))]
    if directory is None:
        return [Item("changelog", "changelog-mode", "ok", "classic")]
    items = [Item("changelog", "changelog-mode", "ok", f"fragments in {directory}/")]
    root = pathlib.Path(repo_root)
    base = root / directory
    if not base.is_dir():
        items.append(Item("changelog", "fragment-directory", "problem",
                          f"{directory}/ does not exist; CHANGES.md names it as the "
                          "place for changelog fragments"))
    # The heading the roll recognises: '## [Unreleased]' alone on its line.
    if any(line.strip() == "## [Unreleased]" for line in fragments.lines_of(text)):
        items.append(Item("changelog", "unreleased-section", "problem",
                          "CHANGES.md has an [Unreleased] section; in fragment mode "
                          f"its entries belong in files under {directory}/"))
    for file in sorted(p for p in base.rglob("*") if p.is_file() or p.is_symlink()):
        rel = file.relative_to(root).as_posix()
        kind, detail = fragments.classify_path(directory, rel)
        # The release roll refuses a link in a section directory: a link to a
        # file would roll text from outside it, a link to a directory crashed.
        if file.is_symlink():
            if kind in ("fragment", "refused") or (
                    kind == "root" and file.name in fragments.SECTIONS):
                items.append(Item("changelog", rel, "problem", "is a symbolic link"))
            continue
        if kind == "refused":
            items.append(Item("changelog", rel, "problem", detail))
        elif kind == "fragment":
            try:
                problem = fragments.fragment_problem(file.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                problem = "is not valid UTF-8"
            if problem:
                items.append(Item("changelog", rel, "problem", problem))
    return items


def _reasons(value):
    """True for an object whose every value is a non-empty reason (D32)."""
    return isinstance(value, dict) and all(
        isinstance(reason, str) and reason.strip() for reason in value.values())


def config_items(repo_root, docs, called=None, note=None):
    path = pathlib.Path(repo_root) / CONFIG
    if not path.is_file():
        return [Item("config", "repo-infra.json", "missing",
                     f"{CONFIG} does not exist; Create release PR reads version_files "
                     "from it")]
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [Item("config", "repo-infra.json", "problem", f"{CONFIG} is not JSON: {error}")]
    if not isinstance(config, dict):
        return [Item("config", "repo-infra.json", "problem", f"{CONFIG} is not a JSON object")]
    items = []
    old = [key for key in config if key in OBSOLETE]
    if old:
        items.append(Item("config", "repo-infra.json", "problem",
                          f"{', '.join(old)}: no longer read; the callers state this now "
                          "(D30). Remove them"))
    strange = [key for key in config
               if key not in KEYS and key not in OBSOLETE and key not in RENAMED
               and not key.startswith("_")]
    if strange:
        items.append(Item("config", "repo-infra.json", "problem",
                          f"{', '.join(strange)}: not a key repo-infra reads"))
    if "skip" in config:
        items.append(Item("config", "skip", "problem",
                          "skip is now exceptions (D32): rename the key, and rewrite each "
                          "of its keys as a rule id of references/project-shape.md with "
                          "the reason the rule does not apply"))
    if "exceptions" in config and not _reasons(config["exceptions"]):
        items.append(Item("config", "exceptions", "problem",
                          "exceptions must be an object that maps each rule id of "
                          "references/project-shape.md to a non-empty reason"))
    if "prepare" in config and not (isinstance(config["prepare"], str)
                                    and config["prepare"].strip()):
        items.append(Item("config", "prepare", "problem",
                          "prepare must be a non-empty shell command, run before make (D39)"))
    if "checkmk_exchange_icon" in config and not (
            isinstance(config["checkmk_exchange_icon"], str)
            and config["checkmk_exchange_icon"].strip()):
        items.append(Item("config", "checkmk_exchange_icon", "problem",
                          "checkmk_exchange_icon must be the icon's label as the picker on "
                          "exchange.checkmk.com/packages/new shows it, for example \"Storage\""))
    if not config.get("version_files"):
        items.append(Item("config", "version_files", "problem",
                          "version_files is empty; Create release PR would bump no file"))
    version_files = config.get("version_files", [])
    if version_files and not (isinstance(version_files, list) and all(
            isinstance(f, dict) and isinstance(f.get("path"), str) for f in version_files)):
        items.append(Item("config", "version_files", "problem",
                          "version_files must be a list of objects, each with a \"path\""))
        version_files = []
    release_files = config.get("release_files", [])
    if not isinstance(release_files, list):
        items.append(Item("config", "release_files", "problem",
                          "release_files must be a list of paths"))
        release_files = []
    refused = refused_release_files(release_files, version_files,
                                    (note or changes_note(repo_root))[1])
    if refused:
        items.append(Item("config", "release_files", "problem",
                          "; ".join(f"{entry} {reason}" for entry, reason in refused)))
    if callers.calls(docs, "ri-publish-gitea.yml"):
        gitea = config.get("gitea_packages")
        gitea = gitea if isinstance(gitea, dict) else {}
        absent = [key for key in ("url", "owner") if not gitea.get(key)]
        if absent:
            items.append(Item("config", "gitea_packages", "problem",
                              "ri-publish-gitea reads \"gitea_packages\" in "
                              f"{CONFIG} and it lacks {' and '.join(absent)}; set \"url\" "
                              "(the Gitea base URL) and \"owner\""))
        debian = gitea.get("debian")
        problem = gitea_distributions_problem(
            debian.get("distributions") if isinstance(debian, dict) else None)
        if problem:
            items.append(Item("config", "gitea_packages", "problem", problem))
    if "dependabot" in config:
        if called is None:
            called = called_pieces(docs, load_pieces())
        problems = dependabot_problems(config["dependabot"], called,
                                       ecosystems_below(docs, load_pieces()))
        if problems:
            items.append(Item("config", "dependabot", "problem", "; ".join(problems)))
    return items


# What Gitea accepts as a distribution name (IsValidDistributionOrComponent);
# lib/gitea.js refuses the same names when the release runs.
GITEA_SYMBOL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.~+_-]*")


def gitea_distributions_problem(distributions):
    """The problem with gitea_packages.debian.distributions, or None.

    ri-publish-gitea reads the map only when the release publishes, so a
    wrong one would otherwise show up as a failed publish job."""
    if distributions is None:
        return None
    where = '"gitea_packages.debian.distributions"'
    if not isinstance(distributions, dict):
        return f"{where} must be an object of file-name globs and distribution names"
    for glob, dist in distributions.items():
        if glob == "":
            return f"{where} has an empty glob"
        if not isinstance(dist, str) or dist == "":
            return f'{where}: "{glob}" must name a distribution (a non-empty string)'
        if not GITEA_SYMBOL.fullmatch(dist):
            return (f'{where}: "{glob}" names the distribution "{dist}", which Gitea '
                    "refuses; use letters, digits and . ~ + _ - only, starting with a "
                    "letter or digit")
    return None


def path_filter_items(docs):
    items = []
    for name in REQUIRED_WORKFLOWS:
        doc = docs.get(name)
        on = doc.get("on") if isinstance(doc, dict) else None
        if not isinstance(on, dict):
            continue
        if any(isinstance(spec, dict) and {"paths", "paths-ignore"} & set(spec)
               for spec in on.values()):
            items.append(Item("callers", name, "conflict",
                              f"{name} filters on paths; a required check would leave every "
                              "unmatched pull request pending forever. Move the condition "
                              "into the job (D13)"))
    return items


# A step's `uses:` on a line of its own; a commented-out line does not match.
_ACTION = re.compile(r"^[ \t]*(?:-[ \t]+)?uses:[ \t]*['\"]?([^\s'\"#]+)", re.MULTILINE)
# A major tag or version: v4, v4.2, v4.2.1. A SHA or a branch is no major.
_MAJOR = re.compile(r"^v(\d+)(?:\.\d+){0,2}$")


def action_pins(text):
    """[(owner/repo in lower case, as written, major)] for each action the
    workflow `text` pins at a major. Local actions, docker:// images and
    reusable workflow calls are no action pins."""
    found = []
    for uses in _ACTION.findall(text):
        name, at, ref = uses.rpartition("@")
        major = _MAJOR.match(ref)
        if (not at or not major or name.startswith(("./", "docker://"))
                or "/.github/workflows/" in f"/{name}"):
            continue
        action = "/".join(name.split("/")[:2])
        found.append((action.lower(), action, int(major[1])))
    return found


def action_pin_items(repo_root, pieces):
    """A repository-owned workflow that pins an action at an older major than
    the pieces or another workflow of the repository do (#59). Dependabot
    updates one action to one version in every workflow, and the update it
    opens for the old pin downgrades the files already past that version. In
    v2 dependabot never sees the pieces, so the downgrade happens between the
    repository's own files; the pieces' pins are a floor besides."""
    piece_files = {path for piece in pieces.values() for path in piece.files}
    # {action: (major, where)}; the pieces win a tie, then the first file.
    newest = {}
    for path, text in (item for piece in pieces.values() for item in piece.files.items()):
        if path.startswith(f"{callers.WORKFLOWS}/") and path.endswith((".yml", ".yaml")):
            for key, _, major in action_pins(text):
                if major > newest.get(key, (0,))[0]:
                    newest[key] = (major, "repo-infra's workflows pin")
    folder = pathlib.Path(repo_root) / callers.WORKFLOWS
    if not folder.is_dir():
        return []
    owned = [(path.name, action_pins(path.read_text(encoding="utf-8", errors="replace")))
             for path in sorted(folder.iterdir())
             if path.is_file() and path.suffix in (".yml", ".yaml")
             and f"{callers.WORKFLOWS}/{path.name}" not in piece_files]
    for name, found in owned:
        for key, _, major in found:
            if major > newest.get(key, (0,))[0]:
                newest[key] = (major, f"{name} pins")
    items = []
    for name, found in owned:
        oldest = {}
        for key, action, major in found:
            if major < newest[key][0] and major < oldest.get(key, (None, major + 1))[1]:
                oldest[key] = (action, major)
        for key, (action, major) in sorted(oldest.items()):
            want, where = newest[key]
            items.append(Item(
                "callers", name, "outdated",
                f"{name} pins {action}@v{major} and {where} v{want}. Dependabot moves an "
                "action to one version in every workflow, so its update from "
                f"v{major} can downgrade the files already past it. Pin v{want}"))
    return items


def classify_remote(facts):
    items = []

    if facts.default_branch == "main":
        items.append(Item("administration", "default-branch", "ok", "main"))
    else:
        items.append(Item("administration", "default-branch", "conflict",
            f"'{facts.default_branch}'; the standard is 'main'. Rename before anything "
            "else is applied: the ruleset targets the default branch while the workflows "
            f"run on main, so on '{facts.default_branch}' every required check stays "
            "pending forever. Renaming breaks links, forks and clones that pin it."))

    if facts.protection_unavailable:
        # A private repository of a free account (GitHub answers HTTP 403).
        # The release flow needs the ruleset, so this is a problem, not a
        # state apply can change.
        items.append(Item("administration", "branch-protection", "problem",
            "GitHub offers no branch protection on this repository "
            f"({facts.protection_unavailable}). The standard needs a ruleset on "
            "main: make the repository public or move its owner to a paid plan"))
        items.append(Item("administration", "required-checks", "problem",
            "needs the ruleset that branch-protection cannot have"))
        items.append(Item("administration", "classic-protection", "ok",
            "none; the plan offers no branch protection"))
    else:
        items.append(Item("administration", "branch-protection",
                          "ok" if facts.protected else "missing",
                          "" if facts.protected else "the default branch is unprotected"))

        wanted = {"ci-passed", "changelog-updated"}
        missing = sorted(wanted - facts.required_contexts)
        if missing:
            items.append(Item("administration", "required-checks", "missing",
                              "the ruleset does not require " + " or ".join(missing)))
        elif not facts.strict:
            items.append(Item("administration", "required-checks", "outdated",
                "the ruleset lets a pull request merge while its branch is behind main "
                "(strict_required_status_checks_policy is off); a release built from an "
                "older main could then merge (D28)"))
        else:
            items.append(Item("administration", "required-checks", "ok", ""))

        # oetiker/tvision-rs#29 stayed blocked with every check green: classic
        # protection on main still required `test`, which onboarding had removed,
        # and nothing here read it.
        if facts.classic_protection:
            required = (", ".join(f"`{c}`" for c in facts.classic_contexts)
                        if facts.classic_contexts else "no status checks")
            items.append(Item("administration", "classic-protection", "conflict",
                f"'{facts.default_branch}' has classic branch protection; the standard uses "
                f"a ruleset. The classic rule requires {required}. A required check that "
                "no workflow produces blocks every pull request"))
        else:
            items.append(Item("administration", "classic-protection", "ok", ""))

    has_label = "no-changelog" in facts.labels
    items.append(Item("administration", "no-changelog-label", "ok" if has_label else "missing",
                      "" if has_label else "dependabot requests it; it does not exist"))

    # Only the pull request setting counts. Every repo-infra workflow declares
    # its own permissions, so the default token permission does not; and the
    # detail says what breaks, because cmk-oposs_zpool_iostat read this item as
    # optional and met it at its first release (#143).
    ok = facts.can_approve_pr
    items.append(Item("administration", "actions-open-pr", "ok" if ok else "missing",
        "" if ok else "Create release PR cannot open its pull request: "
                      "can_approve_pull_request_reviews = False"))

    deletes = facts.delete_branch_on_merge
    items.append(Item("administration", "delete-merged-branches", "ok" if deletes else "missing",
        "" if deletes else "delete_branch_on_merge = False: every merged release pull "
                           "request leaves its release/vX.Y.Z branch behind"))
    return items


def run(repo_root, facts, assets=ASSETS):
    docs = callers.read_workflows(repo_root)
    pieces = rendered(load_pieces(assets), docs, read_config(repo_root))
    called = called_pieces(docs, pieces)
    published = load_published(assets)
    home = is_home(repo_root)
    note = changes_note(repo_root)
    built = built_by_project(repo_root, docs, pieces)
    return (piece_items(repo_root, pieces, published, called, built)
            + container_make_items(repo_root, pieces, published, called)
            + ([] if home else layout_items(repo_root, pieces))
            + core_call_items(docs, pieces)
            + callers.validate(docs, pieces, assets, home=home)
            + config_items(repo_root, docs, called, note)
            + changelog_items(repo_root, note)
            + path_filter_items(docs)
            + action_pin_items(repo_root, pieces)
            + classify_remote(facts))
