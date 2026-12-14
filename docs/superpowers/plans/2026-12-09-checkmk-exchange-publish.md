# Checkmk Exchange publish piece Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `ri-publish-checkmk-exchange` uploads the MKP of each published release to exchange.checkmk.com, as a new version or as a new package, with no person involved (D42).

**Architecture:** A reusable workflow piece runs after `finalize`. A bash step fetches the release's MKP, `README.md` and `.github/repo-infra.json` through `gh`; a standard-library Python script in `.github/workflows/lib/` logs in with the remember cookie and a TOTP code, reads the package page as the owner, and posts the Inertia forms. Tests run the script against a local fake of the Exchange.

**Tech Stack:** GitHub Actions reusable workflow, bash, `gh`, Python 3.12 standard library (`urllib.request`, `http.cookiejar`, `hmac`, `email`-free multipart), pytest.

**Spec:** `docs/superpowers/specs/2026-12-09-checkmk-exchange-publish-design.md`; requests and answers in `docs/superpowers/specs/2026-12-09-checkmk-exchange-findings.md`.

## Global Constraints

- Piece name `ri-publish-checkmk-exchange`, marker `# repo-infra: ri-publish-checkmk-exchange v2`, manifest group `publish`, kind `remote`.
- Inputs `release_id`, `head` (string, required). No `repository` input.
- Secrets `CHECKMK_EXCHANGE_REMEMBER` (`<cookie name>=<value>`) and `CHECKMK_EXCHANGE_TOTP` (base32), both required.
- Workflow and job permission `contents: read`. Call snippet: `needs: [publish, finalize]`, `if: needs.publish.outputs.release_id != ''`.
- Base URL `https://exchange.checkmk.com`; the script reads `CHECKMK_EXCHANGE_URL` only so tests can point it at the fake.
- Python standard library only, run as `python3 -I`. No secret on a command line, in an argument list, or in any output.
- Every post sends `X-Requested-With: XMLHttpRequest`, `X-Inertia: true`, `X-Inertia-Version: <from the first page>`, `X-XSRF-TOKEN: <URL-decoded XSRF-TOKEN cookie>`, `Accept: text/html, application/xhtml+xml`.
- The script follows redirects itself (no automatic redirects): after a 302 it GETs `Location` with the same Inertia headers.
- Slug = MKP name with `_` replaced by `-`. Version status `0` = pending, `1` = accepted.
- TOTP: RFC 6238, SHA-1, 30 s, 6 digits. Retry on "Your code is invalid" or HTTP 429: wait for the next window, at most 5 attempts.
- Config key `checkmk_exchange_icon`: the icon label as the picker shows it, for example `"Storage"`.
- Prose follows the `repo-infra:writing-style` skill: no em dashes, no "e.g.". Changelog entry as a fragment in `CHANGES.d/new/`.
- Tests and lint: `make check` (`ruff`, `pytest -m "not container"`, `node --test`). At most 4 cores.

## Review Focus

1. A remember cookie value holding `%3D` or other escapes: sent byte for byte as stored, never re-encoded (test in Task 2).
2. An MKP name with digits and several underscores (`oposs_eltek_sp2-1.0.0.mkp`): name and version split at the last `-`, slug `oposs-eltek-sp2` (test in Task 3).
3. The Exchange answering HTML, a 5xx or a Cloudflare page where JSON is expected: one `::error::` line naming the URL and status, no traceback, no cookie in the text (test in Task 2).
4. A `README.md` with non-ASCII text (umlauts, emoji): posted as UTF-8 in the multipart body, unchanged (test in Task 2).
5. A deploy of the site between the first page and a post: Inertia answers 409 with `X-Inertia-Location`; the script re-reads the version from that page and repeats the post once (test in Task 2).

---

Work on a branch `feat/checkmk-exchange` in a worktree under `/scratch/oetiker/claude-worktrees/repo-infra-checkmk-exchange`. The design, the findings, the brief and this plan are not committed yet; Task 1's commit takes them along.

### Task 1: TOTP and the script's frame

**Files:**
- Create: `.github/workflows/lib/checkmk_exchange.py`
- Create: `tests/test_checkmk_exchange_totp.py`

**Interfaces:**
- Produces: `ICONS: dict[str, int]`, the 25 labels and ids of findings section 9 (`"Servers": 1` ... `"Power": 25`); `totp(secret: str, at: float) -> str`; `class ExchangeError(Exception)` (message is what the job prints after `::error::`); `load(path) -> module` helper in tests via `importlib.util.spec_from_file_location` (the file is not a package).

