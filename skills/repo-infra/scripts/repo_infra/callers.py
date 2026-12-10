# skills/repo-infra/scripts/repo_infra/callers.py
"""Validate the callers against what they call (D30).

A caller is a workflow the repository owns: ci.yml, release-build.yml,
release-publish.yml, ci-local.yml. It calls the pieces of repo-infra with
`uses: oposs/repo-infra/.github/workflows/<file>.yml@v2` (D33) and its own
workflows with `uses: ./.github/workflows/<file>.yml`, and GitHub checks such
a call only when the run starts, so a misspelt input or a missing secret
surfaces as a red run on main. Everything here is read from the files: the
interface of the called file, as installed or as the plugin ships the piece,
never a list kept beside it.
"""

import fnmatch
import pathlib
import re

from . import workflow
from .markers import parse_markers
from .pieces import ASSETS, HOME_REPO, MAJOR
from .report import Item

WORKFLOWS = ".github/workflows"
CORE_CALLERS = {
    "changelog.yml": "the ruleset requires its changelog-updated check; without it every "
                     "pull request waits for that check",
    "ci.yml": "the ruleset requires its ci-passed check, and Create release PR runs it",
    "release-build.yml": "Create release PR calls it to build the release",
    "release-publish.yml": "it tags and publishes a release once its pull request merges",
    "release-pr.yml": "Create release PR starts a release",
}
# The job that closes each file and what it does wrong when it does not wait
# for a job. The needs: list used to be generated; now check verifies it.
CLOSING = {
    "ci.yml": ("ci-passed", "report green while that job fails"),
    "release-publish.yml": ("finalize", "publish the release before that job attached its files"),
}
# A call of a workflow of repo-infra (D33). GitHub finds a repository
# whatever the case of its owner and name; the ref is matched exactly.
_HOME_CALL = re.compile(r"^(?i:" + re.escape(HOME_REPO) + r")/\.github/workflows/([^@]+)"
                        r"(?:@(.*))?$")
# GitHub reads context names in an expression case-insensitively.
_INPUT_REF = re.compile(r"\$\{\{\s*inputs\.ref\s*\}\}", re.IGNORECASE)
_RESERVED = re.compile(r"^(release-asset-.*|release-files)$", re.IGNORECASE)


# A local call written on a line of its own, found by text in a file the
# reader cannot follow. A commented-out line starts with `#` and does not match.
_LOCAL_CALL = re.compile(r"^[ \t]*(?:-[ \t]+)?uses:[ \t]*['\"]?\./\.github/workflows/"
                         r"([^\s'\"#]+)", re.MULTILINE)


def read_workflows(repo_root):
    """{file name: parsed workflow, or its ReadError} for each file GitHub runs.
    A ReadError carries `marker`, the piece its first marker names, or None,
    and `calls`, the local workflows its text calls. A file that is not UTF-8
    is a ReadError too; it used to crash check."""
    folder = pathlib.Path(repo_root) / WORKFLOWS
    docs = {}
    if not folder.is_dir():
        return docs
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix in (".yml", ".yaml"):
            data = path.read_bytes()
            try:
                text = data.decode("utf-8")
                docs[path.name] = workflow.load(text)
            except UnicodeDecodeError as decoding:
                text = data.decode("utf-8", errors="replace")
                docs[path.name] = workflow.ReadError(
                    f"it is not UTF-8 text (byte 0x{data[decoding.start]:02x} at offset "
                    f"{decoding.start})")
            except workflow.ReadError as error:
                docs[path.name] = error
            error = docs[path.name]
            if isinstance(error, workflow.ReadError):
                markers = parse_markers(text)
                error.marker = markers[0].asset if markers else None
                error.calls = set(_LOCAL_CALL.findall(text))
    return docs


def jobs(doc):
    found = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(found, dict):
        return {}
    return {name: job for name, job in found.items() if isinstance(job, dict)}


def local_target(uses):
    prefix = f"./{WORKFLOWS}/"
    if isinstance(uses, str) and uses.startswith(prefix):
        return uses[len(prefix):]
    return None


def needs(job):
    value = job.get("needs", [])
    if isinstance(value, str):
        return [value] if value else []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def home_call(uses):
    """(file, ref) for a call to a workflow of repo-infra, else None. A call
    without @ref is returned with ref None; GitHub refuses it."""
    if not isinstance(uses, str):
        return None
    match = _HOME_CALL.match(uses.strip())
    return (match[1], match[2]) if match else None


def target_doc(uses, docs, remote_docs):
    """The called file and its workflow: a local file, or a remote piece read
    from the installed plugin (D33)."""
    local = local_target(uses)
    if local is not None:
        return local, docs.get(local)
    called = home_call(uses)
    if called is not None:
        return called[0], remote_docs.get(called[0])
    return None, None


