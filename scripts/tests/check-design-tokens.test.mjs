/* global process, URL */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { cpSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import {
  contrastTable,
  flatten,
  hexOf,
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
  components: [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16) / 255),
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
  assert.throws(() => flatten({ space: [] }), /space: not a token or a group/);
});

test('flatten refuses a token that also holds a child', () => {
  assert.throws(
    () => flatten({ g: { $type: 'number', $value: 1, child: { $value: 2 } } }),
    /g: a token holds only \$ keys/,
  );
});

test('flatten refuses a name holding a dot or a brace', () => {
  for (const name of ['a.b', '{a}', 'a}']) {
    assert.throws(
      () => flatten({ g: { [name]: { $type: 'number', $value: 1 } } }),
      /a name holds no dot and no brace/,
    );
  }
});

test('hexOf computes the hex of an sRGB and an OKLCH colour', () => {
  assert.equal(hexOf({ colorSpace: 'srgb', components: [1, 0.5, 0] }), '#ff8000');
  assert.equal(hexOf({ colorSpace: 'oklch', components: [0, 0, 0] }), '#000000');
  assert.equal(hexOf({ colorSpace: 'oklch', components: [1, 0, 0] }), '#ffffff');
  assert.equal(hexOf({ colorSpace: 'oklch', components: [0.7294, 0.1687, 34.05] }), '#ff7a5c');
  // Out of gamut: the channels are clamped, not wrapped.
  assert.equal(hexOf({ colorSpace: 'oklch', components: [0.9, 0.4, 145] }).length, 7);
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

test('resolve refuses an alias to a token of another type', () => {
  const tokens = flatten({
    a: { $type: 'number', $value: 2 },
    b: { $type: 'dimension', $value: '{a}' },
  });
  assert.throws(() => resolve(tokens, 'b'), /b: a dimension cannot alias the number \{a\}/);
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
    {
      ring: {
        $type: 'border',
        $value: { color: '{color.white}', width: { value: 3, unit: 'px' }, style: 'solid' },
      },
    },
  ]);
  assert.doesNotThrow(() => validate(sound));
  const broken = merge([
    palette(),
    { ring: { $type: 'border', $value: { color: '{color.gone}', width: [3, null] } } },
  ]);
  assert.throws(() => validate(broken), /ring\.color: unknown alias \{color\.gone\}/);
});

const px = (value) => ({ value, unit: 'px' });
const check =
  (type, value, extra = {}) =>
  () =>
    validate(
      merge([
        palette(),
        { size: { $type: 'dimension', $value: px(4) } },
        extra,
        { t: { $type: type, $value: value } },
      ]),
    );

test('validate accepts a literal of every supported type', () => {
  const shadow = { color: '{color.veil}', offsetX: px(0), offsetY: px(8), blur: px(24) };
  const cases = [
    ['dimension', { value: 1.5, unit: 'rem' }],
    ['duration', { value: 0.2, unit: 's' }],
    ['number', 0],
    ['fontWeight', 800],
    ['fontFamily', 'Nunito'],
    ['fontFamily', ['Nunito', 'sans-serif']],
    ['cubicBezier', [0.2, -1, 0.8, 2]],
    ['strokeStyle', 'dashed'],
    ['shadow', shadow],
    ['shadow', { ...shadow, spread: '{size}' }],
    [
      'transition',
      {
        duration: { value: 1, unit: 'ms' },
        delay: { value: 0, unit: 'ms' },
        timingFunction: [0, 0, 1, 1],
      },
    ],
    [
      'typography',
      {
        fontFamily: 'Nunito',
        fontSize: '{size}',
        fontWeight: 600,
        letterSpacing: px(0),
        lineHeight: 1.4,
      },
    ],
  ];
  for (const [type, value] of cases) assert.doesNotThrow(check(type, value), `${type}`);
});

