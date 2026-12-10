import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthCallbackPage } from './AuthCallbackPage';

const notify = vi.hoisted(() => vi.fn());
vi.mock('../services/api', () => ({ notifyAuthChanged: notify }));

function renderWithHash(hash: string) {
  window.history.replaceState(null, '', `/auth/callback${hash}`);
  return render(
    <MemoryRouter initialEntries={['/auth/callback']}>
      <Routes>
        <Route path="/auth/callback" element={<AuthCallbackPage />} />
        <Route path="/repositories" element={<p>repositories page</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  notify.mockReset();
});

describe('AuthCallbackPage', () => {
  it('completes sign-in from the cookie session without touching storage', async () => {
    renderWithHash('#status=signed_in');
    expect(await screen.findByText('repositories page')).toBeTruthy();
    expect(notify).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('');
    expect(Object.keys(window.localStorage)).toEqual([]);
  });

  it('ignores a token in the fragment (the old flow) and reports failure', async () => {
    renderWithHash('#token=forged-token');
    expect(await screen.findByText('Sign-in did not complete')).toBeTruthy();
    expect(notify).not.toHaveBeenCalled();
    expect(Object.keys(window.localStorage)).toEqual([]);
  });

  it('shows the error for a failed sign-in', async () => {
    renderWithHash('#error=invalid_state');
    expect(await screen.findByText(/sign-in request expired/)).toBeTruthy();
  });
});
