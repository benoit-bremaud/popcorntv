// Invoked only by the disposable, network-isolated discovery contract journey.
/* global AbortSignal */
import assert from 'node:assert/strict';
import { Buffer } from 'node:buffer';
import process from 'node:process';
import { createProwlarrDiscovery } from '../src/discover/prowlarr-discovery.ts';
import {
  createNativeSearchTransport,
  isSearchLocator,
} from '../src/retrieval/native-search-transport.ts';

let phase = 'input';
try {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const { socketPath, credential, expectedIndexers } = JSON.parse(input);
  const deferred = new Set();
  const search = createProwlarrDiscovery({
    transport: createNativeSearchTransport({
      socketPath,
      credential: { ...credential, key: Buffer.from(credential.key, 'base64') },
    }),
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
      (candidate) =>
        /^[45]{40}$/.test(candidate.reference) &&
        candidate.expectedBytes === 1048576 &&
        isSearchLocator(candidate.metainfoPath),
    ),
  );
  process.stdout.write('Prowlarr source contract passed\n');
} catch {
  // Credentials and upstream payloads never appear in the contract failure output.
  process.stderr.write(`Prowlarr source contract failed: ${phase}\n`);
  process.exitCode = 1;
}
