# Perl Makefile.PL distributions: the tarball and the CPAN upload

Date: 2026-12-04
Status: on the branch `feat/perl-mkpl-release`; the proof run with
oetiker/callbackery is open
Decision: D41 (a release-build piece for Makefile.PL tarballs and a publish
piece for CPAN; changes nothing in the release flow of D28 and nothing in an
existing piece)

## Why

CallBackery is a Perl library on CPAN, built with ExtUtils::MakeMaker from a
`Makefile.PL` and without `configure.ac`. It releases with a `dist.sh` run
by hand: `perl Makefile.PL`, `make dist`, then `cpan-upload` with the
author's PAUSE account. `ri-ci-perl-mkpl` covers its CI, but the standard had
no piece that builds a `Makefile.PL` tarball and none that uploads to CPAN.
`ri-release-source-tarball` builds `make dist` for autotools only: its
preparation runs `./bootstrap` and `./configure`, and it neither runs
`perl Makefile.PL` nor checks the version of the file it uploads. The owner
ruled on 2026-12-04 that the standard gets two pieces, and that the build is a
piece of its own rather than an extension of `ri-release-source-tarball`,
because `Makefile.PL` is specific enough to deserve one.

## Decision

D41: `ri-release-perl-mkpl-tarball` builds the CPAN tarball of the release,
and `ri-publish-cpan` uploads it to PAUSE.

**The build.** The interface is the one of `ri-release-source-tarball`:
`version` and `ref` from `release-build.yml`, `repository` as every piece
has it (D33), `contents: read`. The job does what `ri-ci-perl-mkpl` does
before its tests, in the same order: checkout of `ref`, Perl 5.40,
`perl Makefile.PL`, the preparation step of D39 and `make thirdparty`, which
installs every requirement `Makefile.PL` lists, configure and build
requirements among them. Then `make dist`. It restores no `thirdparty`
cache, so the release is not built from a cache another branch saved.

MakeMaker names the tarball `<NAME>-<VERSION>.tar.gz` from `Makefile.PL`,
with the version from the module (`VERSION_FROM`), not from the release. The
job takes the one `*.tar.gz` in the source root and refuses none, more than
one, and a name that does not end in `-<version>.tar.gz`. That check is what
makes the module version a `version_files` entry and not an afterthought: a
module the release pull request did not rewrite builds the previous version,
which PAUSE already holds. It uploads the file as `release-asset-source`; the
caller lists `*.tar.gz` in `release_assets`.

**The upload.** `ri-publish-cpan` takes `release_id` and `head` from
`ri-publish-tag` and the secrets `PAUSE_USER` and `PAUSE_PASSWORD`. Its job
needs `contents: write`, because GitHub lists draft releases only to users
with push access ("Only users with push access will receive listings for draft
releases", REST documentation of releases), the same reason
`ri-publish-gitea` has it. The job

1. fails and names the secret when `PAUSE_USER` or `PAUSE_PASSWORD` is empty.
   A secret the caller passes but nobody set arrives empty, and `cpan-upload`
   would wait for a password on its terminal;
2. reads the release's tag and its assets through the API, and refuses a
   release without exactly one `*.tar.gz` named `<name>-<version>.tar.gz`
   for that tag;
3. downloads the asset by id, installs CPAN::Uploader with cpanm, without a
   module cache, and runs `cpan-upload --config <file>`. The file is written
   with mode 600 and holds the user and the password; nothing passes the
   password on a command line, and the job never runs `--verbose`, which
   prints the request with its `Authorization` header.

The caller lists the job in the `needs:` of `finalize`, so a failed upload
keeps the release a draft.

**Re-runs.** PAUSE refuses a file name the account has uploaded before with
HTTP 409: `add_uri_continue_with_uri` in PAUSE's
`lib/pause_2017/PAUSE/Web/Controller/User/Uri.pm` sets 409 only when the
insert into `uris` fails on its unique key, `<author dir>/<file name>`, and
406 for any other database error. CPAN::Uploader then dies with
`request failed with error code 409`. The job reads that message as "already
uploaded" and succeeds with a notice, so a re-run after an upload that went
through finishes the release. PAUSE keeps the record of a deleted file, so the
same holds for a file deleted since, and PAUSE does not say whether the stored
file has the same bytes: a tarball of that name uploaded by hand also counts.
A different tarball under the same name cannot reach CPAN in any case.

## Rejected

- Extending `ri-release-source-tarball` with a `Makefile.PL` branch. The
  owner ruled against it; the two preparations share nothing but `make dist`.
- Checking CPAN or a mirror for the file before uploading. The author
  directory on a mirror lags behind PAUSE, and a file PAUSE has not processed
  yet is in none of them; the 409 is PAUSE's own answer and comes at once.
- Passing the password with `-p`. It would stand in the process list, and
  CPAN::Uploader reads the same value from its config file.
- A cache for CPAN::Uploader. The tool that holds the password is installed
  from CPAN on each run.

## Tests

`tests/test_release_perl_mkpl_tarball.py` checks the inputs, the permission,
the order of the steps and the upload, and runs the step that locates the
tarball with bash: one tarball moves to the artifact folder; none, two, one of
another version and one with a blank in its name stop the job with their
message; a tarball under `thirdparty/` is ignored. `tests/test_prepare_step.py`
counts the piece among those that run `make`, so it carries the step of D39.

`tests/test_publish_cpan.py` checks the interface, the permissions, the call
snippet and that `finalize` must need the job, and runs each step with bash:
the credential check names each empty secret; the fetch, with `gh` answering
from fixtures through the real jq, downloads the one tarball by asset id and
refuses a release without one, with two or with one of another version; the
upload, with a stand-in for `cpan-upload`, writes the config file with mode
600, keeps the password out of the arguments and the log, succeeds on 409 and
fails on 401 and 500.

The upload step was also run with the real CPAN::Uploader against a local
server standing in for PAUSE: it answered 200, 409 and 500 in turn, and the
step succeeded, succeeded with "already holds" and failed. The server saw the
user upper-cased and a password holding a blank unchanged. `perl Makefile.PL`
and `make dist` on CallBackery 0.62.2 produced `CallBackery-0.62.2.tar.gz`,
which the locate step moved into the artifact folder.

## Proof

Done with CallBackery 0.62.3 on 2026-12-06. Both callers used
`@feat/perl-mkpl-release`.

- Create release PR, run 47699358590: `ri-release-perl-mkpl-tarball` built
  `CallBackery-0.62.3.tar.gz` (141 entries; same file list as the hand-made
  0.62.2 apart from `CHANGES.md` and the META files) and attached it to the
  draft with `release-build.json`. Release pull request oetiker/callbackery#252.
- Publish, run 47707059403: `ri-publish-cpan` installed CPAN::Uploader,
  downloaded the draft asset and uploaded it. PAUSE answered
  `PAUSE add message sent ok [200]`, and
  `cpan.metacpan.org/authors/id/O/OE/OETIKER/CallBackery-0.62.3.tar.gz`
  served the file minutes later.

The 409 path (re-run after a successful upload) did not occur in the proof;
the tests and the local server run in the commit cover it.
