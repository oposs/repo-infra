# Conventions

House rules that are not derivable from the repository you are standing in.
Facts with values (action majors, the ruleset payload) live in
`assets/manifest.json` and `assets/gh/ruleset-main.json`. This file carries only
the reasoning that made those values the way they are, and the traps a model
reaches for by default instead.

## `### New`, never `### Added`

Keep a Changelog calls the section `### Added`. This project's roller matches
literally on `### New`. A model told only "use Keep a Changelog" writes
`### Added` with full confidence, and the roller finds nothing under
`[Unreleased]` to move. There is no error, just an empty release notes section, on
a release that has content. Nothing fails; the section is just gone.

## `actions/github-script` injects ten names into every `script:` block

`context`, `core`, `github`, `octokit`, `getOctokit`, `exec`, `glob`, `io`,
`require`, `__original_require__`. Declaring a variable with any of these names
shadows the injected one at best, and at worst collides at parse time before a
single line of your script runs.

`io` is the one that actually happened here: the release workflows named their
file-access object `io`, and the step died with
`SyntaxError: Identifier 'io' has already been declared` before executing
anything: an entire release attempt, gone with no useful log. It is `fileIO`
now, in every workflow that touches files through github-script.

## A required job carries no `name:`

A workflow's `name:` is what a human reads in the Actions UI. A job's **check
context** (what the ruleset actually matches against) is its job id, unless
the job also sets `name:`, in which case the context becomes that name instead.
`changelog-updated` and `ci-passed` are job ids with no `name:` for exactly this
reason: give either one a friendly `name:` later and the check context changes
with it, silently un-requiring the check the ruleset was written against. Every
*other* job in a caller or a piece is free to carry a `name:`; only the two the
ruleset names by id are not.

## Never add `paths` or `paths-ignore` to a required workflow

Two different things can skip work, and GitHub reports them differently:

| What is skipped | Reported as | Effect on a required check |
|---|---|---|
| a **job**, by a job-level `if:` | Success | merges fine |
| a **workflow**, by `paths`/`paths-ignore`/`branches` filtering | stays Pending | blocks the pull request forever |

`ci.yml` and `changelog.yml` are required by the ruleset, so neither carries a
workflow-level `paths` or `paths-ignore` filter, ever. Conditional work moves
inside a job instead. A `branches: [main]` filter is fine on `pull_request`
because it matches the PR's base, which is what the ruleset gates; it is not a
license to add a `paths` filter alongside it.

## `dtolnay/rust-toolchain@stable` is meant to stay a branch reference

It looks like a version that dependabot forgot to bump. It is not a version at
all: `@stable` tracks the toolchain channel, not a tagged release of the
action, and dependabot correctly leaves branch references alone. Do not "fix"
it to a SHA or a version tag; that pins the Rust toolchain to whatever was
current on the day of the pin, which is the opposite of what this line is for.

## The workflow library is CommonJS, not ESM

`.github/workflows/lib/*.js` in repo-infra, which the workflows load from the
repo-infra commit they were called from, uses `require()` and `module.exports`, because
that is what `actions/github-script` provides to a `script:` block, and there is
no way to `import` an ES module into one. An editor with type-aware completion
will suggest `import`/`export` the moment it sees a `.js` file; the suggestion
is wrong for this directory specifically, not a style preference to override.

## `.github/repo-infra.json` holds what a caller cannot say

The file keeps what the release machinery (`release-pr.yml`, `lib/*.js`) reads,
what cannot be seen in a caller, and the `exceptions` the shape review reads
(D32, which amends D30 here). Nothing writes it: it is hand-edited, and `check`
and `apply` only read it. `check` reports a key it does not read as a
`problem`, and the keys of the old assembler (`ecosystems`, `ci`, `publish`,
`build`, `release_build`, `answers` and the three that ended in `_local`) as
`problem` too, so a migrated repository is told to remove them (D30). The
callers state the same facts directly. D30 also removed `skip`; a repository
that still has it is told to rename it to `exceptions` and to rewrite its keys
as rule ids.

