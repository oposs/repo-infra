'use strict';

// ri-release-rust-binaries: the optional secret BUILD_ENV. Each line NAME=value
// becomes a variable of the Build step and of nothing else, for a program that
// bakes a value into the binary at compile time, as boxyncd does with
// option_env!("BOX_CLIENT_ID"). The check step hands prepareBuildEnv its
// environment and a function that masks a value; it writes the pairs, NUL
// separated, to BUILD_ENV_FILE, which the Build step exports and deletes.
// A value is never part of a message: a refusal names the line number, and
// the name only when it is a valid one.

const fs = require('fs');

const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

// Names that would take over the build rather than feed it. Compared
// without case: Windows hands variables to the compiler without case, so
// path= would replace Path there.
const RESERVED = [
  // The shell and the loader.
  'PATH', 'HOME', 'SHELL', 'IFS', 'ENV', 'BASH_ENV', 'SHELLOPTS', 'BASHOPTS', 'PS4',
  'CDPATH', 'GLOBIGNORE', 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'LD_AUDIT',
  // The variables the Build step reads or sets itself; RUSTFLAGS carries
  // crt-static on the musl legs.
  'BIN', 'TARGET', 'CROSS', 'STATIC', 'BUILD_ENV_FILE', 'RUSTFLAGS', 'RUSTDOCFLAGS',
  // The compiler and where cargo puts the binary the pack step copies.
  'CARGO_ENCODED_RUSTFLAGS', 'CARGO_HOME', 'RUSTC', 'RUSTC_WRAPPER',
  'RUSTC_WORKSPACE_WRAPPER', 'RUSTUP_HOME', 'RUSTUP_TOOLCHAIN',
];
const RESERVED_PREFIXES = [
  'GITHUB_', 'RUNNER_', 'ACTIONS_', 'DYLD_',
  // CARGO_BUILD_* and CARGO_TARGET_* reach rustc, the linker, the runner and
  // the target directory; CROSS_* the image and the container engine.
  'CARGO_BUILD_', 'CARGO_TARGET_', 'CROSS_',
];

function reservedName(name) {
  const upper = name.toUpperCase();
  return RESERVED.includes(upper) || RESERVED_PREFIXES.some((prefix) => upper.startsWith(prefix));
}

// The pairs of `text` and what is wrong with it. `pairs` holds every line that
// has an =, refused or not, so the caller can mask each value before it
// reports a problem. Blank lines are skipped and a trailing CR is dropped.
function parseBuildEnv(text) {
  const pairs = [];
  const problems = [];
  const seen = new Set();
  (text || '').split('\n').forEach((raw, index) => {
    const number = index + 1;
    const line = raw.replace(/\r$/, '');
    if (line.trim() === '') return;
    const at = line.indexOf('=');
    if (at < 0) {
      problems.push(`BUILD_ENV line ${number} is not of the form NAME=value`);
      return;
    }
    const name = line.slice(0, at);
    const value = line.slice(at + 1);
    pairs.push({ number, name, value });
    if (value.includes('\0')) {
      problems.push(`BUILD_ENV line ${number} holds a NUL character`);
    } else if (!NAME.test(name)) {
      problems.push(`BUILD_ENV line ${number}: the text before = is not a variable name `
        + '(letters, digits and _, not starting with a digit)');
    } else if (reservedName(name)) {
      problems.push(`BUILD_ENV line ${number} sets ${name}, which would change how the `
        + 'piece builds rather than what the program sees; ri-release-rust-binaries '
        + 'refuses it');
    } else if (seen.has(name.toUpperCase())) {
      problems.push(`BUILD_ENV line ${number} sets ${name} a second time`);
    }
    seen.add(name.toUpperCase());
  });
  return { pairs, problems };
}

// Masks every value with `mask`, then fails with every problem, or writes the
// pairs to env.BUILD_ENV_FILE. Returns the lines for the log, names only.
// An empty BUILD_ENV writes no file, so the build runs as without the secret.
function prepareBuildEnv(env, mask) {
  const { pairs, problems } = parseBuildEnv(env.BUILD_ENV);
  for (const { value } of pairs) {
    if (value !== '') mask(value);
  }
  if (problems.length > 0) throw new Error(problems.join('\n'));
  if (pairs.length === 0) return ['BUILD_ENV is empty; the build gets no variables from it'];
  if (!env.BUILD_ENV_FILE) throw new Error('BUILD_ENV_FILE is empty');
  const records = pairs.map(({ name, value }) => `${name}=${value}\0`).join('');
  fs.writeFileSync(env.BUILD_ENV_FILE, records, { mode: 0o600 });
  return pairs.map(({ name }) => `${name}: passed to the build`);
}

module.exports = { parseBuildEnv, prepareBuildEnv, reservedName };