def _docs_of(uses, docs, remote_docs):
    """The files a called workflow's own calls resolve in: the caller's for
    a local call, repo-infra's for a remote one."""
    return docs if local_target(uses) is not None else remote_docs


def calls(docs, target):
    """True when a job of `docs` calls the file `target`, through ./ or as a
    piece of repo-infra (D33)."""
    return any(normal_uses(job.get("uses")) == target
               for doc in docs.values() for job in jobs(doc).values())


def call_problems(job_id, job, called, target, remote=False):
    """What GitHub would refuse about job `job_id` calling the workflow
    `target`, installed as `called`. A remote call is one to a piece of
    repo-infra (D33)."""
    where = f"job {job_id} calls {called}"
    if target is None:
        return [f"{where}, which does not exist"]
    if isinstance(target, workflow.ReadError):
        return []
    face = workflow.interface(target)
    if face is None:
        return [f"{where}, which has no `on: workflow_call` trigger"]
    given = job.get("with") if isinstance(job.get("with"), dict) else {}
    found = [f"{where} with the input {key}, which {called} does not declare"
             for key in given if key not in face.inputs]
    found += [f"{where} without its required input {key}"
              for key, spec in face.inputs.items() if spec["required"] and key not in given]
    secrets = job.get("secrets")
    if secrets == "inherit" and not remote:
        return found
    if secrets == "inherit":
        # Across organisations GitHub starts the run and hands the piece empty
        # secrets, so a publish fails late instead of at the start (D33).
        found.append(f"job {job_id} passes secrets: inherit to {job.get('uses')}; GitHub "
                     "does not pass inherited secrets to a workflow of another "
                     "organisation. Pass each secret by name")
    passed = secrets if isinstance(secrets, dict) else {}
    found += [f"{where} with the secret {key}, which {called} does not declare"
              for key in passed if key not in face.secrets]
    found += [f"{where} without its required secret {key}; pass it"
              + ("" if remote else ", or write `secrets: inherit`")
              for key, spec in face.secrets.items()
              if spec["required"] and key not in passed]
    return found


VERDICT = "ri-release-verdict"


def normal_uses(uses):
    """The file of a call to a repo-infra piece in either form, so a pattern
    written for consumers (@v2) matches repo-infra's own ./ callers (D33)."""
    if not isinstance(uses, str):
        return uses
    called = home_call(uses)
    if called is not None:
        return called[0]
    return local_target(uses) or uses


def _normal_job(job):
    return {key: (normal_uses(value) if key == "uses" else value)
            for key, value in job.items() if key != "needs"}


def after(all_jobs, job_id):
    """The jobs that run after `job_id`: they need it, directly or through
    another job. The closing job cannot need them, that would be a cycle,
    which GitHub refuses."""
    later, grown = set(), True
    while grown:
        grown = False
        for other, job in all_jobs.items():
            if other not in later and ({job_id} | later) & set(needs(job)):
                later.add(other)
                grown = True
    return later


def closing_problems(docs, assets=ASSETS):
    pattern = jobs(workflow.load(
        (pathlib.Path(assets) / "callers/ci-passed.yml").read_text(encoding="utf-8")))
    found = []
    for name, (closer, harm) in CLOSING.items():
        doc = docs.get(name)
        if not isinstance(doc, dict):
            continue
        all_jobs = jobs(doc)
        job = all_jobs.get(closer)
        if job is None:
            found.append((name, f"has no {closer} job"))
            continue
        later = after(all_jobs, closer)
        missing = [other for other in all_jobs
                   if other != closer and other not in later and other not in needs(job)]
        if missing:
            found.append((name, f"{closer} does not need {', '.join(missing)}; it would {harm}"))
        direct = [other for other in all_jobs if closer in needs(all_jobs[other])]
        if closer == "ci-passed" and direct:
            verb = "needs" if len(direct) == 1 else "need"
            found.append((name, f"{', '.join(direct)} {verb} ci-passed, so a failure there "
                                "would not block the merge; remove that need"))
        if closer != "ci-passed":
            continue
        if job.get("if") != "always()":
            found.append((name, "ci-passed lacks `if: always()`: a failed job would skip it, "
                                "and a skipped required check counts as passed"))
        elif _normal_job(job) != _normal_job(pattern["ci-passed"]):
            found.append((name, "ci-passed differs from the pattern (assets/callers/"
                                "ci-passed.yml in the repo-infra skill); copy it word for "
                                "word and keep only your needs: list"))
        verdicts = [other for other in all_jobs.values()
                    if normal_uses(other.get("uses")) == f"{VERDICT}.yml"]
        if not verdicts:
            found.append((name, f"ci.yml calls no {VERDICT}; ci-passed has no release verdict "
                                "to read. Copy release-verdict from assets/callers/"
                                "ci-passed.yml in the repo-infra skill"))
        elif any(_normal_job(other) != _normal_job(pattern["release-verdict"])
                 for other in verdicts):
            found.append((name, "release-verdict differs from the pattern (assets/callers/"
                                "ci-passed.yml in the repo-infra skill); copy it word for "
                                "word"))
    return found


