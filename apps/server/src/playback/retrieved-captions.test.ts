import { expect, it } from 'vitest';
import { normalizeRetrievedCaptions } from './retrieved-captions.js';

const captions = 'WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nBonjour\n';
it('normalizes a complete bounded plain caption set with cue IDs and notes', () => {
  expect(normalizeRetrievedCaptions(`\uFEFF${captions.replaceAll('\n', '\r\n')}`, 10)).toBe(
    captions,
  );
  expect(
    normalizeRetrievedCaptions(
      'WEBVTT\n\nNOTE checked\n\ncue-1\n00:01.000 --> 00:03.000 align:start\nBonjour\n',
      10,
    ),
  ).toContain('cue-1');
});

it.each([
  'WEBVTT',
  'not vtt',
  'WEBVTT\n\nNOTE no cues',
  'WEBVTT\n\n00:00:03.000 --> 00:00:01.000\nBad',
  'WEBVTT\n\n00:00:01.000 --> 00:00:01.000\nEmpty',
  'WEBVTT\n\n00:99:01.000 --> 00:99:03.000\nBad',
  'WEBVTT\n\n00:00:01.000 --> 00:00:59.000\nToo late',
  'WEBVTT\n\n00:00:01.000 --> 00:00:03.000',
  `${captions}\u0000`,
  `WEBVTT\n\n${'x'.repeat(1024 * 1024)}`,
])('rejects invalid/incomplete or unbounded caption content (case %#)', (text) => {
  expect(normalizeRetrievedCaptions(text, 10)).toBeUndefined();
});

it.each([0, -1, Infinity, NaN])('requires a valid movie duration %s', (duration) => {
  expect(normalizeRetrievedCaptions(captions, duration)).toBeUndefined();
});

it('rejects a valid but incomplete extraction against the subtitle sample count', () => {
  expect(normalizeRetrievedCaptions(captions, 10, 2)).toBeUndefined();
  expect(normalizeRetrievedCaptions(captions, 10, 1)).toBe(captions);
});