- `version_files`: where the release writes the version, and what it reads back
  to confirm the write took (D5, D6). `references/onboarding.md` has the entries
  per build file, including one `Cargo.lock` entry per released crate.
- `release_assets`, `release_files`: every file the release must carry, as name
  patterns, and the repository paths the build may rewrite (D26). `check`
  refuses a `release_files` entry that is `CHANGES.md`, a version file or under
  `.github/`.
- `gitea_packages`: the Gitea server (`url`), the owner and the channels
  `ri-publish-gitea` uploads to. `references/release-flow.md` has the shape.
- `moving_major_tag`: whether publishing also moves a floating `vN` tag
  alongside the exact `vN.N.N` one. Off by default; most consumers pin exact
  tags, and a floating major tag is a promise to keep it working forever.
- `rust`: the crates `ri-ci-rust` lints and tests (D24, below). It stays because
  `lib/rust-plan.js` reads it at run time (Decision G of D30).
- `dependabot`: further directories per ecosystem for `.github/dependabot.yml`,
  for a Cargo, npm, bun, pip or Go project that is not part of the one at the
  top, for example `{"cargo": ["/tools/gen"]}` (#117). The ecosystem's entry
  then reads `directories:`, with `/` first when a caller builds the ecosystem
  at the top. The key may also name an ecosystem no CI piece builds, because
  the repository's CI for it is project-owned, for example `{"pub": ["/"],
  "bundler": ["/"]}` for a Flutter app released with fastlane (#152); that
  entry covers the listed directories only. `check` refuses a name that is
  not a Dependabot `package-ecosystem`, `github-actions`, `/` for an
  ecosystem a caller builds at the top, and a path that does not start with
  `/`, ends in `/`, holds `.` or `..`, or is listed twice.
- `exceptions`: one reason per rule id of `references/project-shape.md`, for a
  rule that does not apply to this repository (D32). `check` reports a value
  that is not an object of non-empty strings; only the shape review reads the
  ids and the reasons.
- `prepare`: the shell command a piece runs before its first `make` (D39,
  "Preparing a tree before make" below). `check` reports a value that is not a
  non-empty string.

`ri-publish-crates-io` carries a prerequisite that lives outside the repository:
crates.io pins a Trusted Publisher to a *(repository, workflow filename)* pair,
and the filename is the caller's `.github/workflows/release-publish.yml`. A crate
that published before it was converted has its publisher registered against its
old workflow name, and that pin does not follow the rename. Register a new
Trusted Publisher per publishable crate before the first converted release, or
the release stays a draft and the crate never ships. `check` queries GitHub, not
crates.io, and cannot see this.

A crate new to crates.io has the same prerequisite, one step earlier: crates.io
registers a Trusted Publisher only for a crate that exists, so Trusted
Publishing cannot create one. When a release adds a crate, `ri-publish-crates-io`
stops before it uploads anything and names the new crates. Publish that release
once by hand with an API token (`cargo publish --workspace --locked` on the
release commit), register the Trusted Publisher for each new crate, then re-run
the failed jobs; the re-run finds every crate on crates.io and finishes the
release.

`ri-publish-cpan` (D41) uploads with a PAUSE account: the secrets `PAUSE_USER`
and `PAUSE_PASSWORD`, on the repository, or on the organisation when every
CPAN distribution there uploads under one account. The job fails and names a
secret that is empty. PAUSE accepts a file name once per account: a re-run
that finds the name taken counts the file as uploaded, and a release whose
tarball was uploaded by hand under the same name passes the same way. PAUSE
mails its indexing report to the account; the job does not see it, so a
distribution PAUSE accepts but cannot index shows only in that mail.

`ri-publish-checkmk-exchange` (D42) uploads the release's MKP to the Checkmk
Exchange with the secrets `CHECKMK_EXCHANGE_REMEMBER` and
`CHECKMK_EXCHANGE_TOTP`. Both are organisation secrets for every `cmk-oposs_*`
repository, so one account serves them all. The Exchange has no API, and the
job logs in the way a browser does. `CHECKMK_EXCHANGE_TOTP` is the base32 secret
of the account's two-factor login. `CHECKMK_EXCHANGE_REMEMBER` is the cookie a
login with "Remember me" sets: log in on exchange.checkmk.com, open the
developer tools of the browser, choose Application, Cookies, and copy the
cookie whose name starts with `remember_web_` as `<name>=<value>`. The cookie
lasts 400 days. A logout of the account probably ends it; untested. So nobody
logs the account out in a browser after copying it. The job fails and names a
secret that is empty, and fails when the Exchange no longer accepts the cookie; then
copy a new one.

A plugin the Exchange does not know yet needs `checkmk_exchange_icon` in
`.github/repo-infra.json`, the icon's label as the picker on
exchange.checkmk.com/packages/new shows it, for example `"Storage"`, and a
`README.md`, whose text becomes the description of the new package. The
Exchange takes no images, no raw HTML and no relative links, so images become
links, relative links point at the release commit, and every tag, in code
too, gets guillemets for angle brackets (`<version>` becomes `‹version›`).
Create release PR of a Checkmk plugin has a box "Upload to the Checkmk
Exchange" (input `checkmk_exchange`, handed to `finish`); its default in
`release-pr.yml` is the plugin's choice, `false` for a plugin that stays off
the Exchange. A cleared box labels the release pull request
`no-checkmk-exchange`; the label decides at the merge, and adding or removing
it before then changes the outcome. The Exchange job's `if:` reads
`needs.publish.outputs.checkmk_exchange`.
It takes 5000 characters; a longer README is cut at a heading and ends with a
link to the full README on GitHub. Checkmk
reviews every new version and every new package before the Exchange shows it,
so a green job means the upload was accepted, not that the version is
published. A re-run posts nothing the Exchange already holds: a version in
review or published ends the job with a notice.

## Preparing a tree before make (D39)

A checkout is not always ready for `make`. A repository with `configure.ac`
has no `Makefile` until `./bootstrap` and `./configure` have run; a CMake or
Meson project generates its build files first. Every piece that runs `make` on
the runner therefore runs one step, `Prepare the tree (D39)`, before its first
`make`:

| `prepare` key | `configure.ac` | The step runs |
|---|---|---|
| set | either | the host toolchain if `configure.ac` exists, then `prepare` |
| absent | present | the host toolchain, then `./bootstrap && ./configure` |
| absent | absent | nothing |

- `prepare` in `.github/repo-infra.json` is one shell command, for example
  `"prepare": "cmake -B build"`. The step reads the key at the top of the
  checkout and runs the command with `bash -e -o pipefail -c` in the directory
  the piece runs `make` in: the top, or `directory` in `ri-ci-container` and
  `ri-release-distro-packages`. A failure inside a pipe, such as
  `cmake -B build | tee log`, fails the step.
- The host toolchain is the fixed line of D16: autoconf, automake, gettext and
  podman. A project with `configure.ac` and its own `prepare` still gets it,
  so the command can call `./bootstrap`.
- A command that fails fails the job. A `prepare` that is not a string fails
  the step; an empty one counts as absent, and `check` reports both.
- `./configure` checks the project's dependencies on the runner, also in a
  job that only builds the man page. The project's CI job runs the same
  `configure`, so a missing library fails there first. A project converted to
  the container driver (D18) configures without those checks.
- The container legs of `ri-release-distro-packages` do not run the step:
  they run `make` in their image, and the Containerfile prepares the tree.

The step has the same text in every piece. `tests/test_prepare_step.py` finds
every job whose script calls `make` and compares its step with the one in
`ri-ci-man`, so a new piece that runs `make` fails the test until it carries
the step.

## The Containerfile contract (D18)

repo-infra owns the *shape* of the build environment; the project owns its
*content*. The `Containerfile` is therefore the project's own file and is not
shipped, versioned or drift-checked -- every project must edit it to name its
own packages, and a checker could not tell an intended edit from a stale copy.

The pieces are `container-m4` (`m4/repo-infra-container.m4`) and `container`
(`build/container.mk`), which together make the tree a container driver.
Nothing installs them automatically; it is a decision, made with
`apply --item container-m4` and `apply --item container`.

What it must do, so the driver targets can reach it:

1. **Carry the autotools toolchain** -- `autoconf`, `automake` and `make` are in
   the image, because the image's build phase runs them.
2. **Run the real build in its build phase** --
   `./bootstrap && ./configure --disable-container && make && make install`.
   `configure` does not exist in a fresh checkout, so the image must bootstrap
   first. `--disable-container` names the semantics, not the location: it means
   "do the real build in this tree", which is also what a distro packager on a
   bare build host wants.
3. **Leave the build tree at `/src`** -- `make dist` and `make check` are run
   against that path from outside.
4. **List itself in `EXTRA_DIST`** -- `build/container.mk` and
   `m4/repo-infra-container.m4` are distributed automatically (an included
   fragment and a macro directory), but the project's own `Containerfile` is
   not, so without this a released tarball extracts to a tree `configure`
   refuses in its default mode: `no Containerfile in . -- write one, or pass
   --disable-container to build in this tree.`
5. **Provide GNU tar** -- automake 1.17+ defaults `AM_INIT_AUTOMAKE`'s archive
   format to `ustar`, and busybox tar cannot write that format, so on an image
   whose default `tar` is busybox (Alpine's, for example) automake's probe
   fails and it silently falls back to `am__tar=false`: `make dist` then exits
   0 having archived nothing.

`configure.ac` calls `REPO_INFRA_CONTAINER` and wraps its own dependency checks.
The macro installs to `m4/repo-infra-container.m4`, so the project must also
declare its macro directory -- without it, `aclocal` never sees the file, and
`autoreconf` fails with `CONTAINER_DRIVER does not appear in AM_CONDITIONAL`,
an error that points at this fragment for a line the project never wrote:

    AC_CONFIG_MACRO_DIRS([m4])

    REPO_INFRA_CONTAINER
    AS_IF([test "x$enable_container" = xno], [
      dnl librrd, RRDs, everything real -- probed here and nowhere else
    ])

and in `Makefile.am`, so a bare `aclocal` run finds it too:

    ACLOCAL_AMFLAGS = -I m4

**Single-file test runs.** `make test-dev TARGET=t/foo.t` reaches one file
through `make check TESTS=<file>`. Automake honours a command-line `TESTS=`
override, so a project that lists its tests in `TESTS` needs to do nothing. A
project that drives `prove` itself from `check-local` must honour `TESTS` the
same way.

**`test-dev` needs `TEST_DEV_MOUNTS`.** The project declares, in its own
`Makefile.am` before the include, which directories hold the interpreted source
it wants to edit and re-run against without rebuilding the image:

    TEST_DEV_MOUNTS = lib t bin/plugins

There is no way for the fragment to guess this list -- a blanket mount of the
whole tree would hide everything `configure` generated inside the image -- so
`test-dev` refuses with a usage message when it is unset, the same way it
refuses a missing `TARGET`, rather than silently testing the image's baked-in
copy instead of the file just edited.

**What `Makefile.am` must look like.** The test target is `check`, which
automake generates (#100). The project defines no `test:` and no `check:` of
its own, and includes the fragment last:

    include $(top_srcdir)/build/container.mk

In driver mode the fragment replaces the recipes of `check-am` and
`check-recursive`, the two rules automake's `check:` depends on, with one that
runs `make -C /src check` in the image. A rule named `check` in the fragment
would only add to automake's, and the suite would run on the host before the
container. Tests the project hangs on `check-local` run only in the container
for the same reason. In native mode the fragment defines nothing, and `make
check` is automake's own.

**`make install` needs `DESTDIR`.** In driver mode, `make install` without
`DESTDIR` refuses with a usage message rather than mounting the host's
`$(prefix)` read-write into the container.

## The Containerfile contract for container-make (#94)

`container-make` (`build/container-make.mk`) is for a project without autotools.
`make check` builds the image from the project's `Containerfile` and runs the
project's own `make check` in it, with the checkout mounted read-write at `/src`.
Every other target runs on the host. The `Containerfile` stays the project's own
file, as in the D18 contract. Its points differ, and the autotools points
(bootstrap, `--disable-container`, `EXTRA_DIST`, GNU tar) do not apply:

1. **Hold the tools only.** No `COPY` of the tree: the checkout is mounted at
   `/src` at run time.
2. **Carry `make` and everything `check` needs**, including the ecosystem
   toolchain, for example `FROM rust:1-trixie`. The driver itself needs `sh`,
   `find`, `stat` and `chown`.
3. **Do not set `USER`.** The tests run as root, and the driver hands the
   checkout back to its owner before and after the run.
4. **Install the tools the runner image had.** A tool the tests used without
   saying so, such as `cpio`, shows up as a failure in the minimal image. The
   fix belongs in the `Containerfile`.
5. **Keep the container's build output apart from the host's** when both write
   to the same directory. For Rust: `ENV CARGO_TARGET_DIR=/src/target/container`.
   Without it the container's `rustc` and the host's overwrite each other's
   artifacts in `target/`, and every build starts from scratch.
6. **Keep the download caches under `/root`, and install nothing into `/root`.**
   The driver mounts a named volume there. The official images put the caches
   elsewhere, so after the toolchain setup a Rust `Containerfile` sets
   `ENV CARGO_HOME=/root/.cargo` and a Go one `ENV GOPATH=/root/go`. The
   tools stay where the base image put them. Changes to `/root` in the image
   stay hidden behind the volume until `make container-clean`.
7. **Install a pinned toolchain in the image.** A Rust project with a
   `rust-toolchain.toml` names the same version in the `Containerfile` with
   `RUN rustup toolchain install <version>`. Otherwise rustup downloads it into
   `/usr/local/rustup` on every run, outside the cache volume.
8. **For `ri-release-distro-packages` (D38), take the base image as an
   argument and name the tool stage.** Start with
   `ARG BASE=docker.io/library/debian:13` and
   `FROM ${BASE} AS build-deps`. `container-make` builds with the default; the
   piece builds with `--build-arg BASE=<image of the release> --target
   build-deps`. A D18 `Containerfile` keeps its later stages after
   `build-deps`, which the piece does not build.
9. **Install the build dependencies of every family in one `RUN`.** It reads
   `ID` and `ID_LIKE` from `/etc/os-release` and runs `apt-get`, `dnf` or `apk`
   with that family's package names. The image is built without a build
   context, so the list stays in the `Containerfile`.

### Detecting the container

"Inside" means that the driver started this run, and nothing else. The driver
starts the container with `REPO_INFRA_USE_CONTAINER=no`. A developer machine, a
toolbox, a devcontainer and a CI runner, container-based or not, count as the
host, so `make check` there builds the image and runs the tests in it.

- `REPO_INFRA_USE_CONTAINER=no`: `CONTAINER_DRIVER` is `no`, the fragment
  defines nothing, and the project's own `check` runs here. This is also the
  switch for running the tests natively on the host.
- `REPO_INFRA_USE_CONTAINER=yes` or unset: `make check` goes through the image.
- Any other value is an error that names the two.

The variable is not called `REPO_INFRA_CONTAINER`: that is the m4 macro of
`container-m4`, and m4 expands it inside a `configure.ac` that mentions it.

The project includes the fragment before its first rule and guards its own
`check:` with the variable the fragment sets:

    include build/container-make.mk

    ifeq ($(CONTAINER_DRIVER),no)
    check: fmt-check lint test-unit
    endif

Without the guard, the host defines `check` twice and make warns "overriding
recipe for target 'check'". The test target is `check`, as the GNU coding
standards name it. The inner `make check` receives the variable assignments of
the outer command line, so `make check TEST=foo` reaches the project's `check`.
`-j` and the jobserver do not cross into the container; a project that wants
parallel jobs sets them in its own `check`.

### Variables and targets

The project sets these before or after the include:

- `CONTAINER_ENGINE`: `podman` or `docker`. Unset, podman wins when both exist.
- `CONTAINER_TAG`: The tag of the built image. The default is the checkout's
  directory name, cleaned to lowercase, plus `-ci:local`. Two checkouts with the
  same directory name share the tag and the cache volume; this separates them.
- `CONTAINER_DEVICES`: Host devices to pass in, for example `/dev/kvm`. One that
  is absent on the host is skipped with a notice.
- `CONTAINER_OPTS`: Extra engine options, for example `--cpus=4 --memory=6g`. It
  must not hold `--group-add`.

`make container-clean` removes the cache volume. The volume is named
`<project>-ci-home`, where `<project>` is the directory name of the main
checkout, so all worktrees of one project share one cache. In a git submodule
that directory is `modules`, so the volume reads `modules-ci-home`; set
`CONTAINER_TAG` to get a distinct name.

### Host requirements

- With docker, the image must land in the local image store. A buildx builder
  with the `docker-container` driver does not load it, and the run then fails
  with "Unable to find image". `docker buildx ls` shows the driver; switch to
  the default builder with `docker buildx use default`.
- Without a container engine, `make check` fails with a message that names
  `REPO_INFRA_USE_CONTAINER=no`. Every other target works, because the engine is
  looked up only in the recipes of `check` and `container-clean`.

CI calls `ri-ci-container`, which runs `make check` through the same file under
docker.

## Project-owned workflows (D20, D25, D28)

`ci-local.yml`, `release-build-local.yml` and `action-test.yml` belong to the
repository and are called from its callers. The contract is in
`references/onboarding.md`, under "Project-owned workflows".

## The `rust` key (D24)

    "rust": {
      "lint": ["mdmost"],
      "test": ["mdmost", "pulldown-latex"],
      "tested_elsewhere": ["syntect"]
    }

- `lint`: crates that `rust-check` runs `cargo fmt --check -p` and
  `cargo clippy --all-targets -p <name> --no-deps -- -D warnings` on.
  Leaving `lint` out lints the whole workspace.
- `test`: crates that `rust-test` runs `cargo test -p` on, one matrix leg per
  crate. Required whenever the key is present.
- `tested_elsewhere`: workspace members whose tests run outside `rust-test`,
  for example in `ci-local.yml`. The standard runs nothing for them and cannot
  confirm that anything else does.

`rust-plan` reads the key at run time and fails, naming the crates involved,
when:

- a listed name is not a workspace member;
- a workspace member is in neither `test` nor `tested_elsewhere`;
- `lint` or `test` is present and empty, or `test` is missing;
- the key is absent and the workspace's default members differ from its
  members (a root `[package]`, or `default-members` in any workspace).

Without the key, a workspace whose default members equal its members runs
the workspace-wide commands as before. A repository whose default members
differ from its members must set the key. `ri-ci-rust` fails on the
pull request that adopts it, with a message naming the members and the key, until it does.

## Secrets of called workflows (D33)

A call of a repo-infra workflow passes each secret by name:

```yaml
    secrets:
      GITEA_PACKAGE_TOKEN: ${{ secrets.GITEA_PACKAGE_TOKEN }}
