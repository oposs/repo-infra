'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const buildenv = require('./buildenv.js');

const SECRET = 'not-to-be-seen-0815';

function temp(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'buildenv-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return path.join(dir, 'build-env');
}

function run(t, text) {
  const file = temp(t);
  const masked = [];
  let lines;
  let error;
  try {
    lines = buildenv.prepareBuildEnv({ BUILD_ENV: text, BUILD_ENV_FILE: file },
      (value) => masked.push(value));
  } catch (caught) {
    error = caught;
  }
  return { file, masked, lines, error };
}

test('an empty or absent BUILD_ENV writes no file and masks nothing', (t) => {
  for (const text of [undefined, '', '\n  \n']) {
    const { file, masked, lines, error } = run(t, text);
    assert.equal(error, undefined);
    assert.deepEqual(masked, []);
    assert.deepEqual(lines, ['BUILD_ENV is empty; the build gets no variables from it']);
    assert.equal(fs.existsSync(file), false);
  }
});

test('the pairs are masked, written NUL separated and logged by name only', (t) => {
  const text = 'BOX_CLIENT_ID=abc\r\n\nBOX_CLIENT_SECRET=' + SECRET + '==x\nEMPTY=\n';
  const { file, masked, lines, error } = run(t, text);
  assert.equal(error, undefined);
  assert.deepEqual(masked, ['abc', SECRET + '==x']);
  assert.equal(fs.readFileSync(file, 'utf8'),
    'BOX_CLIENT_ID=abc\0BOX_CLIENT_SECRET=' + SECRET + '==x\0EMPTY=\0');
  assert.deepEqual(lines, ['BOX_CLIENT_ID: passed to the build',
    'BOX_CLIENT_SECRET: passed to the build', 'EMPTY: passed to the build']);
  assert.equal(fs.statSync(file).mode & 0o077, 0);
});

test('a value keeps its blanks, equals signs and quotes', () => {
  const { pairs, problems } = buildenv.parseBuildEnv('A= two words = "x" \n');
  assert.deepEqual(problems, []);
  assert.deepEqual(pairs, [{ number: 1, name: 'A', value: ' two words = "x" ' }]);
});

test('a refusal names the line, never the value, and masks first', (t) => {
  const text = [
    'GOOD=' + SECRET,
    SECRET,
    '1BAD=' + SECRET,
    ' LEADING=' + SECRET,
    'PATH=' + SECRET,
    'GOOD=' + SECRET,
  ].join('\n');
  const { file, masked, error } = run(t, text);
  assert.ok(error);
  assert.deepEqual(error.message.split('\n'), [
    'BUILD_ENV line 2 is not of the form NAME=value',
    'BUILD_ENV line 3: the text before = is not a variable name (letters, digits and _, '
      + 'not starting with a digit)',
    'BUILD_ENV line 4: the text before = is not a variable name (letters, digits and _, '
      + 'not starting with a digit)',
    'BUILD_ENV line 5 sets PATH, which would change how the piece builds rather than what '
      + 'the program sees; ri-release-rust-binaries refuses it',
    'BUILD_ENV line 6 sets GOOD a second time',
  ]);
  assert.ok(!error.message.includes(SECRET));
  assert.equal(masked.length, 5);
  assert.ok(masked.every((value) => value === SECRET));
  assert.equal(fs.existsSync(file), false);
});

test('names that take over the build are refused, without case', () => {
  for (const name of ['PATH', 'Path', 'LD_PRELOAD', 'RUSTFLAGS', 'RUSTC_WRAPPER', 'CARGO_HOME',
    'CARGO_TARGET_DIR', 'CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER', 'CARGO_BUILD_RUSTC',
    'CROSS_CONTAINER_ENGINE', 'GITHUB_TOKEN', 'RUNNER_TEMP', 'ACTIONS_RUNTIME_TOKEN',
    'DYLD_INSERT_LIBRARIES', 'BASH_ENV', 'BIN', 'TARGET', 'STATIC', 'BUILD_ENV_FILE',
    'github_env']) {
    assert.equal(buildenv.reservedName(name), true, name);
  }
  for (const name of ['BOX_CLIENT_ID', 'CARGO_PROFILE_RELEASE_LTO', 'MY_PATH', 'TARGETS',
    'RUSTFLAGS_EXTRA']) {
    assert.equal(buildenv.reservedName(name), false, name);
  }
});

test('the same name twice in another case is refused', () => {
  const { problems } = buildenv.parseBuildEnv('Token=a\nTOKEN=b');
  assert.deepEqual(problems, ['BUILD_ENV line 2 sets TOKEN a second time']);
});

test('a NUL in a value is refused, since the file separates pairs with it', () => {
  const { problems } = buildenv.parseBuildEnv('A=x\0y');
  assert.deepEqual(problems, ['BUILD_ENV line 1 holds a NUL character']);
});
