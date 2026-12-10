# Checkmk plugins: the upload to the Checkmk Exchange

Date: 2026-12-09
Status: built and proved on two plugins (2026-12-09); the README
adaptation and the login start page were added during the proof
Decision: D42 (a publish piece that uploads the MKP of a published release to
the Checkmk Exchange; changes nothing in the release flow of D28 and nothing in
an existing piece)

## Why

Fourteen `oposs/cmk-oposs_*` repositories build their MKP with
`ri-release-mkp` (D37) and attach it to the GitHub release. Most of them are
also on the Checkmk Exchange (exchange.checkmk.com), which is where Checkmk
users look for plugins. Each new version reaches the Exchange only when someone
uploads it by hand on `https://exchange.checkmk.com/packages/<slug>/versions/new`,
so the Exchange falls behind GitHub. `oposs-zpool-iostat` 0.4.1, for example,
went up by hand on 2026-12-08.

The owner ruled on 2026-12-09 that a release is to reach the Exchange with no
person involved, so the Exchange stays in step with GitHub at no extra effort.

## What the Exchange offers

From the public pages and their JavaScript, and from a browser session on the
owner's account on 2026-12-09
(`2026-12-09-checkmk-exchange-findings.md`, which holds the requests):

- No API for authors and no author token. The `api/` routes are
  `api/packages/all`, downloads, statistics and `api/admin/...` for staff.
- The frontend is Inertia over XHR. Every post sends `X-Requested-With`,
  `X-Inertia: true`, `X-Inertia-Version` (changes with each deploy of the
  site) and `X-XSRF-TOKEN` (the URL-decoded `XSRF-TOKEN` cookie). The server
  answers `302`; the GET that follows, with the same headers, returns the
  Inertia page as JSON, and `props.errors` is `{}` on success.
- `POST /login` cannot be scripted: its JSON body carries a Cloudflare
  Turnstile `token`, which the server checks before email and password.
- The `remember_web_<hash>` cookie, set by "Remember me", restores the login
  without the form and without Turnstile, for 400 days. The site then shows
  `/two-factor`, which posts `{"code"}` to `POST /two-factor/challenge`,
  also without Turnstile. A wrong code answers
  `errors.code: "Your code is invalid"`; a lost login shows `/login`.
- New version: `POST /packages/versions/new`, multipart, with
  `package_id`, `description=""`, `mkp` and `icon=""`. The version notes
  the Exchange shows are the `description` in the MKP's `info.json`.
- New package: `POST /packages/new` with `package_id=""`, `description`
  (Markdown, the package text), `mkp` and `icon` (an id from the picker,
  `11` is "Storage"). The name is the MKP's `title`, the website its
  `download_url`, the slug its `name` with `_` replaced by `-`.
- No duplicate guard: the same version posted twice gives two pending
  versions, and a version is taken while another awaits review. The owner's
  `GET /p/<slug>` (Inertia headers, logged in) lists `props.pack.versions.all`
  with `status` `0` (pending) or `1` (accepted); the anonymous page and
  `api/packages/all` show accepted versions only.
- `DELETE /version/destroy` with `{"id"}` removes a version.
- Checkmk staff accept or reject every new version and every new package.
- The terms of use (`/terms`) say nothing about automated access.

## Decision

D42: `ri-publish-checkmk-exchange` uploads the MKP of a published release to
the Checkmk Exchange: as a new version of its package, or as a new package
when the Exchange has none of that name yet. Owner's rulings of 2026-12-09:
the remember cookie as the login, with its upkeep, and packages created by
the piece.

**Placement.** The job runs after `finalize` (`needs: [publish, finalize]`),
so it uploads only a release that GitHub has published, and a failure on the
Exchange leaves the GitHub release published. `check` already accepts a job
that needs `finalize` (`test_a_job_after_finalize_is_not_reported`). The
owner chose this over the CPAN placement, where a failed upload keeps the
release a draft: the upload copies what a browser does, so a change to the
Exchange site can fail it on a day when the plugin is fine. A red job is the
signal; a re-run uploads after a fix.

**Interface.** Inputs `release_id` and `head` from `ri-publish-tag`, as
`ri-publish-cpan` takes them. The release is read from `$GITHUB_REPOSITORY`;
the piece checks nothing out of the caller, so it has no `repository` input.
The secrets, meant as organisation secrets shared by all `cmk-oposs_*`
repositories:

- `CHECKMK_EXCHANGE_REMEMBER`: the remember cookie as `<name>=<value>`,
  copied from a browser after a login with "Remember me".
- `CHECKMK_EXCHANGE_TOTP`: the base32 secret of the account's two-factor
  login.

The job fails and names each empty secret. Permission `contents: read`: the
release is published by the time the job runs.

**The steps.**

1. Fetch the release's tag and its one `*.mkp` through the API, by asset id;
   refuse none, more than one, and a name other than `<name>-<version>.mkp`
   with the tag's version, as `ri-publish-cpan` does for its tarball.