```

`secrets: inherit` on such a call delivers empty secrets, because the called
workflow belongs to another organisation. The run starts and a publish fails late,
so `check` reports the call. `secrets: inherit` is for calls of the repository's own
`release-build.yml`, `ci.yml` and `action-test.yml`.

The example is a call of `ri-publish-gitea`, whose optional secret
`GITEA_PACKAGE_TOKEN` is passed under the name of the repository secret.
`ri-publish-tag` takes no secrets: it tags and moves a major tag with the job's
own token.

## Changelog fragments (D40)

A repository opts in with a note at the top of `CHANGES.md`, in the header above
the first `## ` heading. A header line matching
``^Changelog fragments: `([^`]+?)/?` `` names the fragment directory. The note
is the whole switch: there is no key in `.github/repo-infra.json` and no input
on a piece. A repository without the note works as before.
`apply --item changelog-fragments` writes the note, which is never part of a
bare `apply`, since how a repository collects entries is its own choice. The
directory is a relative path inside the repository; the tools refuse an absolute
one, one with `..`, `.github` or a path under it, and `CHANGES.md`.

With the note, `CHANGES.md` has no `## [Unreleased]` heading. A file with both is
refused ("the switch to fragments is not finished").

- **Directory and sections:** a fragment is `<dir>/<section>/<name>.md`, with
  `<section>` one of `new`, `changed` and `fixed`. They roll into `### New`,
  `### Changed` and `### Fixed`, in that order. Files directly in `<dir>` are
  allowed; `apply` writes a `README.md` there. Any other directory under `<dir>`,
  any other file under a section, and a subdirectory of a section are refused.
