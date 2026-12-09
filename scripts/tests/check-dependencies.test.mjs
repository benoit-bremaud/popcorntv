/* global process, URL */
import assert from 'node:assert/strict';
import {
  cpSync,
  existsSync,
  mkdtempSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { classify, packagePaths, verifyPatch } from '../check-dependencies.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const inventory = JSON.parse(
  spawnSync('pnpm', ['-r', 'list', 'picomatch', '--depth', 'Infinity', '--json'], {
    cwd: root,
    encoding: 'utf8',
  }).stdout,
);
const installed = packagePaths(inventory)[0];
function finding(id = 'GHSA-ghv9-86vm-4v8m', version = '7.0.6', name = 'cross-spawn') {
  return {
    results: [
      {
        source: { path: 'pnpm-lock.yaml', type: 'lockfile' },
        packages: [{ package: { name, version, ecosystem: 'npm' }, vulnerabilities: [{ id }] }],
      },
    ],
  };
}

function fixture(t) {
  const directory = mkdtempSync(join(tmpdir(), 'dependency-proof-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  mkdirSync(join(directory, 'patches'));
  cpSync(
    join(root, 'patches/picomatch@4.0.7.patch'),
    join(directory, 'patches/picomatch@4.0.7.patch'),
  );
  cpSync(join(root, 'package.json'), join(directory, 'package.json'));
  const packagePath = join(directory, 'node_modules/picomatch');
  cpSync(installed, packagePath, { recursive: true });
  const graph = [{ devDependencies: { picomatch: { version: '4.0.7', path: packagePath } } }];
  return { directory, packagePath, graph };
}

test('the installed pnpm patch passes identity, fingerprint and actual matcher regressions', () => {
  assert(verifyPatch(root, inventory) >= 1);
});

test('inventory includes nested instances and refuses absent or unexpected versions', () => {
  assert.deepEqual(
    packagePaths([
      {
        dependencies: {
          other: { dependencies: { picomatch: { version: '4.0.7', path: '/fixture' } } },
        },
      },
    ]),
    ['/fixture'],
  );
  for (const graph of [
    [],
    {},
    [{}],
    [{ dependencies: { picomatch: { version: '4.0.8', path: '/fixture' } } }],
  ]) {
    assert.throws(() => packagePaths(graph));
  }
});

for (const [label, mutate, message] of [
  [
    'changed patch',
    (f) => writeFileSync(join(f.directory, 'patches/picomatch@4.0.7.patch'), 'changed'),
    /patch fingerprint/,
  ],
  [
    'missing registration',
    (f) => writeFileSync(join(f.directory, 'package.json'), '{}'),
    /registration/,
  ],
  [
    'wrong package identity',
    (f) => writeFileSync(join(f.packagePath, 'package.json'), '{"name":"other","version":"4.0.7"}'),
    /identity/,
  ],
  [
    'changed parser',
    (f) => writeFileSync(join(f.packagePath, 'lib/parse.js'), 'changed'),
    /parser fingerprint/,
  ],
  [
    'foreign package path',
    (f) => {
      f.graph[0].devDependencies.picomatch.path = installed;
    },
    /outside this installation/,
  ],
])
  test(`proof refuses ${label}`, (t) => {
    const f = fixture(t);
    mutate(f);
    assert.throws(() => verifyPatch(f.directory, f.graph), message);
  });

test('proof refuses a second unpatched installed instance', (t) => {
  const f = fixture(t);
  const other = join(f.directory, 'node_modules/other/picomatch');
  cpSync(f.packagePath, other, { recursive: true });
  writeFileSync(join(other, 'lib/parse.js'), 'unpatched');
  f.graph[0].dependencies = { picomatch: { version: '4.0.7', path: other } };
  assert.throws(() => verifyPatch(f.directory, f.graph), /parser fingerprint/);
});

test('classification passes a clean report and refuses every finding, including the withdrawn picomatch one', () => {
  assert.doesNotThrow(() => classify({ results: [] }, 0));
  const empty = finding();
  empty.results[0].packages[0].vulnerabilities = [];
  assert.doesNotThrow(() => classify(empty, 0));
  for (const report of [finding(), finding('GHSA-fc5q-39xc-vjpf', '4.0.7', 'picomatch')])
    assert.throws(() => classify(report, 1), /unmitigated/);
  assert.throws(() => classify(finding(), 0), /unmitigated/);
  for (const [report, exit, message] of [
    [{ results: [] }, 1, /without a reported finding/],
    [{ results: [] }, 2, /execution failed/],
    [{}, 0, /invalid scanner report/],
    [{ results: [{ source: {} }] }, 0, /invalid scanner result/],
    [{ results: [{ source: {}, packages: [{}] }] }, 0, /invalid scanner package/],
  ])
    assert.throws(() => classify(report, exit), message);
});

test('real CLI boundaries retain raw findings, enforce proofs and refuse scanner errors', (t) => {
  const f = fixture(t);
  const bin = join(f.directory, 'bin');
  mkdirSync(bin);
  const out = join(f.directory, 'evidence');
  const stub = `#!${process.execPath}\nimport fs from 'node:fs';\nimport path from 'node:path';\nconst name=path.basename(process.argv[1]);\nif(name==='pnpm') { console.log(process.env.FIXTURE_INVENTORY); }\nelse {\n const target=process.argv.find(a=>a.startsWith('--output-file='));\n const required=['--lockfile=pnpm-lock.yaml','--lockfile=uv.lock','--all-vulns','--format=json'];\n const config=process.argv.find(a=>a.startsWith('--config='));\n if(!required.every(a=>process.argv.includes(a)) || !config || fs.readFileSync(config.slice('--config='.length),'utf8')!=='') process.exit(8);\n if(process.env.FIXTURE_NO_REPORT) process.exit(1);\n fs.writeFileSync(target.slice('--output-file='.length),process.env.FIXTURE_REPORT);\n process.exit(Number(process.env.FIXTURE_SCANNER_EXIT));\n}\n`;
  // .mjs avoids ambient package type affecting the external CLI fixtures.
  writeFileSync(join(bin, 'package.json'), '{"type":"module"}');
  for (const name of ['pnpm', 'osv-scanner']) writeFileSync(join(bin, name), stub, { mode: 0o755 });
  const script = fileURLToPath(new URL('../check-dependencies.mjs', import.meta.url));
  const code = `import { main } from ${JSON.stringify(script)}; main(process.argv[1]);`;
  const run = (extra = {}) =>
    spawnSync(process.execPath, ['--input-type=module', '-e', code, f.directory], {
      encoding: 'utf8',
      env: {
        ...process.env,
        PATH: bin + ':' + process.env.PATH,
        PCTV_DEPENDENCY_REPORT_DIR: out,
        FIXTURE_INVENTORY: JSON.stringify(f.graph),
        FIXTURE_REPORT: JSON.stringify({ results: [] }),
        FIXTURE_SCANNER_EXIT: '0',
        ...extra,
      },
    });
  const accepted = run();
  assert.equal(accepted.status, 0, accepted.stderr);
  const acceptedDirectory = accepted.stdout.trim().split('evidence=')[1];
  const evidence = JSON.parse(readFileSync(join(acceptedDirectory, 'dependency-mitigation.json')));
  assert.equal(evidence.scannerExit, 0);
  assert.equal(evidence.instances, 1);
  assert.deepEqual(JSON.parse(readFileSync(join(acceptedDirectory, 'osv-raw.json'))), {
    results: [],
  });
  assert.notEqual(run({ FIXTURE_NO_REPORT: '1' }).status, 0);
  assert.notEqual(run({ FIXTURE_SCANNER_EXIT: '2' }).status, 0);
  assert.notEqual(run({ FIXTURE_REPORT: 'malformed' }).status, 0);
  const refusedOut = join(f.directory, 'refused');
  const refused = run({
    FIXTURE_REPORT: JSON.stringify(finding()),
    FIXTURE_SCANNER_EXIT: '1',
    PCTV_DEPENDENCY_REPORT_DIR: refusedOut,
  });
  assert.notEqual(refused.status, 0);
  assert.match(refused.stderr, /unmitigated dependency vulnerability/);
  const [refusedDirectory] = readdirSync(refusedOut).map((name) => join(refusedOut, name));
  assert.deepEqual(JSON.parse(readFileSync(join(refusedDirectory, 'osv-raw.json'))), finding());
  assert(!existsSync(join(refusedDirectory, 'dependency-mitigation.json')));
  writeFileSync(join(f.packagePath, 'lib/parse.js'), 'unpatched');
  assert.notEqual(run().status, 0);
});
