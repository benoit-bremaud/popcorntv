import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { Profile } from '@popcorntv/shared';
import type { ProfileResult } from '../api.js';
import { ManageProfiles } from './ManageProfiles.js';
import type { ProfileApi } from './ManageProfiles.js';

const me: Profile = { id: 'default', name: 'Me', avatar: 'red' };

function setup(api: Partial<ProfileApi> = {}) {
  const ok = async (): Promise<ProfileResult> => ({ ok: true, profile: me });
  const full: ProfileApi = {
    create: vi.fn(ok),
    update: vi.fn(ok),
    remove: vi.fn(async () => ({ ok: true }) as const),
    ...api,
  };
  const onChanged = vi.fn();
  const onDone = vi.fn();
  render(<ManageProfiles profiles={[me]} onChanged={onChanged} onDone={onDone} api={full} />);
  return { user: userEvent.setup(), api: full, onChanged, onDone };
}

describe('ManageProfiles', () => {
  it('opts the profile name out of the browser identity autofill (#168)', () => {
    setup();

    const name = screen.getByRole('textbox', { name: 'Add a profile: name' });

    expect(name).toHaveAttribute('autocomplete', 'off');
    expect(name).toHaveAttribute('name', 'profile-name');
  });

  it('adds a profile with a trimmed name and the chosen colour, then clears the form', async () => {
    const { user, api, onChanged } = setup();
    const name = screen.getByRole('textbox', { name: 'Add a profile: name' });

    await user.type(name, '  Kid ');
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Add a profile: colour' }),
      'teal',
    );
    await user.click(screen.getByRole('button', { name: 'Add' }));

    expect(api.create).toHaveBeenCalledWith({ name: 'Kid', avatar: 'teal' });
    expect(onChanged).toHaveBeenCalledOnce();
    expect(name).toHaveValue('');
  });

  it('renames a profile', async () => {
    const { user, api } = setup();
    const name = screen.getByRole('textbox', { name: 'Edit Me: name' });

    await user.clear(name);
    await user.type(name, 'Dad');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(api.update).toHaveBeenCalledWith('default', { name: 'Dad', avatar: 'red' });
  });

  it('deletes only after a confirm and shows why the server refused', async () => {
    const { user, api, onChanged } = setup({
      remove: vi.fn(async () => ({ ok: false, error: 'last_profile' }) as const),
    });

    await user.click(screen.getByRole('button', { name: 'Delete Me' }));
    expect(api.remove).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Delete Me and their history' }));

    expect(api.remove).toHaveBeenCalledWith('default');
    expect(screen.getByRole('alert')).toHaveTextContent('The last profile cannot be deleted.');
    expect(onChanged).not.toHaveBeenCalled();
  });

  it.each([
    ['profile_name_taken', 'That name is already used.'],
    ['profile_limit', 'No more profiles can be added.'],
    [null, 'The server could not be reached.'],
  ] as const)('explains a refused add (%s)', async (error, text) => {
    const { user } = setup({ create: vi.fn(async () => ({ ok: false, error }) as const) });

    await user.type(screen.getByRole('textbox', { name: 'Add a profile: name' }), 'Me');
    await user.click(screen.getByRole('button', { name: 'Add' }));

    expect(screen.getByRole('alert')).toHaveTextContent(text);
  });

  it('ties a refused name to its own field until it is fixed (#663)', async () => {
    const { user } = setup({
      create: vi
        .fn<ProfileApi['create']>()
        .mockResolvedValueOnce({ ok: false, error: 'invalid_request' })
        .mockResolvedValueOnce({ ok: true, profile: me }),
    });
    const name = screen.getByRole('textbox', { name: 'Add a profile: name' });

    await user.type(name, '   ');
    await user.click(screen.getByRole('button', { name: 'Add' }));

    expect(name).toBeInvalid();
    expect(name).toHaveAccessibleDescription('Enter a name of 1 to 40 characters.');
    const other = screen.getByRole('textbox', { name: 'Edit Me: name' });
    expect(other).toHaveAttribute('aria-invalid', 'false');
    expect(other).not.toHaveAccessibleDescription();

    await user.type(name, 'Kid');
    await user.click(screen.getByRole('button', { name: 'Add' }));

    expect(name).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('does not call the name wrong when the server is out of reach (#663)', async () => {
    const { user } = setup({ create: vi.fn(async () => ({ ok: false, error: null }) as const) });
    const name = screen.getByRole('textbox', { name: 'Add a profile: name' });

    await user.type(name, 'Kid');
    await user.click(screen.getByRole('button', { name: 'Add' }));

    expect(name).toHaveAttribute('aria-invalid', 'false');
    expect(name).toHaveAccessibleDescription('The server could not be reached.');
    expect(name).toHaveValue('Kid');
  });

  it('closes with Done', async () => {
    const { user, onDone } = setup();

    await user.click(screen.getByRole('button', { name: 'Done' }));

    expect(onDone).toHaveBeenCalledOnce();
  });

  it('explains a refused rename, including a non-API error body', async () => {
    const { user } = setup({
      update: vi
        .fn<ProfileApi['update']>()
        .mockResolvedValueOnce({ ok: false, error: 'profile_name_taken' })
        .mockResolvedValueOnce({ ok: false, error: 'Bad Request' as never }),
    });
    const save = screen.getByRole('button', { name: 'Save' });

    await user.click(save);
    expect(screen.getByRole('alert')).toHaveTextContent('That name is already used.');
    await user.click(save);

    expect(screen.getByRole('alert')).toHaveTextContent('The server refused the change.');
  });

  it('refreshes the list after a confirmed delete', async () => {
    const { user, api, onChanged } = setup();

    await user.click(screen.getByRole('button', { name: 'Delete Me' }));
    await user.click(screen.getByRole('button', { name: 'Delete Me and their history' }));

    expect(api.remove).toHaveBeenCalledWith('default');
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it('starts on its heading and lets a delete be cancelled', async () => {
    const { user, api } = setup();

    expect(screen.getByRole('heading', { name: 'Manage profiles' })).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Delete Me' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(screen.getByRole('button', { name: 'Delete Me' })).toBeInTheDocument();
    expect(api.remove).not.toHaveBeenCalled();
  });
});
