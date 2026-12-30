import { afterEach, describe, expect, it, vi } from 'vitest';
import { attachHls } from './hls-source.js';
import type { HlsStream } from './hls-source.js';

type Handler = (event: string, data: unknown) => void;

const STREAM: HlsStream = { url: '/p.m3u8', startSec: 30, offsetSec: 28.3, durationSec: 90 };

/** hls.js is the third-party boundary: replaced by a recording double. */
const hlsState = vi.hoisted(() => ({
  supported: true,
  instances: [] as {
    loadSource: ReturnType<typeof vi.fn>;
    attachMedia: ReturnType<typeof vi.fn>;
    destroy: ReturnType<typeof vi.fn>;
    stopLoad: ReturnType<typeof vi.fn>;
    config: unknown;
    emit: Handler;
  }[],
}));

vi.mock('hls.js', () => {
  class FakeHls {
    static readonly Events = {
      ERROR: 'hlsError',
      LEVEL_UPDATED: 'hlsLevelUpdated',
      FRAG_BUFFERED: 'hlsFragBuffered',
    };
    static readonly ErrorDetails = { BUFFER_SEEK_OVER_HOLE: 'bufferSeekOverHole' };
    static isSupported(): boolean {
      return hlsState.supported;
    }
    readonly loadSource = vi.fn();
    readonly attachMedia = vi.fn();
    readonly destroy = vi.fn();
    readonly stopLoad = vi.fn();
    private readonly handlers = new Map<string, Handler>();
    constructor(readonly config: unknown) {
      hlsState.instances.push(this);
    }
    on(event: string, handler: Handler): void {
      this.handlers.set(event, handler);
    }
    emit(event: string, data: unknown): void {
      this.handlers.get(event)?.(event, data);
    }
  }
  return { default: FakeHls };
});

function handlers(some: Partial<Parameters<typeof attachHls>[2]> = {}) {
  return { onFatal: vi.fn(), onJump: vi.fn(), ...some };
}

function video(nativeHls: boolean): HTMLVideoElement {
  const element = document.createElement('video');
  element.canPlayType = () => (nativeHls ? 'maybe' : '');
  return element;
}

afterEach(() => {
  hlsState.instances.length = 0;
  hlsState.supported = true;
});

