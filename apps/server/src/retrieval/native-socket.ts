import { createHmac, timingSafeEqual } from 'node:crypto';
import { lstat, realpath } from 'node:fs/promises';
import { createConnection } from 'node:net';
import { dirname } from 'node:path';

const REQUEST_DOMAIN = 'pctv-native-request-v1\n';
const RESPONSE_DOMAIN = 'pctv-native-response-v1\n';

/** Frame shared by every native socket: `!I` length, canonical JSON body, HMAC-SHA256. */
export function sealNativeRequest(key: Uint8Array, body: Buffer): Buffer {
  const prefix = Buffer.alloc(4);
  prefix.writeUInt32BE(body.length);
  const mac = createHmac('sha256', key).update(REQUEST_DOMAIN).update(body).digest();
  return Buffer.concat([prefix, body, mac]);
}

/** Authenticated, strictly UTF-8 JSON answer bound to its request id; anything else throws. */
export function openNativeResponse(key: Uint8Array, requestId: string, response: Buffer): unknown {
  const payload = response.subarray(0, -32);
  const expected = createHmac('sha256', key)
    .update(RESPONSE_DOMAIN + requestId + '\n')
    .update(payload)
    .digest();
  if (!timingSafeEqual(expected, response.subarray(-32)))
    throw new Error('Private native response unauthenticated');
  const text = payload.toString('utf8');
  if (!payload.equals(Buffer.from(text, 'utf8')))
    throw new Error('Private native response encoding');
  return JSON.parse(text);
}

/** The socket and its private directory belong to the service user, nobody else. */
export async function verifyNativeSocket(path: string): Promise<void> {
  const parent = dirname(path);
  const [directory, socket, canonical] = await Promise.all([
    lstat(parent),
    lstat(path),
    realpath(parent),
  ]);
  if (
    process.getuid?.() !== 1000 ||
    process.getgid?.() !== 1000 ||
    canonical !== parent ||
    !directory.isDirectory() ||
    directory.uid !== 1000 ||
    (directory.mode & 0o7777) !== 0o700 ||
    !socket.isSocket() ||
    socket.uid !== 1000 ||
    (socket.mode & 0o7777) !== 0o600
  )
    throw new Error('Private native socket unavailable');
}

/** One frame out, one bounded frame back; cancellation only before the frame is sent. */
export function exchangeNativeFrame(options: {
  readonly path: string;
  readonly frame: Buffer;
  readonly signal: AbortSignal;
  readonly timeoutMs: number;
  readonly maxResponse: number;
  readonly permit?: () => boolean;
}): Promise<Buffer> {
  const { path, frame, signal, timeoutMs, maxResponse, permit } = options;
  return new Promise((accept, reject) => {
    const socket = createConnection({ path, allowHalfOpen: true });
    const header = Buffer.alloc(4);
    let head = 0;
    let written = 0;
    let response: Buffer | undefined;
    let ended = false;
    let sent = false;
    let failed = false;
    const fail = () => {
      failed = true;
      socket.destroy();
    };
    const cancel = () => {
      if (!sent) fail();
    };
    const timer = setTimeout(fail, timeoutMs);
    signal.addEventListener('abort', cancel, { once: true });
    socket.once('connect', () => {
      try {
        if (signal.aborted || (permit && !permit())) {
          fail();
          return;
        }
      } catch {
        // log: n/a — `fail()` settles the pending request as failed
        fail();
        return;
      }
      sent = true;
      signal.removeEventListener('abort', cancel);
      socket.end(frame);
    });
    socket.on('data', (data: Buffer) => {
      let offset = 0;
      if (head < 4) {
        const count = Math.min(4 - head, data.length);
        data.copy(header, head, 0, count);
        head += count;
        offset = count;
        if (head === 4) {
          const length = header.readUInt32BE();
          if (length < 1 || length > maxResponse) {
            fail();
            return;
          }
          response = Buffer.alloc(length + 32);
        }
      }
      if (response) {
        if (written + data.length - offset > response.length) {
          fail();
          return;
        }
        data.copy(response, written, offset);
        written += data.length - offset;
      }
    });
    socket.on('error', fail);
    socket.once('end', () => {
      ended = true;
      socket.destroy();
    });
    socket.once('close', () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      if (failed || !ended || !response || written !== response.length)
        reject(new Error('Private native control unconfirmed'));
      else accept(response);
    });
  });
}