- [ ] **Step 1: Write the failing tests**

```python
SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # base32 of "12345678901234567890", RFC 6238 SHA-1 seed

@pytest.mark.parametrize("at,code", [(59, "287082"), (1111111109, "081804"),
                                     (1111111111, "050471"), (1234567890, "005924"),
                                     (2000000000, "279037"), (20000000000, "353130")])
def test_totp_matches_rfc_6238(at, code):
    assert exchange.totp(SECRET, at) == code

def test_totp_accepts_lower_case_spaces_and_missing_padding():
    assert exchange.totp("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", 59) == "287082"

def test_the_icon_table_is_the_one_of_the_site():
    assert len(exchange.ICONS) == 25 and exchange.ICONS["Storage"] == 11 and exchange.ICONS["Power"] == 25

def test_a_secret_that_is_not_base32_is_an_exchange_error_without_the_secret():
    with pytest.raises(exchange.ExchangeError) as e:
        exchange.totp("not!base32", 59)
    assert "CHECKMK_EXCHANGE_TOTP" in str(e.value) and "not!base32" not in str(e.value)
```

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_totp.py`
Expected: FAIL, the file does not exist.

- [ ] **Step 3: Implement `ICONS`, `totp` and `ExchangeError`**

Strip blanks, upper-case, pad to a multiple of 8, `base64.b32decode`; HOTP with `hmac.new(key, counter.to_bytes(8, "big"), "sha1")`, dynamic truncation, `% 10**6`, zero-padded. Top-of-file comment: what the script is for and that it is loaded from `job.workflow_sha` (D33).

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_totp.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/lib/checkmk_exchange.py tests/test_checkmk_exchange_totp.py \
  docs/superpowers/specs/2026-12-09-checkmk-exchange-*.md docs/superpowers/plans/2026-12-09-checkmk-exchange-publish.md
git commit -m "checkmk_exchange.py: TOTP of RFC 6238 and the icon table of the Exchange (D42)"
```

### Task 2: The Exchange client and its fake

**Files:**
- Create: `tests/fakeexchange.py` (an `http.server.ThreadingHTTPServer` on 127.0.0.1, port 0, in a thread; a pytest fixture `fake` in the test file starts and stops it)
- Modify: `.github/workflows/lib/checkmk_exchange.py`
- Create: `tests/test_checkmk_exchange_client.py`

**Interfaces:**
- Consumes: `totp`, `ExchangeError` (Task 1).
- Produces:
  - `class Exchange(base: str, remember: str, *, clock=time.time, sleep=time.sleep)`
  - `Exchange.login(totp_secret: str) -> None`
  - `Exchange.package(slug: str) -> dict | None`: `props.pack` of `GET /p/<slug>`, `None` when the package does not exist.
  - `Exchange.add_version(package_id: int, mkp: pathlib.Path) -> dict`: `props.pack` of the answer.
  - `Exchange.create_package(mkp: pathlib.Path, description: str, icon: int) -> dict`: `props.pack` of the answer.
  - The fake: `FakeExchange` with attributes the tests set (`packages: dict[slug, pack]`, `remember_valid`, `codes_refused: int`, `throttle: int`, `inertia_version`, `deploy_once: bool`, `broken: int | None`) and `requests: list` recording method, path, headers and parsed body of each request.

The fake behaves as the findings record: `GET /` with a valid remember cookie and no session gives 302 to `/two-factor`; without one, 302 to `/login`. Each answer sets `XSRF-TOKEN` (URL-encoded, with a `%3D`) and a session cookie. A post without the matching `X-XSRF-TOKEN` gets 419. A non-Inertia GET returns HTML with `<div id="app" data-page="<escaped JSON>">`; an Inertia GET returns the JSON page. `/p/<unknown>` answers 404 with the Inertia page `component: "error"`, `props.status: 404` (findings section 9).

- [ ] **Step 1: Write the failing tests**

