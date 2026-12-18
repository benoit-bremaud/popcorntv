#!/usr/bin/env node
/* global console, process, URL */
import assert from 'node:assert/strict';
import { existsSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const SETS = ['primitive', 'semantic.dark', 'viewport.web', 'viewport.tv', 'component'];
const VIEWPORTS = ['viewport.web', 'viewport.tv'];
const ALIAS = /^\{([^{}]+)\}$/;
const HEX = /^#[0-9a-f]{6}$/;
const STROKE_STYLES = ['solid', 'dashed', 'dotted', 'double', 'groove', 'ridge', 'outset', 'inset'];

/**
 * The sub-type of each field of the composite DTCG types the master uses; `?` marks an optional
 * field. A subset of DTCG: no `inset` shadow, no multi-layer (array) shadow, no gradient; any
 * other field is refused.
 */
const COMPOSITES = {
  border: { color: 'color', width: 'dimension', style: 'strokeStyle' },
  shadow: {
    color: 'color',
    offsetX: 'dimension',
    offsetY: 'dimension',
    blur: 'dimension',
    'spread?': 'dimension',
  },
  transition: { duration: 'duration', delay: 'duration', timingFunction: 'cubicBezier' },
  typography: {
    fontFamily: 'fontFamily',
    fontSize: 'dimension',
    fontWeight: 'fontWeight',
    letterSpacing: 'dimension',
    lineHeight: 'number',
  },
};

const isNumber = (value) => typeof value === 'number' && Number.isFinite(value);
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

/** Linear sRGB channel to its 0–255 gamma-encoded value, clamped to the gamut. */
function encode(linear) {
  const value = linear <= 0.0031308 ? 12.92 * linear : 1.055 * linear ** (1 / 2.4) - 0.055;
  return Math.round(Math.min(1, Math.max(0, value)) * 255);
}

/** The `#rrggbb` hex of an sRGB or OKLCH colour, from its components. */
export function hexOf({ colorSpace, components }) {
  let channels;
  if (colorSpace === 'srgb') channels = components.map((c) => Math.round(c * 255));
  else {
    const [l, c, h] = components;
    const [a, b] = [c * Math.cos((h * Math.PI) / 180), c * Math.sin((h * Math.PI) / 180)];
    const [L, M, S] = [
      l + 0.3963377774 * a + 0.2158037573 * b,
      l - 0.1055613458 * a - 0.0638541728 * b,
      l - 0.0894841775 * a - 1.291485548 * b,
    ].map((x) => x ** 3);
    channels = [
      4.0767416621 * L - 3.3077115913 * M + 0.2309699292 * S,
      -1.2684380046 * L + 2.6097574011 * M - 0.3413193965 * S,
      -0.0041960863 * L - 0.7034186147 * M + 1.707614701 * S,
    ].map(encode);
  }
  return `#${channels.map((x) => x.toString(16).padStart(2, '0')).join('')}`;
}

/** Flatten one DTCG tree into `path → { value, type }`, a group's `$type` reaching its tokens. */
export function flatten(tree, prefix = '', type = undefined, out = new Map()) {
  const own = tree.$type ?? type;
  if ('$value' in tree) {
    const extra = Object.keys(tree).filter((key) => !key.startsWith('$'));
    assert.deepEqual(extra, [], `${prefix}: a token holds only $ keys`);
    return out.set(prefix, { value: tree.$value, type: own });
  }
  for (const [name, child] of Object.entries(tree)) {
    if (name.startsWith('$')) continue;
    const path = prefix ? `${prefix}.${name}` : name;
    assert(!/[.{}]/.test(name), `${path}: a name holds no dot and no brace`);
    assert(isObject(child), `${path}: not a token or a group`);
    flatten(child, path, own, out);
  }
  return out;
}

/** Merge token sets in order; a name defined twice across the given sets is an error. */
export function merge(sets) {
  const tokens = new Map();
  for (const set of sets) {
    for (const [path, token] of flatten(set)) {
      assert(!tokens.has(path), `${path}: defined in two sets`);
      tokens.set(path, token);
    }
  }
  return tokens;
}

/** Follow aliases to the final token; a missing target, a cycle or a type change is an error. */
export function resolve(tokens, path, seen = []) {
  assert(!seen.includes(path), `alias cycle: ${[...seen, path].join(' → ')}`);
  const token = tokens.get(path);
  assert(token, seen.length ? `${seen.at(-1)}: unknown alias {${path}}` : `unknown token ${path}`);
  const alias = typeof token.value === 'string' ? ALIAS.exec(token.value) : null;
  if (!alias) return token;
  const target = resolve(tokens, alias[1], [...seen, path]);
  assert(
    !token.type || !target.type || token.type === target.type,
    `${path}: a ${token.type} cannot alias the ${target.type} {${alias[1]}}`,
  );
  return { value: target.value, type: token.type ?? target.type };
}

function checkColor(where, value, fail) {
  const { colorSpace, components, alpha = 1, hex } = isObject(value) ? value : {};
  if (!HEX.test(hex ?? '')) assert.fail(`${where}: colour without a #rrggbb hex`);
  if (!['srgb', 'oklch'].includes(colorSpace)) fail('an srgb or oklch colour space');
  if (!Array.isArray(components) || components.length !== 3 || !components.every(isNumber)) {
    fail('three numeric components');
  }
  if (!isNumber(alpha) || alpha < 0 || alpha > 1) fail('an alpha from 0 to 1');
  const computed = hexOf(value);
  assert.equal(hex, computed, `${where}: hex ${hex} does not match its components (${computed})`);
}

function checkMeasure(type, value, fail) {
  const units = type === 'dimension' ? ['px', 'rem'] : ['ms', 's'];
  if (!isObject(value) || !isNumber(value.value) || !units.includes(value.unit)) {
    fail(`{ value, unit } with a unit in ${units.join(', ')}`);
  }
}

function checkFontFamily(value, fail) {
  const names = Array.isArray(value) ? value : [value];
  if (!names.length || !names.every((name) => typeof name === 'string' && name)) {
    fail('a name or a list of names');
  }
}

function checkCubicBezier(value, fail) {
  const valid =
    Array.isArray(value) &&
    value.length === 4 &&
    value.every(isNumber) &&
    [value[0], value[2]].every((x) => x >= 0 && x <= 1);
  if (!valid) fail('four numbers with x1 and x2 from 0 to 1');
}

/** One checker per simple DTCG type; the other types are composites. */
const SIMPLE_CHECKS = {
  color: (where, type, value, fail) => checkColor(where, value, fail),
  dimension: (where, type, value, fail) => checkMeasure(type, value, fail),
  duration: (where, type, value, fail) => checkMeasure(type, value, fail),
  number: (where, type, value, fail) => isNumber(value) || fail('a number'),
  fontWeight: (where, type, value, fail) =>
    (isNumber(value) && value >= 1 && value <= 1000) || fail('a weight from 1 to 1000'),
  fontFamily: (where, type, value, fail) => checkFontFamily(value, fail),
  cubicBezier: (where, type, value, fail) => checkCubicBezier(value, fail),
  strokeStyle: (where, type, value, fail) =>
    STROKE_STYLES.includes(value) || fail(`one of ${STROKE_STYLES.join(', ')}`),
};

/** Check a literal value against its DTCG type; `where` names it in the messages. */
function checkValue(tokens, where, type, value) {
  if (typeof value === 'string') {
    assert(!/[{}]/.test(value), `${where}: a brace outside a whole alias`);
  }
  const fail = (shape) => assert.fail(`${where}: a ${type} needs ${shape}`);
  const check = Object.hasOwn(SIMPLE_CHECKS, type) ? SIMPLE_CHECKS[type] : null;
  if (check) check(where, type, value, fail);
  else checkComposite(tokens, where, type, value);
}

function checkComposite(tokens, where, type, value) {
  const fields = Object.hasOwn(COMPOSITES, type) ? COMPOSITES[type] : undefined;
  assert(fields, `${where}: unknown $type ${type}`);
  assert(isObject(value), `${where}: a ${type} needs an object value`);
  const names = new Set(Object.keys(fields).map((field) => field.replace('?', '')));
  for (const key of Object.keys(value)) {
    assert(names.has(key), `${where}: a ${type} has no field ${key}`);
  }
  for (const [field, subtype] of Object.entries(fields)) {
    const name = field.replace('?', '');
    if (!(name in value)) {
      assert(field.endsWith('?'), `${where}: a ${type} needs its field ${name}`);
      continue;
    }
    checkField(tokens, `${where}.${name}`, subtype, value[name]);
  }
}

/** A composite field is a literal of its sub-type or an alias to a token of that type. */
function checkField(tokens, where, subtype, value) {
  const alias = typeof value === 'string' ? ALIAS.exec(value) : null;
  if (!alias) return checkValue(tokens, where, subtype, value);
  const target = resolve(tokens, alias[1], [where]);
  assert.equal(
    target.type,
    subtype,
    `${where}: a ${subtype} cannot alias the ${target.type} {${alias[1]}}`,
  );
}

/** Check every token: a known type, the shape of its value, its aliases and its colour hex. */
export function validate(tokens) {
  for (const [path, token] of tokens) {
    const resolved = resolve(tokens, path);
    assert(resolved.type, `${path}: no $type`);
    const alias = typeof token.value === 'string' && ALIAS.test(token.value);
    if (!alias) checkValue(tokens, path, resolved.type, token.value);
  }
}

/** The two viewport sets must hold the same names and types, so one layout serves web and TV. */
export function sameNames(first, second) {
  const names = (set) =>
    [...flatten(set)]
      .map(([path, { type }]) => `${path}: ${type}`)
      .sort((a, b) => Number(a > b) - Number(a < b));
  assert.deepEqual(names(first), names(second), 'viewport sets hold different token names');
}

function luminance(hex) {
  const channel = (index) => {
    const value = Number.parseInt(hex.slice(index, index + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

/** WCAG 2.x contrast ratio of two opaque sRGB colours. */
export function ratio(first, second) {
  const [low, high] = [luminance(first), luminance(second)].sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
}

const EXEMPTIONS = { 'exempt-disabled': 'exempt (disabled)', decorative: 'decorative' };

/** Build the contrast table rows; `failures` lists the pairs under their required ratio. */
export function contrastTable(tokens, pairs) {
  const lines = [
    '| Pair | Foreground | Background | Ratio | Required | Pass |',
    '|---|---|---|---:|---:|---|',
  ];
  const failures = [];
  for (const { pair, foreground, background, required, reason } of pairs) {
    const [fg, bg] = [foreground, background].map((path) => {
      const { value: colour, type } = resolve(tokens, path);
      assert(type === 'color', `${path}: not a colour`);
      assert((colour.alpha ?? 1) === 1, `${path}: a translucent colour has no fixed contrast`);
      return colour.hex;
    });
    const value = ratio(fg, bg);
    let verdict = 'yes';
    let needed = `${required}:1`;
    if (typeof required === 'string' && Object.hasOwn(EXEMPTIONS, required)) {
      assert(typeof reason === 'string' && reason.trim(), `${pair}: an exemption needs a reason`);
      [verdict, needed] = [EXEMPTIONS[required], '—'];
    } else {
      assert(typeof required === 'number' && required > 1, `${pair}: invalid required ratio`);
      if (value < required) {
        verdict = '**no**';
        failures.push(pair);
      }
    }
    lines.push(
      `| ${pair} | \`${foreground}\` | \`${background}\` | ${value.toFixed(2)}:1 | ${needed} | ${verdict} |`,
    );
  }
  return { text: `${lines.join('\n')}\n`, failures };
}

/** Validate the token master in `directory`; write the contrast table or compare it. */
export function run(directory, { write = false } = {}) {
  const read = (name) => JSON.parse(readFileSync(join(directory, name), 'utf8'));
  const sets = Object.fromEntries(SETS.map((set) => [set, read(`tokens/${set}.tokens.json`)]));
  sameNames(sets['viewport.web'], sets['viewport.tv']);
  const pairs = read('contrast-pairs.json');
  assert(Array.isArray(pairs) && pairs.length > 0, 'contrast-pairs.json: no pair');
  // Each layer reads only the layers below it: a primitive aliases nothing above it, a semantic
  // token no component or viewport token, a component token no viewport token, a viewport token
  // primitives only.
  const [primitive, semantic, component] = [sets.primitive, sets['semantic.dark'], sets.component];
  const closures = [[primitive], [primitive, semantic], [primitive, semantic, component]];
  for (const viewport of VIEWPORTS) closures.push([primitive, sets[viewport]]);
  for (const layers of closures) validate(merge(layers));
  const tables = VIEWPORTS.map((viewport) => {
    const tokens = merge([primitive, semantic, sets[viewport], component]);
    validate(tokens);
    return contrastTable(tokens, pairs);
  });
  const failures = [...new Set(tables.flatMap((table) => table.failures))];
  assert.deepEqual(failures, [], `contrast below the requirement: ${failures.join(', ')}`);
  assert.equal(tables[0].text, tables[1].text, 'the web and TV contrast tables differ');
  const [table] = tables;
  const target = join(directory, 'contrast-table.generated.md');
  if (write) writeFileSync(target, table.text);
  else {
    assert.equal(readFileSync(target, 'utf8'), table.text, 'contrast table is stale: run --write');
  }
  return table;
}

/* node:coverage disable */
if (
  process.argv[1] &&
  existsSync(process.argv[1]) &&
  realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const directory = fileURLToPath(new URL('../docs/design/design-system/', import.meta.url));
  const flags = process.argv.slice(2);
  try {
    const unknown = flags.filter((flag) => flag !== '--write');
    assert.deepEqual(unknown, [], `unknown option ${unknown.join(' ')} (only --write)`);
    const { text } = run(directory, { write: flags.includes('--write') });
    console.log(`design tokens: ok (${text.split('\n').length - 3} contrast pairs)`);
  } catch (error) {
    console.error(`design tokens: ${error.message}`);
    process.exit(1);
  }
}
/* node:coverage enable */