- **Name:** `^[0-9]{8}-[0-9]{4}-[0-9a-f]{4}-[a-z0-9]+(-[a-z0-9]+)*\.md$`: the UTC
  time to the minute, 4 random hex characters, a topic. The name carries no pull
  request number, because a branch collects entries before it is pushed, and no
  host or user name, because the file stays in the Git history after the release
  deletes it. Within a section the entries are ordered by file name, as plain
  strings.
- **Body:** one or more entries. An entry is a line starting with `- ` and the
  continuation lines indented by two spaces. Blank lines between entries are
  allowed and dropped. Refused: no entry, a line starting with `#`, any other
  text.
- **Gate:** `ri-changelog` reads `CHANGES.md` at the head and at the merge
  base of the pull request, not at the tip of `main`. Against the tip, every
  open fragment pull request would fail after each release, because `main` then
  has a `## X.Y.Z` heading the branch lacks. A pull request opened before the
  switch is judged by the classic rules for the same reason. The cases:
  - **Note at both:** the header and the list of `## ` headings must stay as
    they are; text inside a released section may change (a typo, a wrong issue
    tag) but may not gain an entry, which the next release would leave out. Every added, changed or renamed file under `<dir>` must follow the
    rules above. The pull request needs one added, changed or renamed fragment,
    or a change to released text only.
  - **Deleting a fragment** fails, since another pull request added it. A
    rename inside the section directories is allowed.
  - **A fragment that a release deleted in the meantime:** if the pull request
    edits it, the rebase stops on a modify/delete conflict. Drop the file with
    `git rm`, since keeping it releases the entry twice.
  - **Abandoning a release:** a pull request that removes the topmost
    `## X.Y.Z` section of a version without a `vX.Y.Z` tag. It must restore at
    least as many entries in fragments as the section held.
  - **Adding the note:** the pull request passes when it removes
    `[Unreleased]`, leaves the released sections alone, and adds at least as
    many entries in fragments as `[Unreleased]` held at the merge base.
  - **Removing the note** fails while fragment files remain. Once none remain,
    the head is judged by the classic rules and needs a non-empty
    `[Unreleased]`.
  - **Any other edit** to `CHANGES.md` outside a released section is refused.
    The label `no-changelog` still skips the whole gate, since the caller skips
    the job.