def changelog_problems(docs, assets=ASSETS):
    """D33: changelog.yml is the pattern, word for word, apart from the form
    of the `uses:` line."""
    doc = docs.get("changelog.yml")
    if not isinstance(doc, dict):
        return []
    pattern = workflow.load(
        (pathlib.Path(assets) / "callers/changelog.yml").read_text(encoding="utf-8"))
    mine, wanted = jobs(doc), jobs(pattern)
    found = []
    for job_id, job in wanted.items():
        if job_id not in mine:
            found.append(("changelog.yml", f"has no {job_id} job; copy "
                                           "assets/callers/changelog.yml in the repo-infra "
                                           "skill word for word"))
        elif {**_normal_job(mine[job_id]), "needs": needs(mine[job_id])} != {
                **_normal_job(job), "needs": needs(job)}:
            found.append(("changelog.yml", f"{job_id} differs from the pattern "
                                           "(assets/callers/changelog.yml in the repo-infra "
                                           "skill); copy it word for word"))
    if doc.get("on") != pattern.get("on"):
        found.append(("changelog.yml", "its triggers differ from the pattern; the required "
                                       "check would not report on every pull request"))
    return found


PREPARE, FINISH = "ri-release-prepare", "ri-release-finish"


def release_pr_problems(docs, pieces):
    """D33: release-pr.yml calls prepare and finish from repo-infra and the
    repository's own release-build.yml and ci.yml between them; finish needs
    every other job, so nothing a repository adds between them is skipped.
    A missing file is CORE_CALLERS' finding."""
    doc = docs.get("release-pr.yml")
    if not isinstance(doc, dict):
        return []
    all_jobs = jobs(doc)
    by_target = {}
    for job_id, job in all_jobs.items():
        by_target.setdefault(normal_uses(job.get("uses")), []).append(job_id)
    found = []
    for piece in (PREPARE, FINISH):
        if f"{piece}.yml" not in by_target:
            found.append(("release-pr.yml", f"calls no {piece}; copy "
                                            "assets/callers/release-pr.yml in the repo-infra "
                                            "skill"))
    for own in ("release-build.yml", "ci.yml"):
        if own not in by_target:
            found.append(("release-pr.yml", f"does not call {own}; the release pull request "
                                            "would open untested or unbuilt"))
    if found:
        return found
    prepare = by_target[f"{PREPARE}.yml"][0]
    finish = by_target[f"{FINISH}.yml"][0]
    for own in ("release-build.yml", "ci.yml"):
        for job_id in by_target[own]:
            if prepare not in needs(all_jobs[job_id]):
                found.append(("release-pr.yml", f"job {job_id} does not need {prepare}; it "
                                                "would build or test before the release "
                                                "branch exists"))
    later = after(all_jobs, finish)
    missing = [j for j in all_jobs
               if j != finish and j not in later and j not in needs(all_jobs[finish])]
    if missing:
        found.append(("release-pr.yml", f"{finish} does not need {', '.join(missing)}; it "
                                        "would open the pull request before they finished"))
    if not callers_event(doc, "workflow_dispatch"):
        found.append(("release-pr.yml", "has no workflow_dispatch trigger; nobody can start "
                                        "a release"))
    return found


FINALIZE = "ri-publish-finalize"
_EXPRESSION = re.compile(r"^\$\{\{(.*)\}\}$", re.DOTALL)


def _expression(value):
    """An expression as GitHub reads it: `${{ }}` around an `if:` is optional,
    and the spacing inside does not matter."""
    text = str(value).strip()
    match = _EXPRESSION.match(text)
    return " ".join((match[1] if match else text).split())


def _top_level(text):
    """Yield (index, char) of `text` outside quotes and parentheses."""
    depth, quoted = 0, False
    for i, char in enumerate(text):
        if char == "'":
            quoted = not quoted
        elif quoted:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif depth == 0:
            yield i, char


