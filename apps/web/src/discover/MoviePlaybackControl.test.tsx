import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';
import { MoviePlaybackControl } from './MoviePlaybackControl.js';
import { fakeMoviePlaybackApi } from '../playback/movie-playback-test-fixtures.js';

it('starts one sheet prefetch under StrictMode, enables verified Play and prepares on an early click', async () => {
  const api = fakeMoviePlaybackApi();
  api.start.mockResolvedValue({ state: 'waiting', fillRatio: 0.5, retryAtMs: Date.now() + 5000 });
  const view = render(
    <StrictMode>
      <MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />
    </StrictMode>,
  );
  await screen.findByRole('button', { name: 'Play' });
  expect(api.prepare).toHaveBeenCalledTimes(1);
  expect(api.start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Play' }));
  await screen.findByRole('dialog', { name: 'Preparing Film' });
  await waitFor(() => expect(api.start).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', { name: 'Close player' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(api.release).toHaveBeenCalled();
  view.unmount();
});

it('recreates a closed owner when the browser restores the page from its back-forward cache', async () => {
  const api = fakeMoviePlaybackApi();
  const view = render(<MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />);
  await screen.findByRole('button', { name: 'Play' });
  const first = api.prepare.mock.calls[0]?.[2];
  act(() => {
    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }));
  });
  await waitFor(() => expect(api.release).toHaveBeenCalled());
  act(() => {
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
  });
  await waitFor(() => expect(api.prepare).toHaveBeenCalledTimes(2));
  expect(api.prepare.mock.calls[1]?.[2]).not.toBe(first);
  expect(await screen.findByRole('button', { name: 'Play' })).toBeEnabled();
  view.unmount();
});

it('shows nothing when the server has no retrieval service (#605)', async () => {
  const api = fakeMoviePlaybackApi();
  api.prepare.mockResolvedValue({ state: 'not_configured', reason: null, retryAtMs: null });
  const view = render(<MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />);
  await waitFor(() => expect(view.container).toBeEmptyDOMElement());
  expect(api.readiness).not.toHaveBeenCalled();
  expect(api.start).not.toHaveBeenCalled();
  view.unmount();
});

it('says that retrieval is unavailable instead of showing progress (#579)', async () => {
  const api = fakeMoviePlaybackApi();
  api.prepare.mockResolvedValue({
    state: 'unavailable',
    reason: 'startup_refused',
    retryAtMs: null,
  });
  const view = render(<MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />);
  expect(await screen.findByText('Film retrieval is unavailable for now.')).toBeInTheDocument();
  expect(screen.queryByText(/Preparing playback/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Prepare playback' })).toBeDisabled();
  view.unmount();
});

it('keeps the early click while a healthy engine is only busy with the film', async () => {
  const api = fakeMoviePlaybackApi();
  api.prepare.mockResolvedValue({ state: 'unavailable', reason: null, retryAtMs: null });
  const view = render(<MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />);
  expect(await screen.findByText('Preparing playback: 0%.')).toBeInTheDocument();
  expect(screen.queryByText(/unavailable/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Prepare playback' })).toBeEnabled();
  view.unmount();
});

it('waits a moment for the first answer, then offers the early click (#605, REQ-49)', async () => {
  const api = fakeMoviePlaybackApi();
  api.prepare.mockReturnValue(new Promise(() => undefined));
  const view = render(<MoviePlaybackControl profileId="p1" tmdbId={603} title="Film" api={api} />);
  await waitFor(() => expect(api.prepare).toHaveBeenCalled());
  expect(view.container).toBeEmptyDOMElement();
  const button = await screen.findByRole('button', { name: 'Prepare playback' }, { timeout: 2000 });
  expect(button).toBeEnabled();
  expect(screen.getByText('Checking playback…')).toBeInTheDocument();
  view.unmount();
});
