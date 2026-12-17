#!/usr/bin/env node
/* global console, process, URL */
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const SETS = ['primitive', 'semantic.dark', 'viewport.web', 'viewport.tv', 'component'];
const ALIAS = /^\{([^{}]+)\}$/;
const HEX = /^#[0-9a-f]{6}$/;

/** Flatten one DTCG tree into `path → { value, type }`, a group's `$type` reaching its tokens. */
export function flatten(tree, prefix = '', type = undefined, out = new Map()) {
  const own = tree.$type ?? type;
  if ('$value' in tree) return out.set(prefix, { value: tree.$value, type: own });
  for (const [name, child] of Object.entries(tree)) {
    if (name.startsWith('$')) continue;
    assert(child && typeof child === 'object', `${prefix}.${name}: not a token or a group`);
    flatten(child, prefix ? `${prefix}.${name}` : name, own, out);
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

/** Follow aliases to the final token; a missing target or a cycle is an error. */
export function resolve(tokens, path, seen = []) {
  assert(!seen.includes(path), `alias cycle: ${[...seen, path].join(' → ')}`);
  const token = tokens.get(path);
  assert(token, seen.length ? `${seen.at(-1)}: unknown alias {${path}}` : `unknown token ${path}`);
  const alias = typeof token.value === 'string' ? ALIAS.exec(token.value) : null;
  if (!alias) return token;
  const target = resolve(tokens, alias[1], [...seen, path]);
  return { value: target.value, type: token.type ?? target.type };
}

function aliasesIn(value) {
  if (typeof value === 'string') return ALIAS.test(value) ? [ALIAS.exec(value)[1]] : [];
  if (value && typeof value === 'object') return Object.values(value).flatMap(aliasesIn);
  return [];
}

/** Check every alias (also inside composite values), every type and every colour's hex. */
export function validate(tokens) {
  for (const [path, token] of tokens) {
    const resolved = resolve(tokens, path);
    assert(resolved.type, `${path}: no $type`);
    for (const target of aliasesIn(token.value)) resolve(tokens, target, [path]);
    if (resolved.type === 'color') {
      assert(HEX.test(resolved.value?.hex ?? ''), `${path}: colour without a #rrggbb hex`);
    }
  }
}

/** The two viewport sets must hold the same names, so one layout serves web and TV. */
export function sameNames(first, second) {
  const a = [...flatten(first).keys()].sort();
  const b = [...flatten(second).keys()].sort();
  assert.deepEqual(a, b, 'viewport sets hold different token names');
}

function luminance(hex) {
  const channel = (index) => {
    const value = parseInt(hex.slice(index, index + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

/** WCAG 2.x contrast ratio of two opaque sRGB colours. */
export function ratio(first, second) {
  const [low, high] = [luminance(first), luminance(second)].sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
}

/** Build the contrast table rows; `failures` lists the pairs under their required ratio. */
export function contrastTable(tokens, pairs) {
  const lines = [
    '| Pair | Foreground | Background | Ratio | Required | Pass |',
    '|---|---|---|---:|---:|---|',
  ];
  const failures = [];
  for (const { pair, foreground, background, required } of pairs) {
    const [fg, bg] = [foreground, background].map((path) => {
      const { value: colour, type } = resolve(tokens, path);
      assert(type === 'color', `${path}: not a colour`);
      assert((colour.alpha ?? 1) === 1, `${path}: a translucent colour has no fixed contrast`);
      return colour.hex;
    });
    const value = ratio(fg, bg);
    let verdict = 'yes';
    let needed = `${required}:1`;
    if (required === 'exempt-disabled') [verdict, needed] = ['exempt (disabled)', '—'];
    else if (required === 'decorative') [verdict, needed] = ['decorative', '—'];
    else {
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
  let table;
  // The viewport sets share their names by design: validate each against the common sets.
  for (const viewport of ['viewport.web', 'viewport.tv']) {
    const tokens = merge([sets.primitive, sets['semantic.dark'], sets[viewport], sets.component]);
    validate(tokens);
    table = contrastTable(tokens, pairs);
  }
  assert.deepEqual(
    table.failures,
    [],
    `contrast below the requirement: ${table.failures.join(', ')}`,
  );
  const target = join(directory, 'contrast-table.generated.md');
  if (write) writeFileSync(target, table.text);
  else {
    assert.equal(readFileSync(target, 'utf8'), table.text, 'contrast table is stale: run --write');
  }
  return table;
}

/* node:coverage disable */
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const directory = fileURLToPath(new URL('../docs/design/design-system/', import.meta.url));
  try {
    const { text } = run(directory, { write: process.argv.includes('--write') });
    console.log(`design tokens: ok (${text.split('\n').length - 3} contrast pairs)`);
  } catch (error) {
    console.error(`design tokens: ${error.message}`);
    process.exit(1);
  }
}
/* node:coverage enable */
