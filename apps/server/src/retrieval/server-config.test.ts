import { expect, it } from 'vitest';
import { loadRetrievalConfig, parseRetrievalConfig } from './server-config.js';

it('requires explicit activation before accessing operator files', async () => {
  expect(await loadRetrievalConfig(undefined)).toBeNull();
  expect(await loadRetrievalConfig('0')).toBeNull();
  await expect(loadRetrievalConfig('true')).rejects.toThrow('Invalid RETRIEVAL_ENABLED');
});

it.each(['{', '{}', '{"credential":{"key":"private"}}'])(
  'rejects incomplete input without exposing values',
  (raw) => {
    expect(() => parseRetrievalConfig(raw)).toThrow(/^Invalid private retrieval configuration$/);
  },
);
