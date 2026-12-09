// Invoked only by the disposable, network-isolated discovery contract journey.
/* global AbortSignal, Request */
import assert from 'node:assert/strict';
import process from 'node:process';
import { createProwlarrDiscovery } from '../src/discover/prowlarr-discovery.ts';

let phase = 'input';
let summary = '';
try {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const { origin, apiKey, expectedIndexers } = JSON.parse(input);
  const deferred = new Set();
  const search = createProwlarrDiscovery({
    origin,
    apiKey,
    fetch: async (...args) => {
      const response = await globalThis.fetch(...args);
      const [input] = args;
      const address = input instanceof Request ? input.url : input.toString();
      if (address.includes('/search?') && response.ok) {
        const rows = await response.clone().json();
        const row = Array.isArray(rows) ? rows[0] : undefined;
        summary = `release-count=${Array.isArray(rows) ? rows.length : -1},hash=${typeof row?.infoHash},imdb=${typeof row?.imdbId},protocol=${row?.protocol === 'torrent'},id=${typeof row?.indexerId},size=${typeof row?.size},categories=${Array.isArray(row?.categories)}`;
      }
      return response;
    },
    metadata: {
      details: async () => ({
        id: 603,
        imdbId: 'tt0133093',
        title: 'Fixture Movie',
        originalLanguage: 'en',
      }),
    },
    backoff: { deferred: (id) => deferred.has(id), defer: (id) => deferred.add(id) },
  });
  phase = 'search';
  const result = await search(603, AbortSignal.timeout(60_000));
  phase = 'state';
  assert.equal(result.state, 'sources_found');
  phase = 'indexers';
  assert.deepEqual(
    result.candidates.map((candidate) => candidate.indexerId).sort((a, b) => a - b),
    expectedIndexers.toSorted((a, b) => a - b),
  );
  phase = 'metadata';
  assert.ok(
    result.candidates.every(
      (candidate) => /^[45]{40}$/.test(candidate.reference) && candidate.expectedBytes === 1048576,
    ),
  );
  process.stdout.write('Prowlarr source contract passed\n');
} catch {
  // Credentials and upstream payloads never appear in the contract failure output.
  process.stderr.write(`Prowlarr source contract failed: ${phase} ${summary}\n`);
  process.exitCode = 1;
}