```python
def test_login_sends_the_remember_cookie_unchanged_and_answers_the_challenge(fake): ...
    # fake.remember = "remember_web_abc=eyJ%3D%3D"; after login, the GET / carried
    # Cookie "remember_web_abc=eyJ%3D%3D", and POST /two-factor/challenge carried
    # {"code": totp(SECRET, now)} with all five Inertia headers.
def test_a_dead_remember_cookie_names_the_secret_and_the_fix(fake): ...
    # remember_valid = False -> ExchangeError containing "CHECKMK_EXCHANGE_REMEMBER"
    # and "Remember me"; the message holds no cookie value.
def test_a_refused_code_waits_for_the_next_window_and_tries_again(fake): ...
    # codes_refused = 2 -> 3 challenge posts, sleep called twice with the seconds
    # to the next 30 s boundary, success.
def test_a_throttled_login_tries_again_and_gives_up_after_five(fake): ...
    # throttle = 99 -> 5 attempts, ExchangeError mentioning "429".
def test_five_refused_codes_say_the_secret_may_be_wrong(fake): ...
def test_package_returns_the_owner_view_with_pending_versions(fake): ...
def test_package_of_an_unknown_slug_is_none(fake): ...
def test_add_version_posts_the_multipart_form_of_the_findings(fake): ...
    # fields exactly package_id="957", description="", icon="", mkp=<bytes, filename>
def test_create_package_posts_utf8_markdown_and_the_icon_id(fake): ...
    # description "Überwachung ✓" arrives unchanged, package_id="", icon="11"
def test_errors_in_the_answer_become_an_exchange_error(fake): ...
    # props.errors {"mkp": "structure invalid"} -> ExchangeError "mkp: structure invalid"
def test_a_deploy_between_page_and_post_repeats_the_post_once(fake): ...
    # deploy_once -> 409 + X-Inertia-Location; second post with the new version succeeds
@pytest.mark.parametrize("broken", [500, 502, "html"])
def test_a_broken_answer_is_one_error_line_without_secrets(fake, broken): ...
```

Every test passes `clock` and `sleep` stand-ins; none sleeps for real.

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_client.py`
Expected: FAIL, `Exchange` is not defined.

- [ ] **Step 3: Implement `Exchange` and `FakeExchange`**

`urllib.request.build_opener` with `HTTPCookieProcessor(CookieJar)` and a redirect handler that returns `None` (no automatic redirects). The remember cookie goes into the jar as a `http.cookiejar.Cookie` for the base URL's host, value as given. Multipart body written by hand with a random boundary, text fields encoded UTF-8, the file as `application/octet-stream`. A JSON parse failure or a status other than 200/302/409/429 raises `ExchangeError("<method> <path> answered <status>")`.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_client.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/lib/checkmk_exchange.py tests/fakeexchange.py tests/test_checkmk_exchange_client.py
git commit -m "checkmk_exchange.py: log in by remember cookie and post the Exchange forms (D42)"
```

### Task 3: What to upload: `main`

**Files:**
- Modify: `.github/workflows/lib/checkmk_exchange.py`
- Create: `tests/test_checkmk_exchange_main.py`

**Interfaces:**
- Consumes: `Exchange`, `ExchangeError` (Task 2), `FakeExchange`.
- Produces: `main(argv: list[str], env: Mapping[str, str]) -> int`, called as
  `python3 -I checkmk_exchange.py --mkp <file> --version <v> --head <sha> --readme <file> --config <file>`
  with `CHECKMK_EXCHANGE_REMEMBER`, `CHECKMK_EXCHANGE_TOTP` and optional `CHECKMK_EXCHANGE_URL` in the environment. `--readme` and `--config` name files that may be absent. Returns 0 or 1; prints `::notice::`/`::error::` lines.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_new_version_of_an_existing_package_is_posted(fake, tmp_path): ...
    # oposs_zpool_iostat-0.4.2.mkp, pack 919 with 0.4.1 accepted -> one add_version,
    # "::notice::oposs_zpool_iostat-0.4.2.mkp (built from abc123) uploaded to the Checkmk Exchange as a new version of oposs-zpool-iostat; it waits for review by Checkmk."
@pytest.mark.parametrize("status,word", [(0, "awaiting review"), (1, "already uploaded")])
def test_a_version_the_exchange_holds_is_not_posted_again(fake, tmp_path, status, word): ...
def test_a_missing_package_is_created_with_readme_and_icon(fake, tmp_path): ...
    # config {"checkmk_exchange_icon": "Storage"}, README "# Ceph\n..." -> create_package
    # with that text and icon 11; notice says "as a new package oposs-ceph"