test('validate refuses a literal of the wrong shape for its type', () => {
  const cases = [
    ['dimension', 4, /a dimension needs \{ value, unit \}/],
    ['dimension', { value: 4, unit: 'ms' }, /a dimension needs/],
    ['duration', { value: '1', unit: 'ms' }, /a duration needs/],
    ['number', '1', /a number needs a number/],
    ['number', Number.NaN, /a number needs a number/],
    ['fontWeight', 0, /a weight from 1 to 1000/],
    ['fontWeight', 'bold', /a weight from 1 to 1000/],
    ['fontWeight', 1001, /a weight from 1 to 1000/],
    ['fontFamily', [], /a name or a list of names/],
    ['fontFamily', ['Nunito', 3], /a name or a list of names/],
    ['fontFamily', ['Nunito', ''], /a name or a list of names/],
    ['cubicBezier', [0, 0, 1], /four numbers/],
    ['cubicBezier', [1.2, 0, 1, 1], /four numbers/],
    ['cubicBezier', [-0.1, 0, 1, 1], /four numbers/],
    ['cubicBezier', [0, 0, 1.5, 1], /four numbers/],
    ['cubicBezier', [0, 'x', 1, 1], /four numbers/],
    ['cubicBezier', 'ease', /four numbers/],
    ['strokeStyle', 'wavy', /one of solid/],
    ['gradient', [], /unknown \$type gradient/],
    ['toString', 1, /unknown \$type toString/],
    ['constructor', {}, /unknown \$type constructor/],
    ['border', 'solid', /a border needs an object value/],
    ['border', { color: '{color.white}', width: px(1) }, /a border needs its field style/],
    [
      'border',
      { color: '{color.white}', width: px(1), style: 'solid', glow: 1 },
      /a border has no field glow/,
    ],
    [
      'border',
      { color: '{color.white}', width: '{color.black}', style: 'solid' },
      /t\.width: a dimension cannot alias the color/,
    ],
    [
      'border',
      { color: '#fff', width: px(1), style: 'solid' },
      /t\.color: colour without a #rrggbb hex/,
    ],
    ['strokeStyle', '{dash', /a brace outside a whole alias/],
    ['fontFamily', 'Nu{nito}', /a brace outside a whole alias/],
  ];
  for (const [type, value, message] of cases) assert.throws(check(type, value), message, `${type}`);
});

