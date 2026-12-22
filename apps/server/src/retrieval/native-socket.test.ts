import { createHmac } from 'node:crypto';
import { chmod, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import type { Socket } from 'node:net';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  exchangeNativeFrame,
  openNativeResponse,
  sealNativeRequest,
  verifyNativeSocket,
} from './native-socket.js';

const key = Buffer.from(Array.from({ length: 32 }, (_, i) => i));
const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
});

function respondTo(requestId: string, payload: Buffer): Buffer {
  const mac = createHmac('sha256', key)
    .update('pctv-native-response-v1\n' + requestId + '\n')
    .update(payload)
    .digest();
  return Buffer.concat([payload, mac]);
}

describe('sealNativeRequest', () => {
  it('frames a body as length, body and a domain-separated MAC', () => {
    const body = Buffer.from('{"a":1}');
    const frame = sealNativeRequest(key, body);
    expect(frame.readUInt32BE(0)).toBe(body.length);
    expect(frame.subarray(4, -32)).toEqual(body);
    expect(frame.subarray(-32)).toEqual(
      createHmac('sha256', key).update('pctv-native-request-v1\n').update(body).digest(),
    );
  });

  it('does not accept the same MAC under the response domain', () => {
    const body = Buffer.from('{"a":1}');
    const frame = sealNativeRequest(key, body);
    expect(() => openNativeResponse(key, '', frame.subarray(4))).toThrow('unauthenticated');
  });
});

describe('openNativeResponse', () => {
  it('returns the JSON of an authenticated body', () => {
    expect(openNativeResponse(key, 'id-1', respondTo('id-1', Buffer.from('{"ok":true}')))).toEqual({
      ok: true,
    });
  });

  it('refuses a body bound to another request id', () => {
    expect(() => openNativeResponse(key, 'id-2', respondTo('id-1', Buffer.from('{}')))).toThrow(
      'unauthenticated',
    );
  });

  it('refuses a body signed with another key', () => {
    expect(() =>
      openNativeResponse(Buffer.alloc(32, 9), 'id-1', respondTo('id-1', Buffer.from('{}'))),
    ).toThrow('unauthenticated');
  });

  it('refuses an authenticated body that is not valid UTF-8', () => {
    expect(() =>
      openNativeResponse(key, 'id-1', respondTo('id-1', Buffer.from([0xc3, 0x28]))),
    ).toThrow('encoding');
  });

  it('refuses an authenticated body that is not JSON', () => {
    expect(() => openNativeResponse(key, 'id-1', respondTo('id-1', Buffer.from('{')))).toThrow();
  });
});

describe('verifyNativeSocket', () => {
  async function listening(mode = 0o600) {
    const folder = await mkdtemp('/tmp/pctv-socket-');
    const path = join(folder, 'x.sock');
    const server = createServer();
    await new Promise<void>((ready, reject) => {
      server.once('error', reject);
      server.listen(path, ready);
    });
    await chmod(path, mode);
    cleanup.push(async () => {
      await new Promise<void>((ready) => server.close(() => ready()));
      await rm(folder, { recursive: true, force: true });
    });
    return { folder, path };
  }

  it('accepts a private socket in a private directory', async () => {
    const { path } = await listening();
    await expect(verifyNativeSocket(path)).resolves.toBeUndefined();
  });

  it.each([0o660, 0o644, 0o700])('refuses a socket of mode %o', async (mode) => {
    const { path } = await listening(mode);
    await expect(verifyNativeSocket(path)).rejects.toThrow('socket unavailable');
  });

  it('refuses a directory that others can read', async () => {
    const { folder, path } = await listening();
    await chmod(folder, 0o750);
    await expect(verifyNativeSocket(path)).rejects.toThrow('socket unavailable');
  });

  it('refuses a directory reached through a symbolic link', async () => {
    const { folder, path } = await listening();
    const link = join(await mkdtemp('/tmp/pctv-link-'), 'dir');
    await symlink(folder, link);
    cleanup.push(() => rm(join(link, '..'), { recursive: true, force: true }));
    await expect(verifyNativeSocket(join(link, 'x.sock'))).rejects.toThrow('socket unavailable');
    await expect(verifyNativeSocket(path)).resolves.toBeUndefined();
  });

  it('refuses a path that is a regular file, not a socket', async () => {
    const { folder } = await listening();
    await writeFile(join(folder, 'plain'), '', { mode: 0o600 });
    await expect(verifyNativeSocket(join(folder, 'plain'))).rejects.toThrow('socket unavailable');
  });

  it('fails for a path that does not exist', async () => {
    await expect(verifyNativeSocket('/tmp/pctv-absent-dir/x.sock')).rejects.toThrow();
  });
});