describe('attachHls', () => {
  it('falls back to native HLS without MSE (iOS Safari)', async () => {
    hlsState.supported = false;
    const element = video(true);

    const { detach } = await attachHls(element, STREAM, handlers());

    expect(element.getAttribute('src')).toBe('/p.m3u8');
    expect(hlsState.instances).toHaveLength(0);
    detach();
    expect(element.hasAttribute('src')).toBe(false);
  });

  it('has nothing to hold in native HLS, nor when nothing can play', async () => {
    hlsState.supported = false;
    for (const element of [video(true), video(false)]) {
      const source = await attachHls(element, STREAM, handlers());
      expect(() => source.hold()).not.toThrow();
      expect(() => source.detach()).not.toThrow();
    }
  });

  it('starts native HLS at the asked place, until detached', async () => {
    hlsState.supported = false;
    const element = video(true);

    const { detach } = await attachHls(element, STREAM, handlers());
    element.dispatchEvent(new Event('loadedmetadata'));
    expect(element.currentTime).toBe(30);

    detach();
    element.currentTime = 5;
    element.dispatchEvent(new Event('loadedmetadata'));
    expect(element.currentTime).toBe(5);
  });

  it('does not seek native HLS that starts at 0', async () => {
    hlsState.supported = false;
    const element = video(true);
    element.currentTime = 5;

    await attachHls(element, { ...STREAM, startSec: 0 }, handlers());
    element.dispatchEvent(new Event('loadedmetadata'));

    expect(element.currentTime).toBe(5);
  });

  it('reports a native playback error as fatal, until detached', async () => {
    hlsState.supported = false;
    const element = video(true);
    const onFatal = vi.fn();

    const { detach } = await attachHls(element, STREAM, handlers({ onFatal }));
    element.dispatchEvent(new Event('error'));
    detach();
    element.dispatchEvent(new Event('error'));

    expect(onFatal).toHaveBeenCalledOnce();
  });

  it('tells when the native playlist is closed, until detached (#649)', async () => {
    hlsState.supported = false;
    const element = video(true);
    const onComplete = vi.fn();
    const { detach } = await attachHls(element, STREAM, handlers({ onComplete }));
    const lasts = (duration: number): void => {
      Object.defineProperty(element, 'duration', { configurable: true, value: duration });
      element.dispatchEvent(new Event('durationchange'));
    };

    lasts(Infinity);
    expect(onComplete).not.toHaveBeenCalled();
    lasts(90);
    expect(onComplete).toHaveBeenCalledOnce();
    detach();
    lasts(91);
    expect(onComplete).toHaveBeenCalledOnce();
  });

  it('tells when the hls.js playlist is closed (#649)', async () => {
    const onComplete = vi.fn();
    await attachHls(video(false), STREAM, handlers({ onComplete }));
    const [hls] = hlsState.instances;

    hls?.emit('hlsLevelUpdated', { details: { live: true, edge: 40 } });
    expect(onComplete).not.toHaveBeenCalled();
    hls?.emit('hlsLevelUpdated', { details: { live: false, edge: 90 } });

    expect(onComplete).toHaveBeenCalledOnce();
  });

  it('prefers hls.js when MSE exists, even if native HLS is claimed', async () => {
    const element = video(true);

    const { detach } = await attachHls(element, STREAM, handlers());

    const [hls] = hlsState.instances;
    expect(hls?.loadSource).toHaveBeenCalledWith('/p.m3u8');
    expect(hls?.config).toEqual({ startPosition: 30 });
    expect(hls?.attachMedia).toHaveBeenCalledWith({
      media: element,
      overrides: { duration: 90 },
    });
    expect(element.hasAttribute('src')).toBe(false);
    detach();
    expect(hls?.destroy).toHaveBeenCalledOnce();
  });

  it('reports fatal errors only', async () => {
    const onFatal = vi.fn();
    await attachHls(video(false), STREAM, handlers({ onFatal }));
    const [hls] = hlsState.instances;

    hls?.emit('hlsError', { fatal: false });
    hls?.emit('hlsError', { fatal: true });

    expect(onFatal).toHaveBeenCalledOnce();
  });

  it('fails at once when neither native HLS nor MSE is available', async () => {
    hlsState.supported = false;
    const onFatal = vi.fn();

    await attachHls(video(false), STREAM, handlers({ onFatal }));

    expect(onFatal).toHaveBeenCalledOnce();
    expect(hlsState.instances).toHaveLength(0);
  });

  it('leaves the length to hls.js when it is unknown', async () => {
    const element = video(false);

    await attachHls(element, { ...STREAM, durationSec: null }, handlers());

    expect(hlsState.instances[0]?.attachMedia).toHaveBeenCalledWith(element);
  });
});

