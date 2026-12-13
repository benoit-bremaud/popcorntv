import { expect, it } from 'vitest';
import {
  canonicalProwlarrMetainfoPath,
  captureProwlarrMetainfoPath,
} from './prowlarr-metainfo-path.js';

const origin = 'http://127.0.0.1:19696';
const key = 'b'.repeat(32);

it('retains a canonical private proxy path while removing the configured API key', () => {
  expect(
    captureProwlarrMetainfoPath(
      `${origin}/1/download?apikey=${key}&link=AbC_12-xy&file=A+film`,
      1,
      origin,
      key,
    ),
  ).toBe('/1/download?link=AbC_12-xy&file=A+film');
  expect(
    captureProwlarrMetainfoPath(
      `${origin}/api/v1/indexer/1/download?file=Movie&link=abc`,
      1,
      origin,
      key,
    ),
  ).toBe('/1/download?link=abc&file=Movie');
});

it.each([
  'https://external.invalid/1/download?link=abc&file=t',
  `${origin}/2/download?link=abc&file=t`,
  `${origin}/1/download?link=abc&link=def&file=t`,
  `${origin}/1/download?link=abc&file=t&extra=secret`,
  `${origin}/1/download?link=abc&file=t#fragment`,
  `${origin}/1/download?link=abc&file=t&apikey=wrong`,
  `${origin}/1/download?link=https%3A%2F%2Fexternal.invalid&file=t`,
  `${origin}/1/download?link=abc&file=%0aPrivate`,
  `${origin}/1/download?link=abc&file=t&apikey=${key}&apikey=${key}`,
  'http://user:password@127.0.0.1:19696/1/download?link=abc&file=t',
])('refuses a foreign or ambiguous download locator: %#', (value) => {
  expect(captureProwlarrMetainfoPath(value, 1, origin, key)).toBeUndefined();
});

it.each([
  '//external.invalid/1/download?link=abc&file=t',
  '/1/download?link=abc&file=t&apikey=private',
  '/1/download?link=abc&file=',
  '/1/download?link=a%3db&file=t',
])('refuses unsafe persisted paths %#', (path) => {
  expect(canonicalProwlarrMetainfoPath(path, 1)).toBeUndefined();
});