def _unwrapped(text):
    """`text` without parentheses around the whole of it, and without the
    spaces outside its strings."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        inner = text[1:-1]
        depth = 0
        for char in inner:
            depth += {"(": 1, ")": -1}.get(char, 0)
            if depth < 0:
                break
        if depth != 0:
            break
        text = inner.strip()
    kept, quoted = [], False
    for char in text:
        quoted = quoted != (char == "'")
        if quoted or not char.isspace():
            kept.append(char)
    return "".join(kept)


def conjuncts(expression):
    """The terms an expression requires all of: its top-level `&&` operands,
    recursively. A top-level `||` makes the whole expression one term."""
    text = _unwrapped(_expression(expression))
    marks = [i for i, char in _top_level(text) if char in "&|"]
    if any(text[i] == "|" for i in marks):
        return [text]
    cuts = [i for i in marks if text[i:i + 2] == "&&"]
    if not cuts:
        return [text]
    parts, start = [], 0
    for cut in cuts:
        parts.append(text[start:cut])
        start = cut + 2
    parts.append(text[start:])
    return [term for part in parts for term in conjuncts(part)]


def finalize_problems(docs, pieces):
    """finalize's `if:` and `with:` as the piece's Call: header has them.

    The guard used to be generated. Without it finalize runs after every push
    of CHANGES.md, also one that publishes nothing, gets an empty release_id
    and turns the Publish run red after every ordinary merge."""
    piece = pieces.get(FINALIZE)
    job = jobs(docs.get("release-publish.yml")).get("finalize")
    if piece is None or job is None or local_target(job.get("uses")) != f"{FINALIZE}.yml":
        return []
    # The Call: header is the caller's job, keyed by its id.
    snippet = workflow.load(piece.header.get("Call", ""))
    pattern = snippet.get("finalize") if isinstance(snippet, dict) else None
    if not isinstance(pattern, dict):
        return []
    found = []
    # A stricter guard is fine (`&& !cancelled()`); `always()` would also run
    # finalize after a failed publish, and an `||` lets an empty id through.
    terms = conjuncts(job.get("if", ""))
    if "if" in pattern and (_unwrapped(_expression(pattern["if"])) not in terms
                            or any(term.lower() == "always()" for term in terms)):
        found.append(("release-publish.yml",
                      f"finalize lacks `if: {pattern['if']}`; it would run after every push "
                      "of CHANGES.md that publishes nothing, with an empty release_id, "
                      "and fail"))
    given = job.get("with") if isinstance(job.get("with"), dict) else {}
    wanted = pattern.get("with") if isinstance(pattern.get("with"), dict) else {}
    for key, value in wanted.items():
        if key in given and _expression(given[key]) != _expression(value):
            found.append(("release-publish.yml",
                          f"finalize passes {key}: {given[key]}; {FINALIZE}.yml takes "
                          f"{key}: {value} (its Call: header)"))
    return found


EXCHANGE, MKP = "ri-publish-checkmk-exchange", "ri-release-mkp"
EXCHANGE_INPUT = "checkmk_exchange"


def checkmk_exchange_problems(docs, pieces):
    """D42: a Checkmk plugin (one that calls ri-release-mkp) calls the Exchange
    piece with the guard of its Call: header, and release-pr.yml offers the
    boolean checkmk_exchange and hands it to finish. The box's default is the
    plugin's own choice: false keeps a plugin off the Exchange."""
    piece = pieces.get(EXCHANGE)
    if piece is None or not calls(docs, f"{MKP}.yml"):
        return []
    publish = jobs(docs.get("release-publish.yml"))
    called = [job for job in publish.values()
              if normal_uses(job.get("uses")) == f"{EXCHANGE}.yml"]
    if not called:
        return [("release-publish.yml",
                 f"calls no {EXCHANGE}; every Checkmk plugin calls it (its Call: in the "
                 "catalogue). To keep the plugin off the Exchange, set the default of "
                 f"release-pr.yml's {EXCHANGE_INPUT} box to false")]
    found = []
    snippet = workflow.load(piece.header.get("Call", ""))
    pattern = next(iter(snippet.values()), None) if isinstance(snippet, dict) else None
    wanted = conjuncts(pattern.get("if", "")) if isinstance(pattern, dict) else []
    for job in called:
        terms = conjuncts(job.get("if", ""))
        if any(term not in terms for term in wanted):
            found.append(("release-publish.yml",
                          f"the {EXCHANGE} job lacks `if: {pattern['if']}`; the label "
                          "no-checkmk-exchange on a release pull request would not stop "
                          "the upload"))
    doc = docs.get("release-pr.yml")
    if not isinstance(doc, dict):
        return found
    _, dispatch = _event(doc, "workflow_dispatch")
    inputs = dispatch.get("inputs") if isinstance(dispatch.get("inputs"), dict) else {}
    box = inputs.get(EXCHANGE_INPUT)
    if not isinstance(box, dict) or box.get("type") != "boolean":
        found.append(("release-pr.yml",
                      f"has no boolean input {EXCHANGE_INPUT}; Create release PR cannot "
                      "choose whether the release goes to the Checkmk Exchange. Add it "
                      "with the plugin's default (assets/callers/release-pr.yml shows it)"))
        return found
    for job in jobs(doc).values():
        if normal_uses(job.get("uses")) == f"{FINISH}.yml":
            given = job.get("with") if isinstance(job.get("with"), dict) else {}
            if _expression(given.get(EXCHANGE_INPUT, "")) != f"inputs.{EXCHANGE_INPUT}":
                found.append(("release-pr.yml",
                              f"finish does not pass {EXCHANGE_INPUT}: "
                              f"${{{{ inputs.{EXCHANGE_INPUT} }}}}; a cleared box would "
                              "still upload"))
    return found


