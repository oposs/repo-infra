# Brief: explore the Checkmk Exchange upload in a browser

For a Claude Code session with Claude in Chrome, started outside Code Mode
(`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0 claude --chrome`) in
`/home/oetiker/checkouts/repo-infra`. The owner logs the Chrome session in to
exchange.checkmk.com with the account "OETIKER+PARTNER AG" before you start.

## Why

repo-infra is getting a publish piece, `ri-publish-checkmk-exchange`, that
uploads the MKP of each GitHub release to the Checkmk Exchange with no person
involved. Read the design first:
`docs/superpowers/specs/2026-12-09-checkmk-exchange-publish-design.md`.
The Exchange has no author API, so the piece posts the same forms a browser
posts. The design was made from the public pages and their JavaScript only.
Your job is to watch the real requests and answers, so the piece can be built
against facts instead of guesses. Build nothing; report.

## Test candidates

On the Exchange now (6): oposs_freeradius 1.0.2, oposs_pbs 1.4.1,
oposs_vertiv_ups 1.0.1, oposs_wiseways_ups 0.6.2, oposs_smart_error 1.3.1,
oposs_zpool_iostat 0.4.1.

Not on the Exchange yet (10): cmk-oposs_cisco_temperature, cmk-oposs_ceph,
cmk-oposs_bgp_mon, cmk-oposs_isam_alarm, cmk-oposs_huawei_ups,
cmk-oposs_nfm_t, cmk-oposs_next_ups, cmk-oposs_isam_gpon,
cmk-oposs_eltek_sp2, cmk-oposs_apc_wireless (all under github.com/oposs).
Take the `.mkp` from each repository's latest GitHub release
(`gh release download -R oposs/<repo> -p '*.mkp'`) into the scratchpad.
Upload to the Exchange only the packages and versions the owner names; ask
first. Every upload lands in the review queue of the Checkmk staff.

## What to find out

For each request, record the method, URL, request headers that matter
(`X-XSRF-TOKEN`, `X-Inertia`, `X-Inertia-Version`, `Content-Type`),
the form fields, the status code, the response headers (`Location`,
`X-Inertia-Location`, `Set-Cookie` names only) and the response body or
the Inertia page props (`errors`, `flash`). Use the Network tab or read
`performance`/fetch hooks through the page; never copy cookie values,
the password or a TOTP code into notes.

1. Login: `POST /login` and, if 2FA is on, `POST /two-factor/challenge`.
   What answers a wrong code, a reused code and too many attempts (only if it
   can be seen without locking the account; do not force a lockout).
2. New package: `POST /packages/new` with a plugin not yet on the Exchange.
   Which fields are required (name, description, icon, website, mkp); what
   the Exchange takes from the MKP itself; where the new package's id and
   slug appear; what the page says about review.
3. New version: `POST /packages/versions/new` for a package on the Exchange.
   Is `description` shown as version notes or as package text? Markdown?
4. A version while an earlier one awaits review: accepted or refused, and
   with which message.
5. The same version twice: the exact error, if any. Only with the owner's
   consent, as it adds to the staff queue.
6. Validation: the answer to a file that is not an MKP, and to an MKP whose
   name does not match the package (if the owner allows it).
7. Where a logged-in owner sees versions awaiting review (a page or JSON),
   so a re-run can detect a pending upload before posting again.
8. Whether the account settings offer an API token or similar anywhere.

## Report

Write the findings to
`docs/superpowers/specs/2026-12-09-checkmk-exchange-findings.md`: one section
per item above, the requests as shown (secrets removed), and a list of the
statements in the design that turned out wrong. Do not commit; the
designing session picks it up.
