/* global URL */
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import {
  contrastTable,
  flatten,
  merge,
  ratio,
  resolve,
  run,
  sameNames,
  validate,
} from '../check-design-tokens.mjs';

const master = fileURLToPath(new URL('../../docs/design/design-system/', import.meta.url));
const colour = (hex, alpha) => ({
  colorSpace: 'srgb',
  components: [0, 0, 0],
  hex,
  ...(alpha === undefined ? {} : { alpha }),
});
const palette = () => ({
  color: {
    $type: 'color',
    black: { $value: colour('#000000') },
    white: { $value: colour('#ffffff') },
    grey: { $value: colour('#777777') },
    veil: { $value: colour('#000000', 0.5) },
    text: { $value: '{color.white}' },
    page: { $value: '{color.black}' },
  },
});

function copy(t) {
  const directory = mkdtempSync(join(tmpdir(), 'design-tokens-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  cpSync(master, directory, { recursive: true });
  return directory;
}

function edit(directory, name, change) {
  const path = join(directory, name);
  const data = JSON.parse(readFileSync(path, 'utf8'));
  change(data);
  writeFileSync(path, JSON.stringify(data));
}

test('flatten gives every token its path and the type of its group', () => {
  const tokens = flatten({
    $description: 'ignored',
    space: { $type: 'dimension', 1: { $value: { value: 4, unit: 'px' } } },
    weight: { bold: { $type: 'fontWeight', $value: 800 } },
  });
  assert.deepEqual([...tokens.keys()], ['space.1', 'weight.bold']);
  assert.equal(tokens.get('space.1').type, 'dimension');
  assert.equal(tokens.get('weight.bold').type, 'fontWeight');
});

test('flatten refuses a leaf that is neither a token nor a group', () => {
  assert.throws(() => flatten({ space: { 1: 4 } }), /space\.1: not a token or a group/);
  assert.throws(() => flatten({ space: null }), /space: not a token or a group/);
});

test('merge refuses a name defined in two sets', () => {
  assert.equal(merge([palette(), { size: { a: { $type: 'number', $value: 1 } } }]).size, 7);
  assert.throws(() => merge([palette(), palette()]), /color\.black: defined in two sets/);
});

test('resolve follows a chain of aliases to the value', () => {
  const tokens = merge([palette(), { on: { $type: 'color', page: { $value: '{color.text}' } } }]);
  assert.equal(resolve(tokens, 'on.page').value.hex, '#ffffff');
  assert.equal(resolve(tokens, 'color.black').value.hex, '#000000');
});

test('resolve takes the type of the target when the alias has none', () => {
  const tokens = flatten({
    a: { $type: 'number', $value: 2 },
    b: { $value: '{a}' },
  });
  assert.equal(resolve(tokens, 'b').type, 'number');
});

test('resolve names an unknown token, an unknown alias and a cycle', () => {
  const tokens = flatten({
    $type: 'number',
    a: { $value: '{b}' },
    b: { $value: '{a}' },
    c: { $value: '{missing}' },
  });
  assert.throws(() => resolve(tokens, 'nowhere'), /unknown token nowhere/);
  assert.throws(() => resolve(tokens, 'c'), /c: unknown alias \{missing\}/);
  assert.throws(() => resolve(tokens, 'a'), /alias cycle: a → b → a/);
});

test('validate accepts a sound set and checks aliases inside composite values', () => {
  const sound = merge([
    palette(),
    { ring: { $type: 'border', $value: { color: '{color.white}', width: 3, style: 'solid' } } },
  ]);
  assert.doesNotThrow(() => validate(sound));
  const broken = merge([
    palette(),
    { ring: { $type: 'border', $value: { color: '{color.gone}', width: [3, null] } } },
  ]);
  assert.throws(() => validate(broken), /ring: unknown alias \{color\.gone\}/);
});

test('validate refuses a token without a type and a colour without a hex', () => {
  assert.throws(() => validate(flatten({ a: { $value: 1 } })), /a: no \$type/);
  for (const value of [{ colorSpace: 'srgb' }, colour('#FFF'), colour('red'), 'red']) {
    const tokens = flatten({ c: { $type: 'color', $value: value } });
    assert.throws(() => validate(tokens), /c: colour without a #rrggbb hex/);
  }
});

test('sameNames compares the names, not the values', () => {
  const web = { type: { $type: 'number', body: { $value: 16 } } };
  const tv = { type: { $type: 'number', body: { $value: 28 } } };
  assert.doesNotThrow(() => sameNames(web, tv));
  tv.type.label = { $value: 24 };
  assert.throws(() => sameNames(web, tv), /viewport sets hold different token names/);
});

test('ratio matches the WCAG reference values in either order', () => {
  assert.equal(ratio('#000000', '#ffffff'), 21);
  assert.equal(ratio('#ffffff', '#000000'), 21);
  assert.equal(ratio('#336699', '#336699'), 1);
  assert.equal(ratio('#777777', '#ffffff').toFixed(2), '4.48');
  assert.equal(ratio('#767676', '#ffffff').toFixed(2), '4.54');
});

test('contrastTable renders one row per pair and lists the failing ones', () => {
  const tokens = merge([palette()]);
  const { text, failures } = contrastTable(tokens, [
    { pair: 'Text on page', foreground: 'color.text', background: 'color.page', required: 4.5 },
    { pair: 'Grey on white', foreground: 'color.grey', background: 'color.white', required: 4.5 },
    { pair: 'Edge', foreground: 'color.grey', background: 'color.white', required: 4.47 },
    {
      pair: 'Off',
      foreground: 'color.grey',
      background: 'color.white',
      required: 'exempt-disabled',
    },
    { pair: 'Track', foreground: 'color.grey', background: 'color.white', required: 'decorative' },
  ]);
  assert.deepEqual(failures, ['Grey on white']);
  assert.deepEqual(text.split('\n').slice(2), [
    '| Text on page | `color.text` | `color.page` | 21.00:1 | 4.5:1 | yes |',
    '| Grey on white | `color.grey` | `color.white` | 4.48:1 | 4.5:1 | **no** |',
    '| Edge | `color.grey` | `color.white` | 4.48:1 | 4.47:1 | yes |',
    '| Off | `color.grey` | `color.white` | 4.48:1 | — | exempt (disabled) |',
    '| Track | `color.grey` | `color.white` | 4.48:1 | — | decorative |',
    '',
  ]);
});

test('contrastTable refuses a translucent colour, a non-colour and a bad requirement', () => {
  const tokens = merge([palette(), { gap: { $type: 'number', $value: 2 } }]);
  const pair = (foreground, required = 3) => [
    { pair: 'P', foreground, background: 'color.page', required },
  ];
  assert.throws(
    () => contrastTable(tokens, pair('color.veil')),
    /color\.veil: a translucent colour/,
  );
  assert.throws(() => contrastTable(tokens, pair('gap')), /gap: not a colour/);
  assert.throws(() => contrastTable(tokens, pair('color.gone')), /unknown token color\.gone/);
  for (const required of [1, 0, '4.5', 'exempt', null]) {
    assert.throws(() => contrastTable(tokens, pair('color.text', required)), /P: invalid required/);
  }
});

test('the committed token master is sound and its contrast table is current', () => {
  const { text, failures } = run(master);
  assert.deepEqual(failures, []);
  assert.equal(text.split('\n').length - 3, 33);
});

test('run reports a stale table and --write refreshes it', (t) => {
  const directory = copy(t);
  writeFileSync(join(directory, 'contrast-table.generated.md'), 'stale\n');
  assert.throws(() => run(directory), /contrast table is stale: run --write/);
  run(directory, { write: true });
  assert.doesNotThrow(() => run(directory));
});

test('run fails on a pair under its requirement and does not write the table', (t) => {
  const directory = copy(t);
  edit(directory, 'tokens/semantic.dark.tokens.json', (data) => {
    data.color.text.primary.$value = '{color.night.950}';
  });
  const before = readFileSync(join(directory, 'contrast-table.generated.md'), 'utf8');
  assert.throws(
    () => run(directory, { write: true }),
    /contrast below the requirement: Body text on background/,
  );
  assert.equal(readFileSync(join(directory, 'contrast-table.generated.md'), 'utf8'), before);
});

test('run fails on a broken alias in the TV set only', (t) => {
  const directory = copy(t);
  edit(directory, 'tokens/viewport.tv.tokens.json', (data) => {
    const group = Object.values(data).find((value) => value && typeof value === 'object');
    const token = Object.values(group).find(
      (value) => typeof value === 'object' && '$value' in value,
    );
    token.$value = '{space.missing}';
  });
  assert.throws(() => run(directory), /unknown alias \{space\.missing\}/);
});

test('run fails when the viewport sets diverge or the pair list is empty', (t) => {
  const directory = copy(t);
  edit(directory, 'contrast-pairs.json', (data) => data.splice(0));
  assert.throws(() => run(directory), /contrast-pairs\.json: no pair/);
  edit(directory, 'tokens/viewport.web.tokens.json', (data) => {
    data.extra = { $type: 'number', $value: 1 };
  });
  assert.throws(() => run(directory), /viewport sets hold different token names/);
});
