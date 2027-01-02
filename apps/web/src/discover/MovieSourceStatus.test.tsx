import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { SourceSearchStatus } from '@popcorntv/shared';
import type { DiscoverApi } from './discover-api.js';
import { MovieSourceStatus } from './MovieSourceStatus.js';

it('searches on open without requiring a wish and never presents a playable button', async () => {
  const search = vi.fn<DiscoverApi['sources']>(async () => ({
    state: 'sources_found',
    candidateCount: 3,
    retryAtMs: 1000,
  }));
  render(<MovieSourceStatus profileId="p1" tmdbId={603} search={search} />);
  expect(
    await screen.findByText('Sources found. Playback readiness is checked separately.'),
  ).toBeInTheDocument();
  expect(search).toHaveBeenCalledExactlyOnceWith('p1', 603);
  expect(screen.queryByRole('button', { name: /play/i })).not.toBeInTheDocument();
});

it('recovers a foreign searching lease and an expired idle result through explicit recheck', async () => {
  const search = vi
    .fn<DiscoverApi['sources']>()
    .mockResolvedValueOnce({ state: 'searching', candidateCount: 0, retryAtMs: 1000 })
    .mockResolvedValueOnce({ state: 'idle', candidateCount: 0, retryAtMs: null })
    .mockResolvedValueOnce({ state: 'sources_found', candidateCount: 1, retryAtMs: 2000 });
  render(<MovieSourceStatus profileId="p1" tmdbId={603} search={search} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Check sources again' }));
  expect(await screen.findByText('Source search is waiting.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Check sources again' }));
  expect(
    await screen.findByText('Sources found. Playback readiness is checked separately.'),
  ).toBeInTheDocument();
  expect(search).toHaveBeenCalledTimes(3);
});

it('retries a failed search explicitly and ignores stale results after a title change', async () => {
  let finish: ((value: SourceSearchStatus) => void) | undefined;
  const search = vi
    .fn<DiscoverApi['sources']>()
    .mockRejectedValueOnce(new Error('offline'))
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    )
    .mockResolvedValue({ state: 'not_configured', candidateCount: 0, retryAtMs: null });
  const view = render(<MovieSourceStatus profileId="p1" tmdbId={603} search={search} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Check sources again' }));
  await waitFor(() => expect(search).toHaveBeenCalledTimes(2));
  view.rerender(<MovieSourceStatus profileId="p2" tmdbId={604} search={search} />);
  expect(await screen.findByText('This film cannot be played here.')).toBeInTheDocument();
  await act(async () => finish?.({ state: 'sources_found', candidateCount: 1, retryAtMs: 1000 }));
  expect(screen.getByRole('status')).toHaveTextContent('This film cannot be played here.');
});

it.each(['idle', 'searching', 'inconclusive', 'busy', 'stopped'] as const)(
  'offers an explicit retry for %s without polling sources',
  async (state) => {
    const search = vi.fn<DiscoverApi['sources']>(async () => ({
      state,
      candidateCount: 0,
      retryAtMs: 1000,
    }));
    render(<MovieSourceStatus profileId="p1" tmdbId={603} search={search} />);
    expect(await screen.findByRole('button', { name: 'Check sources again' })).toBeInTheDocument();
    expect(search).toHaveBeenCalledTimes(1);
  },
);

it('tells an owner that the server has no retrieval service (#605)', async () => {
  const search = vi.fn<DiscoverApi['sources']>(async () => ({
    state: 'not_configured',
    candidateCount: 0,
    retryAtMs: null,
  }));
  render(<MovieSourceStatus profileId="p1" tmdbId={603} search={search} owner />);

  expect(
    await screen.findByText('Film retrieval is not configured on this server.'),
  ).toBeInTheDocument();
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
});