- **Roll:** `ri-release-prepare` collects the fragments into `## X.Y.Z - date`
  with `### New`, `### Changed` and `### Fixed`, each only when it has entries,
  and the release commit deletes exactly the fragments it rolled. The section
  looks like one rolled from `[Unreleased]`, so the release notes do too. With
  no fragment, prepare stops with "no changelog fragments in <dir> - nothing to
  release". A path under the fragment directory is refused as a release file,
  and so is a symbolic link in a section directory.
- **`check` and `apply`:** `check` reports the mode, and in fragment mode a
  missing directory, a remaining `[Unreleased]` and a file that breaks the
  rules. `apply --item changelog-fragments` moves each non-empty subsection of
  `[Unreleased]` into one fragment, in the old order. It refuses, and writes
  nothing, when there is no `CHANGES.md` or no `## [Unreleased]` heading, when
  the note is already there or names a refused directory, when `CHANGES.d/`
  already exists, when a release pull request is open or the newest release in
  `CHANGES.md` has no tag, and when `--from` is given. It also refuses an entry
  the rules cannot hold and names it: text before the first subsection, an entry
  under a subsection other than New, Changed or Fixed (such as `### Removed`),
  an empty `-` item, a line starting with `#`, and text outside a `- ` item. The
  agent rewrites such entries in `CHANGES.md`, the owner looks at the rewrite,
  and the item runs again.