def release_skip_problems(docs, assets=ASSETS):
    """D31: every job of ci.yml but ci-passed skips the pull_request run of
    the release pull request Create release PR opened. That run parks as
    action_required; approving it built and tested everything a second time
    (oetiker/mdmost run 37503956034), on a commit Create release PR had
    tested and whose results ci-passed ignores in release mode. D33 exempts
    the job that calls ri-release-verdict: on that run it is what ci-passed
    decides on."""
    doc = docs.get("ci.yml")
    if not isinstance(doc, dict):
        return []
    pattern = workflow.load(
        (pathlib.Path(assets) / "callers/release-pr-skip.yml").read_text(encoding="utf-8"))["if"]
    wanted = _unwrapped(_expression(pattern))
    # A stricter guard joined with `&&` is fine; an `||` at the top level
    # makes the whole `if:` one term and lets the release run through.
    return [("ci.yml", f"job {job_id} lacks the `if:` of assets/callers/release-pr-skip.yml "
                       "in the repo-infra skill; approving the parked "
                       "run on a release pull request would build and test everything a "
                       "second time (D31). Add it, or join it to the job's own `if:` with &&")
            for job_id, job in jobs(doc).items()
            if job_id != "ci-passed" and normal_uses(job.get("uses")) != f"{VERDICT}.yml"
            and wanted not in conjuncts(job.get("if", ""))]


def _names(value):
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _event(doc, event):
    """(True, its filter dict or {}) when `doc` triggers on `event`."""
    on = doc.get("on")
    if isinstance(on, (str, list)):
        return event in _names(on), {}
    if isinstance(on, dict) and event in on:
        return True, on[event] if isinstance(on[event], dict) else {}
    return False, {}


def callers_event(doc, event):
    """True when `doc` triggers on `event`."""
    return _event(doc, event)[0]


def _on_main(doc, event):
    """True when `event` starts the workflow for the branch main."""
    present, spec = _event(doc, event)
    if not present:
        return False
    if "branches" in spec and not any(fnmatch.fnmatchcase("main", pattern)
                                      for pattern in _names(spec["branches"])):
        return False
    return not any(fnmatch.fnmatchcase("main", pattern)
                   for pattern in _names(spec.get("branches-ignore")))


RELEASE_PR_CURRENT = "ri-release-pr-current"


def frame_problems(docs, pieces):
    """What the frames of ci.yml and release-publish.yml guaranteed before
    the callers were written by hand: their triggers, the call to
    ri-release-pr-current and the publish concurrency group."""
    found = []
    ci = docs.get("ci.yml")
    if isinstance(ci, dict):
        if not _on_main(ci, "push"):
            found.append(("ci.yml", "ci.yml does not run on push to main; main is not tested "
                                    "after a merge, and an open release pull request is not "
                                    "marked stale when main moves (D28)"))
        if not _on_main(ci, "pull_request"):
            found.append(("ci.yml", "ci.yml does not run on pull_request to main; ci-passed "
                                    "never reports on a pull request, and the ruleset that "
                                    "requires it keeps every pull request waiting"))
        if (RELEASE_PR_CURRENT in pieces
                and not calls({"ci.yml": ci}, f"{RELEASE_PR_CURRENT}.yml")):
            found.append(("ci.yml", f"ci.yml calls no {RELEASE_PR_CURRENT}.yml; an open "
                                    "release pull request is not marked stale when main "
                                    "moves (D28). Add its Call: from the catalogue"))
    publish = docs.get("release-publish.yml")
    if not isinstance(publish, dict):
        return found
    name = "release-publish.yml"
    _, spec = _event(publish, "push")
    paths = _names(spec.get("paths"))
    if not _on_main(publish, "push") or ("paths" in spec and "CHANGES.md" not in paths):
        found.append((name, f"{name} does not run on a push of CHANGES.md to main; a merged "
                            "release pull request would never be published"))
    elif paths != ["CHANGES.md"]:
        found.append((name, f"{name} runs on pushes to main beyond CHANGES.md; filter on "
                            "`paths: [CHANGES.md]` alone, since a release reaches main as a "
                            "change to that file"))
    if _event(publish, "workflow_dispatch")[0]:
        found.append((name, f"{name} has a workflow_dispatch trigger; a release is published "
                            "by merging its pull request, and a dispatch would publish "
                            "whatever CHANGES.md says on the branch it runs on. Remove it"))
    concurrency = publish.get("concurrency")
    group = concurrency.get("group") if isinstance(concurrency, dict) else concurrency
    if group != "release-publish":
        found.append((name, f"{name} lacks `concurrency: group: release-publish`; a second "
                            "merge would start a publish run while the first is still "
                            "attaching files"))
    elif isinstance(concurrency, dict) and str(
            concurrency.get("cancel-in-progress", "false")).lower() != "false":
        found.append((name, f"{name} sets `cancel-in-progress: "
                            f"{concurrency['cancel-in-progress']}`; the next push would "
                            "cancel a publish run half way, with the release partly "
                            "published"))
    return found


