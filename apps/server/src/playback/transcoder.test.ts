import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import type { Writable } from 'node:stream';
import { describe, expect, it, vi } from 'vitest';
import { createTranscoder } from './transcoder.js';
import type { Spawn } from './transcoder.js';

/** A child process double: an emitter with a stderr stream and a recorded `kill`. */
class FakeChild extends EventEmitter {
  readonly stdin = new PassThrough();
  readonly stderr = new PassThrough();
  readonly kill = vi.fn<(signal: string) => boolean>(() => true);
}

function fakeSpawn(child: FakeChild) {
  const spawn = vi.fn(() => child);
  return { spawn, asSpawn: spawn as unknown as Spawn };
}

describe('createTranscoder', () => {
  it('keeps verified resource drain pending until both source and child close', async () => {
    const child = new FakeChild();
    const { spawn, asSpawn } = fakeSpawn(child);
    let release: () => void = () => undefined;
    let signal: AbortSignal | undefined;
    const input = vi.fn(async (_destination: Writable, cancellation: AbortSignal) => {
      signal = cancellation;
      await new Promise<void>((resolve) => {
        release = resolve;
      });
    });
    const onExit = vi.fn();
    const handle = createTranscoder('ffmpeg', asSpawn)(['-i', 'pipe:0'], onExit, input);
    expect(spawn).toHaveBeenCalledWith('ffmpeg', ['-i', 'pipe:0'], {
      stdio: ['pipe', 'ignore', 'pipe'],
    });
    let settled = false;
    const drained = handle.settled?.then(() => {
      settled = true;
    });
    handle.kill();
    expect(signal?.aborted).toBe(true);
    child.emit('exit', null);
    child.emit('close', null);
    await Promise.resolve();
    expect(settled).toBe(false);
    release();
    await drained;
    expect(settled).toBe(true);
    expect(onExit).toHaveBeenCalledTimes(1);
  });

  it('kills a failed verified feeder and never reports successful EOF', async () => {
    const child = new FakeChild();
    const onExit = vi.fn();
    const handle = createTranscoder('ffmpeg', fakeSpawn(child).asSpawn)([], onExit, async () => {
      throw new Error('PRIVATE path');
    });
    await Promise.resolve();
    expect(child.kill).toHaveBeenCalledWith('SIGKILL');
    expect(onExit).not.toHaveBeenCalled();
    child.emit('exit', 0);
    child.emit('close', 0);
    await handle.settled;
    expect(onExit).toHaveBeenCalledWith(null, 'Verified input unavailable');
  });

  it('does not accept decoder success before its verified feeder completes', async () => {
    const child = new FakeChild();
    const onExit = vi.fn();
    let release: () => void = () => undefined;
    const handle = createTranscoder('ffmpeg', fakeSpawn(child).asSpawn)(
      [],
      onExit,
      async () =>
        new Promise<void>((resolve) => {
          release = resolve;
        }),
    );
    child.emit('exit', 0);
    child.emit('close', 0);
    expect(onExit).not.toHaveBeenCalled();
    release();
    await handle.settled;
    expect(onExit).toHaveBeenCalledWith(null, 'Verified input unavailable');
  });

  it('accepts verified EOF while its descriptor cleanup is still draining', async () => {
    const child = new FakeChild();
    const onExit = vi.fn();
    let release: () => void = () => undefined;
    let ended: () => void = () => undefined;
    const cleanup = new Promise<void>((resolve) => {
      release = resolve;
    });
    const eof = new Promise<void>((resolve) => {
      ended = resolve;
    });
    let cancellation: AbortSignal | undefined;
    const handle = createTranscoder('ffmpeg', fakeSpawn(child).asSpawn)(
      [],
      onExit,
      async (destination, signal) => {
        cancellation = signal;
        await new Promise<void>((resolve) => {
          destination.end(() => {
            ended();
            resolve();
          });
        });
        await cleanup;
      },
    );
    await eof;
    expect(child.stdin.writableFinished).toBe(true);
    child.emit('exit', 0);
    child.emit('close', 0);
    expect(cancellation?.aborted).toBe(false);
    expect(onExit).not.toHaveBeenCalled();
    release();
    await handle.settled;
    expect(onExit).toHaveBeenCalledWith(0, '');
  });
  it('spawns the binary with the arguments, no shell, stdout ignored', () => {
    const child = new FakeChild();
    const { spawn, asSpawn } = fakeSpawn(child);

    createTranscoder('/usr/bin/ffmpeg', asSpawn)(['-i', 'a.mkv'], vi.fn());

    expect(spawn).toHaveBeenCalledWith('/usr/bin/ffmpeg', ['-i', 'a.mkv'], {
      stdio: ['ignore', 'ignore', 'pipe'],
    });
  });

  it('reports the exit code and the stderr tail once', () => {
    const child = new FakeChild();
    const onExit = vi.fn();
    createTranscoder('ffmpeg', fakeSpawn(child).asSpawn)([], onExit);

    child.stderr.emit('data', Buffer.from('x'.repeat(3000)));
    child.stderr.emit('data', Buffer.from('Invalid data'));
    child.emit('exit', 1);
    child.emit('exit', 1);

    expect(onExit).toHaveBeenCalledTimes(1);
    const [code, tail] = onExit.mock.calls[0] as [number, string];
    expect(code).toBe(1);
    expect(tail).toHaveLength(2048);
    expect(tail.endsWith('Invalid data')).toBe(true);
  });

  it('reports a spawn error (missing binary) as an exit without code', () => {
    const child = new FakeChild();
    const onExit = vi.fn();
    createTranscoder('nope', fakeSpawn(child).asSpawn)([], onExit);

    child.emit('error', new Error('spawn nope ENOENT'));

    expect(onExit).toHaveBeenCalledWith(null, 'spawn nope ENOENT');
  });

  it('kills with SIGKILL while running, and not after exit', () => {
    const child = new FakeChild();
    const handle = createTranscoder('ffmpeg', fakeSpawn(child).asSpawn)([], vi.fn());

    handle.kill();
    child.emit('exit', null);
    handle.kill();

    expect(child.kill).toHaveBeenCalledTimes(1);
    expect(child.kill).toHaveBeenCalledWith('SIGKILL');
  });
});