describe('exchangeNativeFrame', () => {
  async function serve(onFrame: (frame: Buffer, socket: Socket) => void) {
    const folder = await mkdtemp('/tmp/pctv-exchange-');
    const path = join(folder, 'x.sock');
    const connections = new Set<Socket>();
    const frames: Buffer[] = [];
    const server = createServer({ allowHalfOpen: true }, (socket) => {
      connections.add(socket);
      socket.on('error', () => undefined);
      socket.on('close', () => connections.delete(socket));
      const chunks: Buffer[] = [];
      socket.on('data', (part: Buffer) => chunks.push(part));
      socket.on('end', () => {
        frames.push(Buffer.concat(chunks));
        onFrame(Buffer.concat(chunks), socket);
      });
    });
    await new Promise<void>((ready, reject) => {
      server.once('error', reject);
      server.listen(path, ready);
    });
    cleanup.push(async () => {
      for (const connection of connections) connection.destroy();
      await new Promise<void>((ready) => server.close(() => ready()));
      await rm(folder, { recursive: true, force: true });
    });
    return { path, frames };
  }
  const answer = (payload: Buffer, socket: Socket) => {
    const header = Buffer.alloc(4);
    header.writeUInt32BE(payload.length);
    socket.end(Buffer.concat([header, payload, Buffer.alloc(32, 7)]));
  };
  const options = (
    path: string,
    extra: Partial<Parameters<typeof exchangeNativeFrame>[0]> = {},
  ) => ({
    path,
    frame: Buffer.from('frame'),
    signal: new AbortController().signal,
    timeoutMs: 1000,
    maxResponse: 1024,
    ...extra,
  });

  it('sends the frame once and returns the payload with its trailing MAC', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.from('hello'), socket));
    const response = await exchangeNativeFrame(options(h.path));
    expect(response.subarray(0, -32).toString()).toBe('hello');
    expect(response.subarray(-32)).toEqual(Buffer.alloc(32, 7));
    expect(h.frames).toEqual([Buffer.from('frame')]);
  });

  it('sends the frame when the permit stays granted', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.from('ok'), socket));
    await expect(
      exchangeNativeFrame(options(h.path, { permit: () => true })),
    ).resolves.toBeDefined();
    expect(h.frames).toHaveLength(1);
  });

  it('never sends the frame when the permit is withdrawn at connect time', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.from('ok'), socket));
    await expect(exchangeNativeFrame(options(h.path, { permit: () => false }))).rejects.toThrow(
      'unconfirmed',
    );
    expect(h.frames).toHaveLength(0);
  });

  it('never sends the frame when the permit check itself throws', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.from('ok'), socket));
    await expect(
      exchangeNativeFrame(
        options(h.path, {
          permit: () => {
            throw new Error('synthetic permit failure');
          },
        }),
      ),
    ).rejects.toThrow('unconfirmed');
    expect(h.frames).toHaveLength(0);
  });

  it('never sends the frame when the caller cancelled before the connection opened', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.from('ok'), socket));
    const abort = new AbortController();
    const pending = exchangeNativeFrame(options(h.path, { signal: abort.signal }));
    abort.abort();
    await expect(pending).rejects.toThrow('unconfirmed');
    expect(h.frames).toHaveLength(0);
  });

  it('accepts an answer that arrives in several small pieces, even inside the length prefix', async () => {
    const h = await serve((_frame, socket) => {
      const header = Buffer.alloc(4);
      header.writeUInt32BE(5);
      const whole = Buffer.concat([header, Buffer.from('hello'), Buffer.alloc(32, 7)]);
      let offset = 0;
      const timer = setInterval(() => {
        if (offset >= whole.length) {
          clearInterval(timer);
          socket.end();
          return;
        }
        socket.write(whole.subarray(offset, offset + 3));
        offset += 3;
      }, 2);
    });
    const response = await exchangeNativeFrame(options(h.path));
    expect(response.subarray(0, -32).toString()).toBe('hello');
  });

  it('refuses a payload above the caller budget', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.alloc(100), socket));
    await expect(exchangeNativeFrame(options(h.path, { maxResponse: 99 }))).rejects.toThrow(
      'unconfirmed',
    );
  });

  it('accepts a payload exactly at the caller budget', async () => {
    const h = await serve((_frame, socket) => answer(Buffer.alloc(100), socket));
    await expect(exchangeNativeFrame(options(h.path, { maxResponse: 100 }))).resolves.toHaveLength(
      132,
    );
  });

  it('refuses an answer that is longer than it declared', async () => {
    const h = await serve((_frame, socket) => {
      const header = Buffer.alloc(4);
      header.writeUInt32BE(3);
      socket.end(Buffer.concat([header, Buffer.alloc(3 + 32 + 1)]));
    });
    await expect(exchangeNativeFrame(options(h.path))).rejects.toThrow('unconfirmed');
  });

  it('refuses a connection that closes without an answer', async () => {
    const h = await serve((_frame, socket) => socket.end());
    await expect(exchangeNativeFrame(options(h.path))).rejects.toThrow('unconfirmed');
  });

  it('fails when nothing listens on the path', async () => {
    await expect(exchangeNativeFrame(options('/tmp/pctv-absent-dir/x.sock'))).rejects.toThrow(
      'unconfirmed',
    );
  });
});