def test_a_new_package_without_the_icon_key_lists_the_labels(fake, tmp_path): ...
    # "::error::... set \"checkmk_exchange_icon\" in .github/repo-infra.json to one of: Servers, Notifications, Networking, ..." (the order of ICONS)
def test_an_unknown_icon_label_lists_the_labels(fake, tmp_path): ...
def test_a_new_package_without_a_readme_is_refused(fake, tmp_path): ...
def test_the_name_splits_at_the_last_dash(fake, tmp_path): ...
    # oposs_eltek_sp2-1.0.0.mkp -> GET /p/oposs-eltek-sp2
def test_an_mkp_of_another_version_is_refused_before_login(fake, tmp_path): ...
def test_no_secret_appears_in_any_output(fake, tmp_path, capsys): ...
    # run every scenario above; neither the cookie value nor the TOTP secret nor a code is printed
```

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_main.py`
Expected: FAIL, `main` is not defined.

- [ ] **Step 3: Implement `main` and the `if __name__ == "__main__"` call**

`argparse` for the paths; `ExchangeError` becomes one `::error::` line and exit 1. Order: check the file name against `--version`, log in, `package(slug)`, then version present / add_version / create_package. The icon key is read only for a new package.

- [ ] **Step 4: Run the tests and lint**

Run: `python3 -m pytest -q tests/test_checkmk_exchange_*.py && uvx ruff@0.17.4 check .`
Expected: PASS, no lint findings.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/lib/checkmk_exchange.py tests/test_checkmk_exchange_main.py
git commit -m "checkmk_exchange.py: upload a version, skip one the Exchange holds, create a missing package (D42)"
```

### Task 4: The piece

**Files:**
- Create: `.github/workflows/ri-publish-checkmk-exchange.yml`
- Modify: `skills/repo-infra/assets/manifest.json` (entry after `ri-publish-cpan`)
- Create: `tests/test_publish_checkmk_exchange.py`

**Interfaces:**
- Consumes: the script's command line (Task 3).
- Produces: job `publish-checkmk-exchange` with steps named `Check the Exchange credentials`, `Fetch the MKP, README and config of the release` (outputs `mkp`, `version`, `readme`, `config`), a sparse checkout of `.github/workflows/lib` from `job.workflow_repository` at `job.workflow_sha` into `.repo-infra` (as `ri-publish-gitea`), and `Upload to the Checkmk Exchange`.

Header comment in the form of `ri-publish-cpan.yml`: Purpose, Choose ("The repository is a Checkmk plugin released with ri-release-mkp."), Supplies (the two secrets; `checkmk_exchange_icon` for a plugin not yet on the Exchange), Call, then why the job runs after `finalize` and how a re-run behaves. The fetch step takes the one `*.mkp` named `<name>-<version>.mkp` as `ri-publish-cpan` takes its tarball, and reads `README.md` and `.github/repo-infra.json` at `head` with `gh api -H 'Accept: application/vnd.github.raw' repos/$GITHUB_REPOSITORY/contents/<path>?ref=$HEAD`; a 404 leaves the file absent. Timeout 15 minutes.

- [ ] **Step 1: Write the failing tests**, modelled on `tests/test_publish_cpan.py`:

```python
def test_the_piece_declares_its_one_job(): ...
def test_the_interface_is_release_id_head_and_two_required_secrets(): ...
def test_it_reads_only(): ...            # workflow and job permissions == {"contents": "read"}
def test_the_call_snippet_runs_after_finalize(): ...
    # "#     needs: [publish, finalize]\n" and the release_id guard in the header
def test_a_caller_with_the_job_after_finalize_has_no_closing_problem(): ...
    # callers.closing_problems on publish + finalize + exchange(needs [publish, finalize]) == []
def test_the_secrets_reach_only_the_check_and_the_upload(): ...
def test_the_script_is_run_isolated_from_the_pinned_library(): ...
    # "python3 -I .repo-infra/.github/workflows/lib/checkmk_exchange.py" in the upload step
@pytest.mark.parametrize(...)  # empty secret names it, as for PAUSE
def test_an_empty_secret_fails_the_job_and_is_named(...): ...
def test_the_one_mkp_readme_and_config_are_fetched(tmp_path): ...       # gh stub as in test_publish_cpan
@pytest.mark.parametrize(...)  # none, two, other version, blank in name
def test_a_release_without_exactly_one_mkp_of_its_version_uploads_nothing(...): ...
def test_a_repository_without_readme_or_config_still_fetches_the_mkp(tmp_path): ...
```

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m pytest -q tests/test_publish_checkmk_exchange.py`
Expected: FAIL, the piece does not exist.