2. Log in: `GET /packages/new` with the remember cookie; on `/two-factor`, post a code
   computed from `CHECKMK_EXCHANGE_TOTP`. Landing on `/login` fails with
   "the remember cookie no longer logs in; log in on exchange.checkmk.com with
   Remember me and store the new cookie in CHECKMK_EXCHANGE_REMEMBER". The
   `X-Inertia-Version` is read from the first page, not hard-coded.
3. Find the package: `GET /p/<slug>` with the slug from the MKP name. The
   owner sees a package that awaits review too.
4. If `versions.all` holds `<version>` with any status, succeed with a
   notice ("already uploaded", or "awaiting review") and post nothing.
5. A package that exists: post the version with `package_id`, the MKP, and
   `description` and `icon` empty.
6. No package of that slug: post `POST /packages/new` with `package_id=""`,
   the MKP, `description` from the release commit's `README.md` and `icon`
   from the key `checkmk_exchange_icon` of `.github/repo-infra.json`.
   A README over 5000 characters is cut first (see New packages).
7. Non-empty `props.errors` fails and prints them; success writes a notice
   that the version or the package waits for review by Checkmk.

**Releases at the same time.** All repositories log in with one account and
one TOTP secret, and a "release all" runs many jobs in the same minute. A
refused code ("Your code is invalid") or a 429 makes the script wait for the
next 30-second window plus 0 to 3 random extra windows, so the jobs spread out
instead of meeting in the same window again. It tries up to 20 times and starts
no try later than 11 minutes after the first, within the job's 15 minutes. Any
other error on the two-factor page ends the job with the site's text. Its
message says which of the answers it saw (designer's ruling after the final
review; a reused code and throttling were not observed, to avoid locking the
shared account).

**Dead cookie.** The login starts on `/packages/new`, a page that needs the
login: a live cookie leads from it to `/two-factor`, a dead one to `/login`,
and `/login` fails with the message of step 2, followed by "(the Exchange
answered GET with its login page)". The script also requires `auth.user` on
the page where the login ends. The first design started on the public home
page `/`, which answers a live cookie and a dead one alike, with no user until
the two-factor login is done; the first proof run failed there (see Proof).

