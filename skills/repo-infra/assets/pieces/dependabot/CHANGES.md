# dependabot

Upgrade notes, newest first. Each section says what a caller or
.github/repo-infra.json must change to take that version.

## v5

No caller change. The `dependabot` key of `.github/repo-infra.json` may name
any Dependabot ecosystem, also one no CI piece builds because the repository
runs that CI in `ci-local.yml`, for example `"dependabot": {"pub": ["/"],
"bundler": ["/"]}`. Such an entry covers the listed directories only, so list
`/` when the project is at the top. A v4 file with such an entry added by
hand reads outdated, and `apply` drops the entry unless the key names it, so
add the key first.

## v4

No caller change. An ecosystem's entry can cover directories besides `/`:
list them under the `dependabot` key of `.github/repo-infra.json`, for example
`"dependabot": {"cargo": ["/tools/gen"]}`, and the entry reads `directories:`
with `/` first. Without the key every entry stays as v3 wrote it.

## v3

No caller change. The file gains one weekly entry for each ecosystem the
callers' CI pieces build, for example `cargo` for `ri-ci-rust`. Every entry
carries the labels `dependencies` and `no-changelog`.

## v2

No caller change. The file gained the header block.