- [ ] **Step 3: Write the piece and the manifest entry**

- [ ] **Step 4: Run the whole gate**

Run: `make catalogue && make check`
Expected: PASS; `git diff --stat` shows `catalogue.md` gained the `ri-publish-checkmk-exchange` entry.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/ri-publish-checkmk-exchange.yml skills/repo-infra/assets/manifest.json skills/repo-infra/references/catalogue.md tests/test_publish_checkmk_exchange.py
git commit -m "ri-publish-checkmk-exchange: the release MKP to the Checkmk Exchange (D42)"
```

### Task 5: Config key, references and changelog

**Files:**
- Modify: `skills/repo-infra/scripts/repo_infra/check.py:38` (`KEYS`) and its config checks
- Modify: `tests/test_check.py`
- Modify: `skills/repo-infra/references/conventions.md` (after the `ri-publish-cpan` paragraph)
- Modify: `skills/repo-infra/references/onboarding.md` (publish pieces list near line 199; channels list near line 54; the `.mkp-builder.ini` candidate near line 480)
- Modify: `skills/repo-infra/references/release-flow.md` (re-run paragraph near line 197)
- Create: `CHANGES.d/new/<UTC yyyymmdd-hhmm>-<4 hex>-checkmk-exchange.md`

**Interfaces:**
- Consumes: the piece name (Task 4).

- [ ] **Step 1: Write the failing tests**

```python
def test_checkmk_exchange_icon_is_a_known_key(tmp_path): ...
    # config with "checkmk_exchange_icon": "Storage" -> no "no longer read"/unknown-key problem
@pytest.mark.parametrize("value", ["", 11, None, ["Storage"]])
def test_checkmk_exchange_icon_must_be_a_label(tmp_path, value): ...
    # Item("config", "checkmk_exchange_icon", "problem", ... "the icon's label as the picker on exchange.checkmk.com/packages/new shows it, for example \"Storage\"")
```

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m pytest -q tests/test_check.py -k checkmk_exchange`
Expected: FAIL.

- [ ] **Step 3: Add the key and the check; write the references**

conventions.md: the secrets (organisation secrets for all `cmk-oposs_*`), how to copy the remember cookie (DevTools, Application, Cookies, `<name>=<value>`), that it lasts 400 days and ends on a logout of the account, the icon key, that versions and new packages wait for Checkmk review, and that a re-run posts nothing the Exchange holds. onboarding.md: `.mkp-builder.ini` suggests `ri-publish-checkmk-exchange` too. release-flow.md: the piece runs after `finalize` and a failure leaves the release published. Changelog fragment, at most three sentences, user-facing: what a plugin release now does on the Exchange and the two secrets.

- [ ] **Step 4: Run the whole gate**

Run: `make check`
Expected: PASS (`test_no_em_dash` and `test_prose_skills` included).

- [ ] **Step 5: Commit**

```bash
git add -A skills/repo-infra tests/test_check.py CHANGES.d
git commit -m "checkmk_exchange_icon in repo-infra.json; references for the Exchange upload (D42)"
```

### Task 6: Proof on two plugins

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-checkmk-exchange-publish-design.md` (Status, Proof)

Needs the owner: the organisation secrets `CHECKMK_EXCHANGE_REMEMBER` and `CHECKMK_EXCHANGE_TOTP` on `oposs`, and consent for each release.

- [ ] **Step 1: Push the branch; open the pull request.**
- [ ] **Step 2: In `oposs/cmk-oposs_zpool_iostat`, add the job to `release-publish.yml` at `@<branch>`, release the next version.** Expected: the job's notice "uploaded ... as a new version of oposs-zpool-iostat", and the owner's `/p/oposs-zpool-iostat` lists it with status 0. Re-run the job: notice "awaiting review", no second version.
- [ ] **Step 3: The same in one plugin not on the Exchange (owner picks, for example `cmk-oposs_bgp_mon`), with `checkmk_exchange_icon` set.** Expected: notice "as a new package", a new package page.
- [ ] **Step 4: Record run ids, notices and package ids under Proof; set Status; commit.**

```bash
git add docs/superpowers/specs/2026-12-09-checkmk-exchange-publish-design.md
git commit -m "Record the proof of ri-publish-checkmk-exchange (D42)"
```