**New packages.** The Exchange takes the package name from the MKP's `title`
and the website from its `download_url`; the upload adds the text and the
icon. The text is `README.md` at the release commit, read through the API,
as it stands (designer's call: the README already describes the plugin, and
the Exchange renders Markdown). The Exchange takes at most 5000 characters
("The description field must not be greater than 5000 characters.", seen in
the proof); 6 of the 16 oposs plugin READMEs are longer. A longer README is cut
before the last heading (outside code blocks) that leaves room for a closing
line "The full README is on [GitHub](<server>/<repository>#readme)." (owner's
ruling 2026-12-09; the link text is short so that the line costs little of the
limit). Before the cut, the README is put into the Markdown the
Exchange takes (its editor's `markdown-config` allows no images, no raw HTML
and links with http, https, mailto or tel only; the second bgp_mon upload was
refused with "The description field contains Markdown that is not allowed."):
an image becomes a link to it, a linked badge its link, a relative link points
at the release commit's blob (also in a reference definition), a link with a
scheme the Exchange refuses becomes its text, an autolink becomes a link, an
angle-bracket link target loses its brackets, and an HTML comment is removed;
fenced code (closed only by a fence of its own kind, as CommonMark has it) and
code spans keep their Markdown (owner's ruling 2026-12-09). A tag, in prose and
in code alike, has its angle brackets made guillemets (`<version>` becomes
`‹version›`): the first upload of cmk-oposs_cisco_temperature 0.5.2 was refused
with "The description field must not contain HTML markup." for `<version>` in
a code block, so a backslash escape or an entity (shown as itself in code) does
not do. The rewrite is one pass per line, so no rule
rewrites what another wrote. Indented code blocks are not recognised and get
the same rewrite (review of the proof fixes, accepted as rare). The notice counts
each change. A README whose first heading already comes too late fails and
says so. The notice names the cut length. The icon is `checkmk_exchange_icon` in
`.github/repo-infra.json`, the icon's label as the picker on
`/packages/new` shows it, for example `"Storage"`. The site builds the list
into its JavaScript (`icons-*.js`, ids 1 to 25, findings section 9), not into
the page data, so the script carries the same table and maps the label to the
id; a renumbering on the site changes that table only, not the repositories. A new package without the key, or with a label
the picker does not offer, fails and lists the labels. `check` learns the key,
and `references/conventions.md` describes it. The package text is set once:
the piece does not update it on later releases (`PUT /package/update` exists
for that, and can follow if wanted).

**Choose it when.** The repository is a Checkmk plugin released with
`ri-release-mkp`. Since the piece creates missing packages, every plugin gets
it, and `apply` adds the job with `ri-release-mkp`.

**Language.** One Python script, standard library only (`urllib`,
`http.cookiejar`, `hmac` for the TOTP of RFC 6238), shipped in the piece and
run with `python3 -I`. Nothing third-party is installed in a job that holds
the secrets, and no secret reaches a command line or the log.

**Upkeep.** The remember cookie lasts 400 days from the login that set it.
Laravel replaces the account's remember token on logout, so a "Log out" on
the account, by anyone, probably ends it (untested). The owner renews the
cookie in either case. Checkmk is asked for an author token or a Turnstile
exemption; the piece switches to it if one comes.

## Approaches

- **A publish piece in repo-infra (chosen).** One place to maintain, used
  through the release flow the plugins already have. The login script is ours
  and breaks when Checkmk changes the site.
- A separate GitHub Action, `oposs/checkmk-exchange-upload`, used by the
  piece. Other Checkmk authors could use it, at the cost of one more repository
  to release.
- Asking Checkmk for an author API token. Robust, but slow and uncertain; it can
  still be asked for, and the piece would then switch to it.

## Rejected

- Blocking `finalize` on the upload. See Placement.
- An input naming the Exchange slug. The slug follows from the MKP name.
- The first upload by hand. The owner ruled that the piece creates the
  package.
- The icon as a numeric id. A label reads in the config and survives a
  renumbering on the site.
- Email and password as secrets. `POST /login` needs a Turnstile token.
- A dedicated account without two-factor login. Packages belong to the owner
  account, and the remember cookie still needs no password.
- `oathtool` or `pyotp` for the code. Twenty lines of standard library
  replace a package installed into a job that holds the secret.

## Tests

`tests/test_publish_checkmk_exchange.py`: interface, permission, call snippet
and placement after `finalize`; the fetch step against `gh` fixtures (one
MKP, none, two, another version); the script against a local server that
stands in for the Exchange: the login by remember cookie with and without
the challenge, a cookie that lands on `/login`, a wrong code and a 429 with
their retries, the Inertia and XSRF headers, the package lookup (found,
missing, version already pending, version already accepted), the multipart
form for a version and for a new package (README text, icon label mapped,
missing key, unknown label), `props.errors` on the answer; `check` with the
new key; the TOTP
against the test vectors of RFC 6238; no secret in the arguments or the output.

## Proof

Two runs, both with the caller at `@<branch>`: a new version of
`oposs-zpool-iostat`, and a first release of a plugin not yet on the Exchange
(one of `cmk-oposs_bgp_mon`, `_huawei_ups`, `_next_ups`, ...), which creates
its package.

The proof records each run, the Exchange's answer and the package page once
Checkmk accepted the upload.

Recorded 2026-12-09. The releases `cmk-oposs_zpool_iostat` v0.5.0 (release
id 475893386, commit 1202ebc) and `cmk-oposs_bgp_mon` v1.4.0 (release id
475893557, commit 2671357) went out through the normal flow, the caller at
`@feat/checkmk-exchange`. A re-run of a release run reuses the repo-infra
commit of its first attempt (`job.workflow_sha`), so each fix was proved
with a temporary branch `proof/checkmk-exchange` in the plugin repository,
whose workflow calls the piece on push for the existing release.

| Run | Repository | repo-infra | Answer |
|---|---|---|---|
| 48418173638 | zpool_iostat, release run | c66b186 | "the remember cookie ... no longer logs in": login started on the public `/` |
| 48418195931 | bgp_mon, release run | c66b186 | the same |
| 48419107092 | zpool_iostat, proof branch | cbc666b | the same, login now on `/packages/new` |
| 48419387475 | zpool_iostat, proof branch | 523248b | "... (the Exchange answered GET with its login page)": the stored cookie was dead; the owner stored a new one at 22:30:56Z |
| 48421101013 | zpool_iostat, proof branch | 523248b | "uploaded ... as a new version of oposs-zpool-iostat; it waits for review by Checkmk." |
| 48421101013, attempt 2 | zpool_iostat, proof branch | 523248b | "not uploaded again: version 0.5.0 of oposs-zpool-iostat is on the Checkmk Exchange, awaiting review." |
| 48421293188 | bgp_mon, proof branch | 523248b | "The description field must not be greater than 5000 characters." (README 5294) |
| 48422203143 | bgp_mon, proof branch | dae0f9d | "The description field contains Markdown that is not allowed." |
| 48423262215 | bgp_mon, proof branch | 22afb56 | "uploaded ... as a new package oposs-bgp-mon, README.md adapted for the Exchange (2 images made links, 3 relative links made absolute, 1 autolinks made links), README.md cut at a heading to 4892 of 5583 characters" |
| 48423262215, attempt 2 | bgp_mon, proof branch | 22afb56 | "not uploaded again: version 1.4.0 of oposs-bgp-mon is on the Checkmk Exchange, awaiting review." |

Not yet seen: the package pages after Checkmk's review, and the rendering
of the adapted text on the Exchange.

## Left to the builder

- How the script follows the 302 answers (its own redirect handler that keeps
  the Inertia headers, or no automatic redirects).
- Whether `/two-factor` is asked again within one run; the script answers it
  wherever it appears.
