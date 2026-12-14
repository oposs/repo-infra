# Checkmk Exchange upload: findings from the browser

Date: 2026-12-09
Brief: `2026-12-09-checkmk-exchange-exploration-brief.md`
Design checked: `2026-12-09-checkmk-exchange-publish-design.md`

Method: Claude in Chrome on the owner's logged-in session (account
"OETIKER+PARTNER AG"). An XHR hook in the page recorded method, URL, the
request headers named in the brief, form field names (values only for short
non-secret fields), status, response header names and the Inertia props
`errors`, `flash` and `pack`. Password, TOTP code and cookie values were not
recorded. Some probes ran with `curl` from the workstation, without an account
(a made-up email address).

Uploads made with the owner's consent:

- `oposs_vertiv_ups-2.0.0.mkp` as a new version of package 957, twice
  (versions 3110 and 3111, both pending; 3111 deleted afterwards, see item 5).
- `oposs_ceph-0.2.1.mkp` as a new package (package 1321, version 3112,
  pending).

Not done, by the owner's choice: a file that is not an MKP, an MKP whose name
does not match the package.

## Summary

The login form cannot be used by a script. `POST /login` carries a Cloudflare
Turnstile token, and the server checks it before it checks the password. The
`remember_web_*` cookie (400 days) restores the login without the form and
leads to the two-factor prompt, which has no Turnstile; a script can log in
with that cookie and the TOTP secret. The
upload itself needs no Turnstile, takes no Inertia-specific answer handling
beyond reading JSON, and has no duplicate guard: the same version uploaded
twice gives two pending versions. A logged-in owner sees pending versions on
`/p/<slug>` with `status: 0`.

## Common to all requests

- The frontend is Inertia over XHR. Every post sends
  `X-Requested-With: XMLHttpRequest`, `X-Inertia: true`,
  `X-Inertia-Version: 2ae81d14e5102d1a77345865f7daed2b` (the asset version on
  2026-12-09; it changes with each deploy of the site) and `X-XSRF-TOKEN`
  (URL-decoded `XSRF-TOKEN` cookie).
- Laravel answers a post with `302` to the next page; the browser follows it
  transparently, so the recorded status is the `200` of the target with
  `Content-Type: application/json` and `X-Inertia: true`. The JSON is the
  Inertia page object: `component`, `url`, `props`. A script must follow the
  302 as a GET with the same Inertia headers and read `props.errors`.