LIBRARY_CHECKOUT = {"repository": "${{ job.workflow_repository }}",
                    "ref": "${{ job.workflow_sha }}", "path": ".repo-infra"}


def _library_checkout(given):
    return all(str(given.get(key, "")).strip() == value
               for key, value in LIBRARY_CHECKOUT.items())


def ref_problems(doc, reserved, skip=()):
    """D28: every checkout takes `ref`, and only the release build uploads
    release-asset-* or release-files."""
    found = []
    for job_id, job in jobs(doc).items():
        if job_id in skip:
            continue
        steps = job.get("steps") if isinstance(job.get("steps"), list) else []
        for step in steps:
            if not isinstance(step, dict):
                continue
            uses = str(step.get("uses", "")).lower()
            given = step.get("with") if isinstance(step.get("with"), dict) else {}
            if uses.startswith("actions/checkout@"):
                # The library checkout of a piece (D33) reads repo-infra itself
                # at the commit the piece runs from. Only that shape is exempt:
                # in a consumer's own workflow job.workflow_repository is the
                # consumer, and a checkout of it without `ref` tests main.
                if _library_checkout(given):
                    continue
                if not _INPUT_REF.fullmatch(str(given.get("ref", "")).strip()):
                    found.append(f"job {job_id} has an actions/checkout step without "
                                 "`ref: ${{ inputs.ref }}`; it would test main while the "
                                 "release pull request says it tested the release (D28)")
            elif reserved and uses.startswith("actions/upload-artifact@"):
                artifact = str(given.get("name", ""))
                if _RESERVED.match(artifact):
                    found.append(f"job {job_id} uploads an artifact named {artifact}, a "
                                 "name reserved for the release build")
    return found


def ref_contract_problems(docs, piece_files):
    """D28 on the checkouts: the inline jobs of ci.yml and release-build.yml,
    and every project-owned workflow called with `ref`. A call that omits
    `ref` is ref_passing_problems' to report."""
    found = []
    for name, reserved, skip in (("ci.yml", True, ("ci-passed",)),
                                 ("release-build.yml", False, ())):
        if isinstance(docs.get(name), dict):
            found += [(name, p) for p in ref_problems(docs[name], reserved, skip)]
    for name, doc in docs.items():
        for job in jobs(doc).values():
            called = local_target(job.get("uses"))
            given = job.get("with") if isinstance(job.get("with"), dict) else {}
            if (called is None or called in piece_files or called in CLOSING
                    or called == "release-build.yml" or "ref" not in given
                    or not isinstance(docs.get(called), dict)):
                continue
            found += [(called, p) for p in
                      ref_problems(docs[called], reserved=name != "release-build.yml")]
    return list(dict.fromkeys(found))


def ref_passing_problems(docs, remote_docs=None):
    """D28: ci.yml and release-build.yml run on the release commit only when
    each workflow they call that declares `ref` is handed `${{ inputs.ref }}`.
    A call without it tests the commit that triggered the run, so the release
    pull request would report a test of the wrong commit as its own."""
    found = []
    for name in ("ci.yml", "release-build.yml"):
        for job_id, job in jobs(docs.get(name)).items():
            called, target = target_doc(job.get("uses"), docs, remote_docs or {})
            face = workflow.interface(target) if isinstance(target, dict) else None
            if face is None or "ref" not in face.inputs:
                continue
            given = job.get("with") if isinstance(job.get("with"), dict) else {}
            if "ref" not in given and face.inputs["ref"]["required"]:
                continue  # call_problems names the missing required input
            if not _INPUT_REF.fullmatch(str(given.get("ref", "")).strip()):
                found.append((name, f"job {job_id} calls {called}, which takes `ref`, "
                                    "without `with: ref: ${{ inputs.ref }}`; the release "
                                    "pull request would test the triggering commit "
                                    "instead of the release commit (D28). Add it"))
    return found


