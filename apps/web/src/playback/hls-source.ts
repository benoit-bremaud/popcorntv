const NATIVE_HLS = 'application/vnd.apple.mpegurl';

/** What the player knows of an HLS session (spec hls-transcode §2.4). */
export interface HlsStream {
  readonly url: string;
  /** First position to play, in the film's time. */
  readonly startSec: number;
  /** Where the converted part starts, in the film's time. */
  readonly offsetSec: number;
  /** Length of the film; unknown, the bar shows what is converted so far. */
  readonly durationSec: number | null;
}

export interface HlsHandlers {
  /** Playback cannot go on. */
  readonly onFatal: () => void;
  /** The viewer moved outside the converted part or, on a held source, anywhere. */
  readonly onJump: (toSec: number) => void;
  /** The whole film is converted: the playlist is closed. May be called again. */
  readonly onComplete?: () => void;
}

/** An attached stream. */
export interface HlsSource {
  /** Stops loading while a jump is prepared; the picture and the bar stay. */
  readonly hold: () => void;
  readonly detach: () => void;
}

/** Playlist times and real pictures differ by a fraction: a move that close to an edge is inside. */
const EDGE_TOLERANCE_SEC = 0.5;
/** Chromium truncates the position it is given: exactly on the first picture lands just before it. */
const FIRST_PICTURE_MARGIN_SEC = 0.01;
/** Longest empty start of a session; measured: 0.46 s. */
const FIRST_PICTURE_MAX_SEC = 1;

/**
 * Plays an HLS playlist in `video` (ADR-0006 §5, ADR-0055): through hls.js wherever Media
 * Source Extensions exist, loaded on demand so the catalog bundle stays small; natively only
 * otherwise (iOS before 17.1), without `onJump`. Recent Chromium answers `maybe` for native
 * HLS without being able to play it, so hls.js comes first.
 */
export async function attachHls(
  video: HTMLVideoElement,
  stream: HlsStream,
  { onFatal, onJump, onComplete }: HlsHandlers,
): Promise<HlsSource> {
  const { default: Hls } = await import('hls.js');
  if (Hls.isSupported()) {
    const hls = new Hls({ startPosition: stream.startSec });
    /** End of the converted part; null until the first playlist is read. */
    let endSec: number | null = null;
    let held = false;
    /** hls.js is about to move the position itself, to skip a hole. */
    let ownMove = false;
    hls.on(Hls.Events.LEVEL_UPDATED, (_event, { details }) => {
      endSec = details.live ? details.edge : Infinity;
      if (!details.live) onComplete?.();
    });
    hls.on(Hls.Events.ERROR, (_event, data) => {
      if (held && data.details === Hls.ErrorDetails.BUFFER_SEEK_OVER_HOLE) ownMove = true;
      if (data.fatal) onFatal();
    });
    // FFmpeg may leave a fraction of a second empty before the first picture (copied sound,
    // converted video). hls.js skips it in a playing film only, and this one waits for a picture.
    let placed = false;
    /** First picture of the session, once its first segment is loaded. */
    let firstSec: number | null = null;
    const toPicture = (atSec: number): void => {
      if (video.currentTime < atSec) video.currentTime = atSec + FIRST_PICTURE_MARGIN_SEC;
    };
    hls.on(Hls.Events.FRAG_BUFFERED, () => {
      if (firstSec !== null || held || video.buffered.length === 0) return;
      const loadedSec = video.buffered.start(0);
      // A start on a keyframe loads the second segment first: earlier places stay reachable.
      if (loadedSec <= stream.offsetSec + FIRST_PICTURE_MAX_SEC) firstSec = loadedSec;
      else if (placed) return;
      placed = true;
      toPicture(loadedSec);
    });
    const onSeeking = (): void => {
      if (ownMove) {
        ownMove = false;
        return;
      }
      const toSec = video.currentTime;
      const inside =
        endSec === null ||
        (toSec >= stream.offsetSec - EDGE_TOLERANCE_SEC && toSec <= endSec + EDGE_TOLERANCE_SEC);
      if (held || !inside) onJump(toSec);
      else if (firstSec !== null) toPicture(firstSec);
    };
    video.addEventListener('seeking', onSeeking);
    hls.loadSource(stream.url);
    hls.attachMedia(
      stream.durationSec === null
        ? video
        : { media: video, overrides: { duration: stream.durationSec } },
    );
    return {
      hold: () => {
        held = true;
        hls.stopLoad();
      },
      detach: () => {
        video.removeEventListener('seeking', onSeeking);
        hls.destroy();
      },
    };
  }
  if (video.canPlayType(NATIVE_HLS) !== '') {
    // Native playback reports failures on the element itself, not through hls.js.
    video.addEventListener('error', onFatal);
    const seekToStart = (): void => {
      if (stream.startSec > 0) video.currentTime = stream.startSec;
    };
    video.addEventListener('loadedmetadata', seekToStart);
    // Natively, a playlist still growing has an infinite length.
    const checkComplete = (): void => {
      if (Number.isFinite(video.duration)) onComplete?.();
    };
    video.addEventListener('durationchange', checkComplete);
    video.src = stream.url;
    return {
      hold: () => undefined,
      detach: () => {
        video.removeEventListener('error', onFatal);
        video.removeEventListener('loadedmetadata', seekToStart);
        video.removeEventListener('durationchange', checkComplete);
        video.removeAttribute('src');
      },
    };
  }
  onFatal();
  return { hold: () => undefined, detach: () => undefined };
}