describe('attachHls jumps', () => {
  async function attached() {
    const element = video(false);
    const onJump = vi.fn();
    const source = await attachHls(element, STREAM, handlers({ onJump }));
    const [hls] = hlsState.instances;
    const move = (toSec: number): void => {
      element.currentTime = toSec;
      element.dispatchEvent(new Event('seeking'));
    };
    const written = (edge: number, live = true): void =>
      hls?.emit('hlsLevelUpdated', { details: { live, edge } });
    /** A first or later segment is ready: `fromSec` is where the first picture is. */
    const buffered = (fromSec?: number): void => {
      const ranges = { length: fromSec === undefined ? 0 : 1, start: () => fromSec };
      Object.defineProperty(element, 'buffered', { configurable: true, value: ranges });
      hls?.emit('hlsFragBuffered', {});
    };
    return { buffered, element, hls, move, onJump, source, written };
  }

  it.each([
    ['inside', 35],
    ['at the end of', 40],
    ['just after the end of', 40.4],
    ['at the start of', 28.3],
    ['on the rounded keyframe of', 28],
  ])('plays a move %s the converted part in the same session', async (_case, toSec) => {
    const { move, onJump, written } = await attached();
    written(40);

    move(toSec);

    expect(onJump).not.toHaveBeenCalled();
  });

  it.each([
    ['past', 41],
    ['before', 27],
  ])('reports a move %s the converted part', async (_case, toSec) => {
    const { move, onJump, written } = await attached();
    written(40);

    move(toSec);

    expect(onJump).toHaveBeenCalledExactlyOnceWith(toSec);
  });

  it('follows the converted part as it grows', async () => {
    const { move, onJump, written } = await attached();
    written(40);
    written(46);

    move(45);

    expect(onJump).not.toHaveBeenCalled();
  });

  it('plays any later place once the film is converted to its end', async () => {
    const { move, onJump, written } = await attached();
    written(89.9, false);

    move(90);
    expect(onJump).not.toHaveBeenCalled();
    move(10);
    expect(onJump).toHaveBeenCalledExactlyOnceWith(10);
  });

  it('reports nothing before the first playlist', async () => {
    const { move, onJump } = await attached();

    move(80);

    expect(onJump).not.toHaveBeenCalled();
  });

  it('goes to the first picture when it comes just after the asked start', async () => {
    const { buffered, element } = await attached();
    element.currentTime = 30;

    buffered();
    expect(element.currentTime).toBe(30);
    buffered(30.456);
    expect(element.currentTime).toBeCloseTo(30.466, 6);

    element.currentTime = 29;
    buffered(30.456);
    expect(element.currentTime).toBe(29);
  });

  it('goes to the first picture again when the viewer moves just before it', async () => {
    const { buffered, element, move, onJump, written } = await attached();
    written(40);
    buffered(28.7);

    move(28.4);

    expect(element.currentTime).toBeCloseTo(28.71, 6);
    expect(onJump).not.toHaveBeenCalled();
  });

  it('keeps earlier places reachable when a later segment is loaded first (start on a keyframe)', async () => {
    const { buffered, element, move, onJump, written } = await attached();
    written(50);
    element.currentTime = 30;

    buffered(30.3);
    expect(element.currentTime).toBeCloseTo(30.31, 6);
    buffered(36);
    move(29.5);
    expect(element.currentTime).toBe(29.5);

    move(28.4);
    buffered(28.7);
    expect(element.currentTime).toBeCloseTo(28.71, 6);
    expect(onJump).not.toHaveBeenCalled();
  });

  it('moves once when the browser truncates the position it is given (Chromium)', async () => {
    const { buffered, element, onJump, written } = await attached();
    written(40);
    let at = 28.4;
    let moves = 0;
    Object.defineProperty(element, 'currentTime', {
      get: () => at,
      set: (toSec: number) => {
        at = toSec - 0.000001;
        moves += 1;
        if (moves < 10) element.dispatchEvent(new Event('seeking'));
      },
    });

    buffered(28.7);

    expect(moves).toBe(1);
    expect(at).toBeGreaterThan(28.7);
    expect(onJump).not.toHaveBeenCalled();
  });

  it('stays at the asked start when the converted part begins before it', async () => {
    const { buffered, element } = await attached();
    element.currentTime = 30;

    buffered(28.3);

    expect(element.currentTime).toBe(30);
  });

  it('moves nothing while held', async () => {
    const { buffered, element, source } = await attached();
    element.currentTime = 12;
    source.hold();

    buffered(30.456);

    expect(element.currentTime).toBe(12);
  });

  it('stops loading when held, and reports every move', async () => {
    const { hls, move, onJump, source, written } = await attached();
    written(40);

    source.hold();
    move(35);

    expect(hls?.stopLoad).toHaveBeenCalledOnce();
    expect(onJump).toHaveBeenCalledExactlyOnceWith(35);
  });

  it('ignores the one move hls.js makes to skip a hole while held', async () => {
    const { hls, move, onJump, source, written } = await attached();
    written(40);
    source.hold();

    hls?.emit('hlsError', { fatal: false, details: 'bufferSeekOverHole' });
    move(28.4);
    expect(onJump).not.toHaveBeenCalled();
    move(12);
    expect(onJump).toHaveBeenCalledExactlyOnceWith(12);
  });

  it('reports a move that follows a skipped hole of normal playback', async () => {
    const { hls, move, onJump, written } = await attached();
    written(40);

    hls?.emit('hlsError', { fatal: false, details: 'bufferSeekOverHole' });
    move(80);

    expect(onJump).toHaveBeenCalledOnce();
  });

  it('reports nothing once detached', async () => {
    const { move, onJump, source, written } = await attached();
    written(40);

    source.detach();
    move(80);

    expect(onJump).not.toHaveBeenCalled();
  });
});