LEVELS = {"none": 0, "read": 1, "write": 2}
_LEVEL_NAMES = {0: "none", 1: "read", 2: "write"}
SCOPES = ("actions", "attestations", "checks", "contents", "deployments", "discussions",
          "id-token", "issues", "models", "packages", "pages", "pull-requests",
          "repository-projects", "security-events", "statuses")


def grant(value):
    """{scope: level} for a `permissions:` value, or None when there is none."""
    if value is None:
        return None
    if value in ("read-all", "write-all"):
        # GitHub has no read level for id-token.
        return {scope: 1 if value == "read-all" else 2
                for scope in SCOPES if value == "write-all" or scope != "id-token"}
    if isinstance(value, dict):
        return {scope: LEVELS.get(str(level), 0) for scope, level in value.items()}
    return {}


def _own_value(doc, job):
    mine = job.get("permissions")
    return mine if mine is not None else doc.get("permissions")


def _own(doc, job):
    return grant(_own_value(doc, job))


def invalid_grant(value):
    """Why GitHub refuses a `permissions:` value, or None."""
    if isinstance(value, str) and value not in ("read-all", "write-all"):
        return (f"`permissions: {value}`, which GitHub does not accept: write read-all, "
                "write-all or a mapping of scopes")
    if isinstance(value, dict):
        for scope, level in value.items():
            if str(level) not in LEVELS:
                return (f"`{scope}: {level}`, which GitHub does not accept: each scope "
                        "takes read, write or none")
    return None


def needed(name, docs, seen=(), remote_docs=None):
    """The permissions the jobs of workflow `name` ask for (D30). A job that
    declares none asks for what the workflows it calls ask for, a piece of
    repo-infra included (D33)."""
    doc = docs.get(name)
    if not isinstance(doc, dict) or name in seen:
        return {}
    total = {}
    for job in jobs(doc).values():
        want = _own(doc, job)
        if want is None:
            uses = job.get("uses")
            called, _ = target_doc(uses, docs, remote_docs or {})
            want = (needed(called, _docs_of(uses, docs, remote_docs or {}), seen + (name,),
                           remote_docs) if called else {})
        for scope, level in want.items():
            total[scope] = max(total.get(scope, 0), level)
    return total


def permission_text(levels):
    ordered = sorted(levels.items(), key=lambda item: (-item[1], item[0]))
    return ", ".join(f"{scope}: {_LEVEL_NAMES[level]}" for scope, level in ordered if level)


def _starts_runs(doc):
    """True when the workflow has a trigger besides workflow_call."""
    on = doc.get("on")
    if isinstance(on, str):
        return on != "workflow_call"
    if isinstance(on, (list, dict)):
        return any(trigger != "workflow_call" for trigger in on)
    return False


def permission_problems(docs, remote_docs=None):
    found = []
    for name, doc in docs.items():
        for job_id, job in jobs(doc).items():
            uses = job.get("uses")
            called, target = target_doc(uses, docs, remote_docs or {})
            if called is None or not isinstance(target, dict):
                continue
            want = needed(called, _docs_of(uses, docs, remote_docs or {}),
                          remote_docs=remote_docs)
            value = _own_value(doc, job)
            invalid = invalid_grant(value)
            if invalid:
                found.append((name, f"job {job_id} grants {invalid}"))
                continue
            have = grant(value)
            if have is None:
                # A called file inherits what its caller grants, and the
                # caller is checked against this file's needs. A file with a
                # trigger of its own also starts runs, with nothing above it.
                if want and _starts_runs(doc):
                    found.append((name, f"job {job_id} declares no permissions; {called} "
                                        f"needs {permission_text(want)}. Grant them on the job"))
                continue
            short = {scope: level for scope, level in want.items() if have.get(scope, 0) < level}
            if short:
                said = value if isinstance(value, str) else permission_text(have) or "nothing"
                found.append((name, f"job {job_id} grants {said} "
                                    f"and {called} needs {permission_text(short)}; GitHub "
                                    "refuses to start the run"))
    return found