test('validate refuses a token without a type and a colour without a hex', () => {
  assert.throws(() => validate(flatten({ a: { $value: 1 } })), /a: no \$type/);
  for (const value of [
    { colorSpace: 'srgb' },
    { ...colour('#ffffff'), hex: '#FFF' },
    'red',
    null,
  ]) {
    const tokens = flatten({ c: { $type: 'color', $value: value } });
    assert.throws(() => validate(tokens), /c: colour without a #rrggbb hex/);
  }
});

test('validate refuses a colour whose space, components, alpha or hex is wrong', () => {
  const white = colour('#ffffff');
  const cases = [
    [{ ...white, colorSpace: 'hsl' }, /an srgb or oklch colour space/],
    [{ ...white, components: [1, 1] }, /three numeric components/],
    [{ ...white, components: [1, 1, 'x'] }, /three numeric components/],
    [{ ...white, alpha: 2 }, /an alpha from 0 to 1/],
    [{ ...white, alpha: '1' }, /an alpha from 0 to 1/],
    [{ ...white, hex: '#fffffe' }, /hex #fffffe does not match its components \(#ffffff\)/],
  ];
  for (const [value, message] of cases) {
    assert.throws(() => validate(flatten({ c: { $type: 'color', $value: value } })), message);
  }
});

test('sameNames compares the names and types, not the values', () => {
  const web = { type: { $type: 'number', body: { $value: 16 } } };
  const tv = { type: { $type: 'number', body: { $value: 28 } } };
  assert.doesNotThrow(() => sameNames(web, tv));
  tv.type.label = { $value: 24 };
  assert.throws(() => sameNames(web, tv), /viewport sets hold different token names/);
  delete tv.type.label;
  tv.type.body = { $type: 'fontWeight', $value: 600 };
  assert.throws(() => sameNames(web, tv), /viewport sets hold different token names/);
});

test('sameNames ignores the order of the names', () => {
  const web = { a: { $type: 'number', $value: 1 }, b: { $type: 'number', $value: 2 } };
  const tv = { b: { $type: 'number', $value: 2 }, a: { $type: 'number', $value: 1 } };
  assert.doesNotThrow(() => sameNames(web, tv));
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
      reason: 'inactive',
    },
    {
      pair: 'Track',
      foreground: 'color.grey',
      background: 'color.white',
      required: 'decorative',
      reason: 'frame only',
    },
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
  for (const required of [1, 0, '4.5', 'exempt', 'toString', null]) {
    assert.throws(() => contrastTable(tokens, pair('color.text', required)), /P: invalid required/);
  }
  for (const reason of [undefined, '', '  ', 3]) {
    const exempt = [{ ...pair('color.text', 'decorative')[0], reason }];
    assert.throws(() => contrastTable(tokens, exempt), /P: an exemption needs a reason/);
  }
});

test('the committed token master is sound and its contrast table is current', () => {
  const { text, failures } = run(master);
  assert.deepEqual(failures, []);
  assert.equal(text.split('\n').length - 3, 46);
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

test('run refuses a lower layer that aliases a higher one', (t) => {
  const directory = copy(t);
  edit(directory, 'tokens/primitive.tokens.json', (data) => {
    data.space[0].$value = '{gutter.page}';
  });
  assert.throws(() => run(directory), /space\.0: unknown alias \{gutter\.page\}/);
  const second = copy(t);
  edit(second, 'tokens/semantic.dark.tokens.json', (data) => {
    data.color.text.primary.$value = '{button.primary.text}';
  });
  assert.throws(() => run(second), /color\.text\.primary: unknown alias \{button\.primary\.text\}/);
  const third = copy(t);
  edit(third, 'tokens/component.tokens.json', (data) => {
    data.button.radius.$value = '{target.min}';
  });
  assert.throws(() => run(third), /button\.radius: unknown alias \{target\.min\}/);
  const fourth = copy(t);
  for (const set of ['viewport.web', 'viewport.tv']) {
    edit(fourth, `tokens/${set}.tokens.json`, (data) => {
      data.probe = { $type: 'dimension', $value: '{button.radius}' };
    });
  }
  assert.throws(() => run(fourth), /probe: unknown alias \{button\.radius\}/);
});

test('run fails on a pair under its requirement in the web set only', (t) => {
  const directory = copy(t);
  const accent = (hex) => ({ $type: 'color', $value: colour(hex) });
  edit(directory, 'tokens/viewport.web.tokens.json', (data) => {
    data.accent = accent('#1c2640');
  });
  edit(directory, 'tokens/viewport.tv.tokens.json', (data) => {
    data.accent = accent('#ffffff');
  });
  edit(directory, 'contrast-pairs.json', (data) => {
    data.push({
      pair: 'Accent',
      foreground: 'accent',
      background: 'color.background.default',
      required: 4.5,
    });
  });
  assert.throws(() => run(directory), /contrast below the requirement: Accent\n/);
});

test('run fails on a pair under its requirement in the TV set only', (t) => {
  const directory = copy(t);
  const accent = (hex) => ({ $type: 'color', $value: colour(hex) });
  edit(directory, 'tokens/viewport.web.tokens.json', (data) => {
    data.accent = accent('#ffffff');
  });
  edit(directory, 'tokens/viewport.tv.tokens.json', (data) => {
    data.accent = accent('#1c2640');
  });
  edit(directory, 'contrast-pairs.json', (data) => {
    data.push({
      pair: 'Accent',
      foreground: 'accent',
      background: 'color.background.default',
      required: 4.5,
    });
  });
  assert.throws(() => run(directory), /contrast below the requirement: Accent\n/);
});

test('run fails when the web and TV tables differ', (t) => {
  const directory = copy(t);
  const accent = (hex) => ({ $type: 'color', $value: colour(hex) });
  edit(directory, 'tokens/viewport.web.tokens.json', (data) => {
    data.accent = accent('#ffffff');
  });
  edit(directory, 'tokens/viewport.tv.tokens.json', (data) => {
    data.accent = accent('#f5efe8');
  });
  edit(directory, 'contrast-pairs.json', (data) => {
    data.push({
      pair: 'Accent',
      foreground: 'accent',
      background: 'color.background.default',
      required: 4.5,
    });
  });
  assert.throws(() => run(directory), /the web and TV contrast tables differ/);
});

const script = fileURLToPath(new URL('../check-design-tokens.mjs', import.meta.url));
const cli = (path, ...flags) => spawnSync(process.execPath, [path, ...flags], { encoding: 'utf8' });

test('the command line checks the master, refuses an unknown option and runs through a link', (t) => {
  const ok = cli(script);
  assert.equal(ok.status, 0, ok.stderr);
  assert.match(ok.stdout, /design tokens: ok \(46 contrast pairs\)/);
  const bad = cli(script, '--wirte');
  assert.equal(bad.status, 1);
  assert.match(bad.stderr, /unknown option --wirte \(only --write\)/);
  const directory = mkdtempSync(join(tmpdir(), 'design-tokens-link-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const link = join(directory, 'check.mjs');
  symlinkSync(script, link);
  const linked = cli(link);
  assert.equal(linked.status, 0, linked.stderr);
  assert.match(linked.stdout, /design tokens: ok/);
});

test('sameNames orders names that locale collation ties', () => {
  const web = { é: { $type: 'number', $value: 1 }, é: { $type: 'number', $value: 2 } };
  const tv = { é: { $type: 'number', $value: 2 }, é: { $type: 'number', $value: 1 } };
  assert.doesNotThrow(() => sameNames(web, tv));
});