The rules are implemented twice: `.github/workflows/lib/fragments.js` for the
gate and the release, `repo_infra/fragments.py` for `check` and `apply`. A shared
fixture, `tests/fixtures/changelog-fragments/cases.json`, holds the cases both
must agree on. A change goes into both.

## Markers and bytes (D30, D33)

A workflow piece called at `@v2` carries the marker `# repo-infra: <piece> v2` on
its first line. The tag is the version: within `v2` the interface of a piece only
grows, and `v3` changes every marker. Pieces have no version of their own and no
bytes to compare, because a repository never holds a copy.

The rest of this section is about the pieces a repository holds: the build files
and `dependabot.yml`. Each carries a marker on its first comment line: `# repo-infra: <piece>
vN` (`dnl repo-infra:` in m4, `-- repo-infra:` in the Lua filter). The marker says
which version the file claims to be. The
bytes say whether it is that version: `check` hashes the file and compares it
with every published version of the piece in `assets/generations.json`, so a
copy is `current`, `outdated` (an older published version) or `edited` (no
published version). A hash does not report drift on every repository, because a
piece carries no repository-specific text and a repository never has a reason
to change one.

This supersedes two earlier rules. D11 ("markers, never content hashes") held
while the standard assembled `ci.yml` from blocks and a project name, an extra
matrix target or a publish job was a legitimate local edit that a hash could not
tell from an upgrade. The repository's own text lives in callers, so the hash now
has one meaning. D29 (a hash suffix on the first
marker line, written by `apply` so it could tell its own output from an edit)
goes for the same reason: the published hashes answer that question without
writing anything into the file. A file still carrying a stamp from v0.3.1 reads
as its version, because `check` ignores the suffix.

