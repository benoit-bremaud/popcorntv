import { useEffect, useId, useRef, useState } from 'react';
import { normaliseTitleLink } from '@popcorntv/shared';
import type { DiscoverKind, TitleLink as Link } from '@popcorntv/shared';
import { loadTitleLink, saveTitleLink } from '../api.js';

/** The title-link calls (UC30); injected by tests. */
export interface TitleLinkApi {
  readonly load: typeof loadTitleLink;
  readonly save: typeof saveTitleLink;
}

const titleLinkApi: TitleLinkApi = { load: loadTitleLink, save: saveTitleLink };

type Props = {
  readonly kind: DiscoverKind;
  readonly tmdbId: number;
  readonly api?: TitleLinkApi;
};

/**
 * UC30 block: the owner's own link of a title, opened in a new tab; an owner may set, edit or
 * remove it (spec title-link R6). PopCornTV never fetches the link (R5).
 */
export function TitleLink({ kind, tmdbId, api = titleLinkApi }: Props): React.JSX.Element | null {
  const [link, setLink] = useState<Link | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<'invalid' | 'failed' | null>(null);
  const [busy, setBusy] = useState(false);
  const fieldId = useId();
  const field = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  /** Set by the owner's own action only: a title that loads never takes the focus (#303). */
  const moveFocus = useRef(false);
  const editing = draft !== null;

  // Opening or closing the form removes the focused button: the focus follows the change.
  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    (editing ? field : opener).current?.focus();
  }, [editing]);

  function edit(value: string | null): void {
    moveFocus.current = true;
    setDraft(value);
  }

  useEffect(() => {
    let live = true;
    setLink(null);
    setDraft(null);
    // A failure shows nothing: the rest of the sheet is unaffected (R6).
    api.load(kind, tmdbId).then(
      (answer) => live && setLink(answer),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [kind, tmdbId, api]);

  async function save(url: string | null): Promise<void> {
    setBusy(true);
    const ok = await api.save(kind, tmdbId, url);
    setBusy(false);
    setError(ok ? null : 'failed');
    if (!ok || link === null) {
      // The disabled button lost the focus while the call ran.
      field.current?.focus();
      return;
    }
    setLink({ ...link, url });
    edit(null);
  }

  function submit(event: React.SyntheticEvent<HTMLFormElement, SubmitEvent>): void {
    event.preventDefault();
    const url = normaliseTitleLink(draft ?? '');
    if (url === null) {
      setError('invalid');
      field.current?.focus();
      return;
    }
    void save(url);
  }

  if (link === null) return null;
  // Defence in depth: only a link the shared rule accepts becomes an href (R4).
  const href = link.url === null ? null : normaliseTitleLink(link.url);
  if (href === null && !link.editable) return null;

  return (
    <div className="title-link">
      {href !== null && (
        <a className="button" href={href} target="_blank" rel="noopener noreferrer">
          Open my link
        </a>
      )}
      {link.editable && draft === null && (
        <button
          ref={opener}
          type="button"
          className="chip"
          onClick={() => {
            setError(null);
            edit(link.url ?? '');
          }}
        >
          {link.url === null ? '+ Add my link' : 'Edit link'}
        </button>
      )}
      {link.editable && draft !== null && (
        <form className="title-link__form" noValidate onSubmit={submit}>
          <label className="visually-hidden" htmlFor={fieldId}>
            My link
          </label>
          <input
            ref={field}
            id={fieldId}
            name="title-link"
            autoComplete="off"
            className="input"
            type="url"
            inputMode="url"
            placeholder="https://"
            value={draft}
            aria-invalid={error === 'invalid'}
            onChange={(event) => setDraft(event.target.value)}
          />
          <button type="submit" className="button" disabled={busy}>
            Save
          </button>
          {link.url !== null && (
            <button type="button" className="chip" disabled={busy} onClick={() => void save(null)}>
              Remove
            </button>
          )}
          <button type="button" className="chip" onClick={() => edit(null)}>
            Cancel
          </button>
          {error !== null && (
            <p className="muted" role="alert">
              {error === 'invalid'
                ? 'Enter an http(s) link.'
                : 'Could not save the link. Try again.'}
            </p>
          )}
        </form>
      )}
    </div>
  );
}