def unreadable_concerns(docs, pieces):
    """The files that failed to read and that check has a stake in: a core
    caller, a file a readable workflow calls, a file whose marker names a
    piece, and a file one of these calls by the text of its `uses:` lines.
    The reader follows a subset of YAML; a repository's own deploy workflow
    written with a flow mapping or an anchor, which GitHub accepts, would
    otherwise keep check at exit 1 for a file repo-infra never reads."""
    unreadable = {name: doc for name, doc in docs.items()
                  if isinstance(doc, workflow.ReadError)}
    found = {name for name, doc in unreadable.items()
             if name in CORE_CALLERS or getattr(doc, "marker", None) in pieces
             or calls(docs, name)}
    todo = list(found)
    while todo:
        for called in getattr(unreadable[todo.pop()], "calls", ()):
            if called in unreadable and called not in found:
                found.add(called)
                todo.append(called)
    return found


def action_test_problems(docs):
    """D33: a piece in oposs/repo-infra cannot call a workflow of the
    repository that calls it, so ci.yml calls action-test.yml itself."""
    ci = docs.get("ci.yml")
    if not isinstance(ci, dict):
        return []
    targets = {normal_uses(job.get("uses")) for job in jobs(ci).values()}
    if "ri-ci-github-action.yml" in targets and "action-test.yml" not in targets:
        return [("ci.yml", "ci.yml calls ri-ci-github-action and not ./.github/workflows/"
                           "action-test.yml; the action's own test never runs. Add the job "
                           "`action-test` from the catalogue entry of ri-ci-github-action")]
    return []


def remote_call_problems(job_id, job, remote_docs, home):
    """D33: a consumer calls a piece of repo-infra at @v2, the tag every
    release moves; repo-infra calls its own pieces through ./. P9 of the
    plan: workflows of other repositories are not reviewed."""
    uses = job.get("uses")
    file, ref = home_call(uses)
    found = []
    if home:
        found.append(f"job {job_id} calls {uses}; repo-infra calls its own pieces through "
                     "./ so a pull request runs the pieces it changes (D33)")
    elif file not in remote_docs:
        return [f"job {job_id} calls {uses}, which is not a piece of repo-infra"]
    elif ref != MAJOR:
        found.append(f"job {job_id} calls {uses}; call repo-infra's pieces at @{MAJOR}, "
                     "the tag every release moves (D33)")
    return found + call_problems(job_id, job, file, remote_docs.get(file), remote=True)


def local_call_problems(job_id, job, docs, pieces, remote_docs, home):
    """A local call; in a consumer a call of a copied remote piece is the v1
    layout (D30), which apply migrates (D33)."""
    uses = job.get("uses")
    file = local_target(uses)
    if not home and file in remote_docs:
        piece = next(p for p in pieces.values()
                     if p.remote and pathlib.PurePosixPath(p.target).name == file)
        return [f"job {job_id} calls {uses}, a copy of the piece (v1 layout); call "
                f"{piece.uses} and run apply to migrate (D33)"]
    return call_problems(job_id, job, file, docs.get(file))


def validate(docs, pieces, assets=ASSETS, home=False):
    """Every finding about the callers in `docs`. `home` is true in repo-infra
    itself, which calls its pieces through ./ (D33)."""
    piece_files = {pathlib.PurePosixPath(p.target).name
                   for p in pieces.values() if p.workflow}
    remote_docs = {pathlib.PurePosixPath(p.target).name: workflow.load(p.files[p.target])
                   for p in pieces.values() if p.remote}
    concerns = unreadable_concerns(docs, pieces)
    items = [Item("callers", name, "problem", f"cannot be read: {doc}")
             for name, doc in docs.items() if name in concerns]
    items += [Item("callers", name, "missing", f"not there; {why}")
              for name, why in CORE_CALLERS.items() if name not in docs]
    for name, doc in docs.items():
        for job_id, job in jobs(doc).items():
            uses = job.get("uses")
            if home_call(uses) is not None:
                said = remote_call_problems(job_id, job, remote_docs, home)
            elif local_target(uses):
                said = local_call_problems(job_id, job, docs, pieces, remote_docs, home)
            else:
                continue
            items += [Item("callers", name, "problem", p) for p in said]
    found = (closing_problems(docs, assets) + changelog_problems(docs, assets)
             + release_skip_problems(docs, assets)
             + release_pr_problems(docs, pieces)
             + finalize_problems(docs, pieces)
             + checkmk_exchange_problems(docs, pieces)
             + frame_problems(docs, pieces)
             + ref_contract_problems(docs, piece_files)
             + ref_passing_problems(docs, remote_docs)
             + action_test_problems(docs)
             + permission_problems(docs, remote_docs))
    return items + [Item("callers", name, "problem", detail) for name, detail in found]