A marker and `CHANGES.md` can answer "did this version ship?" differently, and
that is by design. The marker counts every version a piece ever reached,
including one that only lived on a branch; `CHANGES.md` records what a released
version added, so a version nobody outside this repository received earns no
entry.

`dependabot.yml` is the one piece whose bytes depend on the repository, an
exception to D15's rule that assets are literal files (#92). Dependabot reads
only `.github/dependabot.yml`, so the ecosystem of the repository's own code
cannot be a piece of its own, and a repository may not edit the piece to add
it. From v3 on, `check` and `apply` append one entry per ecosystem the callers'
CI pieces build (the table is `ECOSYSTEMS` in `pieces.py`, the list is in the
piece's header), and a call that passes `repository` counts for none. From
v4 on, an entry reads `directories:` instead of `directory: /` when the
`dependabot` key of `.github/repo-infra.json` lists directories for its
ecosystem (#117). A call that passes a `directory` below the top, such as
`ri-ci-node-pnpm` with `directory: player`, puts that directory in its
ecosystem's entry, and `/` stays out of the entry unless another call builds
the ecosystem at the top (#151).
From v5 on, the key may name an ecosystem no CI piece builds, and its entry
holds only the listed directories (#152). The names are
`DEPENDABOT_ECOSYSTEMS` in `pieces.py`, taken from Dependabot's schema.
`generations.json` records the asset, which is the file for a repository that
calls none of them; `check` strips the appended entries before it looks for the
version, and the bytes are current only when they equal the file rendered for
the repository's callers. A v3 file rendered for other callers reads
`outdated`. A change to the text of an entry must keep the old text
strippable, or every copy of the older version reads `edited`.

An `edited` piece is merged by hand (`commands/apply.md`). A file whose marker
claims the current or a newer version than the plugin ships is never written and
never merged: there is nothing to merge into it, and writing it would be a
downgrade.