- `flash` was `null` in every answer. The success texts ("Version added
  successfully!", "Package uploaded successfully!") are toasts written by the
  frontend, not sent by the server. Success shows as `errors: {}` and a
  `component`/`url` of the package page.
- Cookies after `GET /login`: `checkmk_exchange_session`, `XSRF-TOKEN`.
  Cloudflare does not challenge plain `curl` on GET (status 200 for `/login`
  and `/api/packages/all`).

## 1. Login and two-factor login

`GET /login` gives component `auth/login` with props `errors`, `auth`,
`ziggy`, `flash`, `canResetPassword`, `status`, `cfSiteKey`
(`0x4AAAAAAAaz-JIzRpQ5zzRm`). The page loads
`challenges.cloudflare.com/turnstile/v0` and shows "Checking you're not a
robot..." under the password field.

```
POST /login
Content-Type: application/json
Accept: text/html, application/xhtml+xml
X-Requested-With: XMLHttpRequest
X-Inertia: true
X-Inertia-Version: 2ae81d14e5102d1a77345865f7daed2b
X-XSRF-TOKEN: <present>
body: {"email", "password", "remember", "token"}   (token = Turnstile answer)

-> 200 (after redirect)  url /two-factor  component auth/verify-2fa-code
   errors {}  flash null
```

The body is JSON, not a form. The field `token` carries the Turnstile answer.

Probe with `curl`, made-up email, wrong password, same headers; the answer is
`302 Location: /login`, then `GET /login` shows the errors:

- No `token`: `errors.token` = "Please complete the CAPTCHA. If you can't see
  it, reload the page."
- `token: "bogus"`: `errors.token` = "Something went wrong. Try refreshing page
  or try again later."
- Empty email and password with `token: "bogus"`: only the same `token` error.
  The Turnstile check runs before any other validation.

Two-factor login. The page is `/two-factor` (component
`auth/verify-2fa-code`, text "Enter your TOTP or recovery code to log in.").
Its form posts one field:

```
POST /two-factor/challenge
Content-Type: application/json   (same Inertia headers)
body: {"code"}

wrong code (000000):
-> 200  url /two-factor  component auth/verify-2fa-code
   errors {"code": "Your code is invalid"}  flash null

correct code:
-> 200  url /  component home  errors {}  flash null
```

Not tested: a reused code and too many attempts (no way to see them without
risking a lockout of the shared account). The user object in `auth.user`
carries `two_fa: {set: true, requested: false, available: true,
confirm_seconds: <number>}`.

"Remember me" sets the cookie
`remember_web_59ba36addc2b2f9401580f014c7f58ea4e30989d` (`HttpOnly`, seen by
the owner in the DevTools cookie panel). It was set at the login of
2026-12-09T10:15:46Z and expires 2028-01-13T10:15:46Z: 400 days, which is both
Laravel's default remember lifetime and Chrome's cap on cookie lifetime.

With `checkmk_exchange_session` deleted and the remember cookie kept, a reload
went straight to the `/two-factor` prompt: the cookie restores the login
without password and without Turnstile, and the site still asks for the TOTP
code. A script holding the remember cookie and the TOTP secret can therefore
log in: `GET` a page with the cookie, then `POST /two-factor/challenge` with
`code`, which carries no Turnstile.

Not yet tested:

- Whether a logout anywhere ends it. Laravel's default logout replaces the
  user's `remember_token`, which makes every remember cookie of the account
  invalid.

## 2. New package

The page `/packages/new` (component `packages/upload`) has three inputs:
Description (a Markdown editor with preview), MKP (file, HTML `required`) and
an icon picker (a list of categories such as Servers, Networking, Storage).
There is no field for name, title or website.

```
POST /packages/new
multipart/form-data (same Inertia headers)
package_id=""                       (sent empty, not left out)
description="Monitors Ceph cluster health, ..."   (Markdown)
mkp=<file oposs_ceph-0.2.1.mkp 8353 B application/octet-stream>
icon="11"                           (id of the icon "Storage")

-> 200  url /p/oposs-ceph  component packages/view  errors {}  flash null
   pack.id 1321, url_slug oposs-ceph, enabled false,
   versions.all [[3112, "0.2.1", status 0]]
```

What the Exchange takes from the MKP's `info.json`:

- `title` ("OPOSS Ceph Cluster Monitoring") becomes the package name.
- `download_url` (`https://github.com/oposs/cmk-oposs_ceph`) becomes the
  package website.
- The slug is `name` with `_` replaced by `-`: `oposs_ceph` gives
  `oposs-ceph`. The six existing packages follow the same rule.

The new package's id and slug are in the answer's `props.pack` and in its
`url`. The package page says: "Package is under review. Further information
will be shown here after it gets accepted." The new package is `enabled:
false` until accepted.

Not measured: which fields the server requires. The empty-form probe was not
run, because it was part of the batch that also held the non-MKP test.

## 3. New version

The page `/packages/<slug>/versions/new` (component `packages/upload`, prop
`pack: {id, name}`) shows only the package name (read-only) and the MKP file
input. No Turnstile.

```
POST /packages/versions/new
multipart/form-data (same Inertia headers)
package_id="957"
description=""                      (always empty: the page has no field for it)
mkp=<file oposs_vertiv_ups-2.0.0.mkp 11530 B application/octet-stream>
icon=""

-> 200  url /p/oposs-vertiv-ups  component packages/view  errors {}  flash null
   pack.versions.all [[3110, "2.0.0", 0], [2080, "1.0.1", 1]]
```

The frontend (`upload-*.js`) builds the same form object
`{package_id, description, mkp, icon}` for both routes and shows the
description and icon fields only for a new package.

Version notes: each version's `description` is the `description` of the MKP's
`info.json`. Checked on `oposs-zpool-iostat`: all five versions carry "This
check monitors ZFS storage pool I/O ...", which is the text in
`oposs_zpool_iostat-0.4.1.mkp`. The package text (Markdown) is a separate
field of the package, set on creation and changed through
`PUT /package/update` (`id`, `name`, `website`, `description`, `icon`).
Not tested: whether the server would use a non-empty `description` posted with
a version.

## 4. A version while an earlier one awaits review

Accepted without a message. Version 3111 was taken while 3110 was pending;
same answer as in item 3.

## 5. The same version twice

Accepted without a message. The second upload of `oposs_vertiv_ups-2.0.0.mkp`
gave:

```
-> 200  url /p/oposs-vertiv-ups  errors {}  flash null
   pack.versions.all [[3111, "2.0.0", 0], [3110, "2.0.0", 0], [2080, "1.0.1", 1]]
```

The package page then shows "Number of versions: 3". There is no error text
to recognise; a re-run must check for itself before posting.

The owner can delete a version, pending or not, through the trash icon on the
"All versions" tab (a confirmation box first). Version 3111 was deleted this
way, on the owner's instruction:

```
DELETE /version/destroy
Content-Type: application/json   (same Inertia headers)
body: {"id": 3111}

-> 200  url /p/oposs-vertiv-ups  component packages/view  errors {}
   pack.versions.all [[3110, "2.0.0", 0], [2080, "1.0.1", 1]]
```

## 6. Validation

Not tested, by the owner's choice (a non-MKP file and a mismatched MKP would
have gone to the staff queue if the Exchange accepted them).

## 7. Where the owner sees pending versions

`GET /p/<slug>` with the Inertia headers, logged in as the owner, returns
`props.pack.versions.all`: a list of every version with `id`, `version`,
`status`, `created_at`, `description`, `version_packaged`, `download_url` and
more. `status` is `0` for a pending version and `1` for an accepted one.
`props.pack.versions.latest` is the latest accepted version.

The same request without login returns only accepted versions
(`[[2080, "1.0.1", 1]]` for vertiv while two 2.0.0 were pending), and
`/api/packages/all` still listed `oposs_vertiv_ups-1.0.1.mkp`.

`GET /u/<username>` (component `profile/view`) lists the owner's packages
(`id`, `url_slug`, `name`, `enabled`, `website`, ...) without versions.

`/api/packages/all` answers
`{"success": ..., "data": {"packages": [{"id", "latest_version": {"id",
"min_version", "link"}, "downloads", "subscribed"}, ...]}}` (788 packages on
2026-12-09).

## 8. API token

None. The profile page has: profile information, password, notification
subscription, "Disable Two factor authentication", delete account. The route
table has no token route for authors; the only `api/` routes besides the
public ones are `api/admin/...` for staff.

## Statements in the design that turned out wrong

- Login with `CHECKMK_EXCHANGE_EMAIL` and `CHECKMK_EXCHANGE_PASSWORD`
  (step 4): not possible. `POST /login` needs a Cloudflare Turnstile `token`,
  checked server-side before the credentials. The remember cookie replaces
  these two secrets; the TOTP step and its retry logic stay as designed.
- "the form posts `email`, `password` and `remember` to `POST /login`": the
  body is JSON and has a fourth field, `token`.
- "Two-factor login (Laravel Fortify): the challenge page": the page is
  `/two-factor`, not Fortify's `/two-factor-challenge`; the post to
  `/two-factor/challenge` with `code` is as described. It also takes a
  recovery code.
- "**description** carries the body of the GitHub release": the version page
  sends `description` empty; the version notes the Exchange shows come from
  the MKP's `info.json` description.
- "A new package posts the same form without `package_id`": it sends
  `package_id` as an empty string.
- "The first upload ... sets the name, the text and the icon once": the name
  (MKP `title`) and the website (MKP `download_url`) come from the MKP; the
  upload sets the text and the icon.
- "`GET /api/packages/all` lists every published package": correct, but the
  list sits under `data.packages`, not at the top level.
- "step 5 must recognise the Exchange's answer to a duplicate version": there
  is no such answer; a duplicate is accepted as a new pending version. The
  check belongs before the post: the owner's `GET /p/<slug>` shows pending
  versions with `status: 0`, so step 3 can compare against
  `versions.all` instead of `api/packages/all`.
- Step 2 can use the slug rule (`name` with `_` to `-`) instead of searching
  `api/packages/all` by file name; both work.

## Open questions for the designer

- The remember cookie as the login (item 1): it replaces email, password and
  Turnstile; the TOTP secret is still needed for `/two-factor`. Secrets would
  be the cookie (name and value) and `CHECKMK_EXCHANGE_TOTP`. Costs: the
  owner renews the cookie by hand before its 400 days run out (log in with
  "Remember me", copy the cookie), it probably dies on any logout of the
  account, and the job needs a clear message for an expired cookie (the site
  then shows `/login` instead of `/two-factor`).
- Asking Checkmk for an author API token, or for a Turnstile exemption for
  one account, is now the only route without a browser in the loop.
- Whether `/two-factor` is shown again after `two_fa.confirm_seconds` within
  one session.

## 9. Icon list and an unknown slug

Read-only, logged in as the owner, 2026-12-09.

The icon list is not an Inertia prop. `GET /packages/new` with the Inertia
headers answers `200`, component `packages/upload`, props `errors`, `auth`,
`ziggy`, `flash` and nothing else (`errors: {}`, `flash: null`). The list is
built into the frontend bundle `build/assets/icons-TC0yClTv.js` (the file name
changes with each deploy of the site), as a function that returns an array.

One entry has the shape `{id: <number>, name: <string>, element: <SVG
component>}`. The picker (`icon-select-*.js`) stores `id` with
`setData("icon", d.id)`, so the form field `icon` carries the number; the
upload of item 2 sent `icon="11"`. The edit form sends the package's current
`icon` back unchanged.

The list, in the bundle's order:

- `1`: Servers
- `2`: Notifications
- `3`: Networking
- `4`: Applications
- `5`: SNMP
- `6`: Cloud
- `7`: Security
- `8`: Logging
- `9`: Databases
- `10`: IOT
- `11`: Storage
- `12`: Windows
- `13`: File Storage
- `14`: Linux
- `15`: API
- `16`: Secrets
- `17`: Dashboards
- `18`: Users
- `19`: Localization
- `20`: Certificates
- `21`: Firewall
- `22`: Routers
- `23`: Gauge
- `24`: CPU
- `25`: Power

The lookup for display falls back to `{id: 2, name: "Catalog"}` with a
catalog picture when a package's icon id is not in the list. That id 2 is the
same number as "Notifications" in the list.

An unknown slug, `GET /p/no-such-package-xyz-404`:

```
with the Inertia headers (logged in, and without login via curl):
-> 404  Content-Type: application/json  X-Inertia: true
   component error  url /p/no-such-package-xyz-404
   props errors, auth, ziggy, flash, status   (status 404, errors {})

without the Inertia headers:
-> 404  Content-Type: text/html; charset=UTF-8
```

## 10. Seen in the proof runs

2026-12-09, from the jobs of the proof (run ids in the design under Proof).

- The home page `/` with a live remember cookie neither leads to
  `/two-factor` nor shows `props.auth.user`; a script cannot tell a live
  cookie from a dead one there. `/packages/new` leads an anonymous visitor
  to `/login` (checked with `curl`) and a remembered one to `/two-factor`.
  The reload in section 1 was of a page that needs the login.
- `POST /packages/new` with a description of 5294 characters answered
  `errors.description` = "The description field must not be greater than
  5000 characters." No package was created.
- `POST /packages/new` with the bgp_mon README cut to 4965 characters
  answered `errors.description` = "The description field contains Markdown
  that is not allowed." No package was created. The editor's
  `markdown-config-*.js` lists the allowed tags: strong, em, del, ins, sup,
  sub, mark, br, h1 to h6, p, ul, ol, li, blockquote, code, pre, hr, a
  (href with http, https, mailto or tel), table, thead, tbody, tr, th, td.
  That README had images, relative links and an autolink; which of them the
  site refused is not known.
