import { describe, expect, it } from 'vitest';
import { audioLabels, languageLabel } from './language.js';

describe('languageLabel (issue #260)', () => {
  it('maps ISO 639-2 codes to readable language names', () => {
    expect(languageLabel('ger')).toBe('Deutsch');
    expect(languageLabel('eng')).toBe('English');
    expect(languageLabel('spa')).toBe('Español');
    expect(languageLabel('fre')).toBe('Français');
    expect(languageLabel('fra')).toBe('Français');
    expect(languageLabel('ita')).toBe('Italiano');
    expect(languageLabel('dut')).toBe('Nederlands');
    expect(languageLabel('nld')).toBe('Nederlands');
    expect(languageLabel('pol')).toBe('Polski');
    expect(languageLabel('por')).toBe('Português');
    expect(languageLabel('rus')).toBe('Русский');
    expect(languageLabel('vie')).toBe('Tiếng Việt');
  });

  it('maps ISO 639-1 two-letter codes to readable language names', () => {
    expect(languageLabel('de')).toBe('Deutsch');
    expect(languageLabel('en')).toBe('English');
    expect(languageLabel('fr')).toBe('Français');
    expect(languageLabel('es')).toBe('Español');
    expect(languageLabel('it')).toBe('Italiano');
  });

  it('distinguishes Tagalog and Twi from the native locale aliases', () => {
    expect(languageLabel('tgl')).toBe('Tagalog');
    expect(languageLabel('tl')).toBe('Tagalog');
    expect(languageLabel('fil')).toBe('Filipino');
    expect(languageLabel('twi')).toBe('Twi');
    expect(languageLabel('tw')).toBe('Twi');
    expect(languageLabel('ak')).toBe('Akan');
  });

  it('says nothing for an undetermined language (#157)', () => {
    expect(languageLabel('und')).toBeNull();
    expect(languageLabel(' UND ')).toBeNull();
  });

  it('falls back to the code when the language is unknown', () => {
    expect(languageLabel('bih')).toBe('bih');
    expect(languageLabel('bh')).toBe('bh');
    expect(languageLabel('qaa')).toBe('qaa');
    expect(languageLabel('qaa-Latn-US')).toBe('qaa-Latn-US');
    expect(languageLabel('xyz123')).toBe('xyz123');
  });

  it('returns null for null, undefined, or empty code', () => {
    expect(languageLabel(null)).toBeNull();
    expect(languageLabel(undefined)).toBeNull();
    expect(languageLabel('')).toBeNull();
    expect(languageLabel('   ')).toBeNull();
  });
});

describe('audioLabels (#157)', () => {
  it('names each track by its language and codec', () => {
    expect(
      audioLabels([
        { index: 0, codec: 'aac', language: 'fre' },
        { index: 1, codec: 'aac', language: 'eng' },
      ]),
    ).toEqual(['Français (aac)', 'English (aac)']);
  });

  it('numbers the tracks whose language is undetermined or missing', () => {
    expect(
      audioLabels([
        { index: 0, codec: 'mp3', language: 'und' },
        { index: 1, codec: 'ac3', language: null },
      ]),
    ).toEqual(['Track 1 (mp3)', 'Track 2 (ac3)']);
  });

  it('adds the track number to identical labels only', () => {
    expect(
      audioLabels([
        { index: 0, codec: 'ac3', language: 'fre' },
        { index: 1, codec: 'ac3', language: 'fra' },
        { index: 2, codec: 'aac', language: 'eng' },
      ]),
    ).toEqual(['Français (ac3), track 1', 'Français (ac3), track 2', 'English (aac)']);
  });

  it('answers no label without a track', () => {
    expect(audioLabels([])).toEqual([]);
  });
});
