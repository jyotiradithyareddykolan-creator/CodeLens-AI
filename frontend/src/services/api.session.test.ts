import { afterEach, describe, expect, it, vi } from 'vitest';

afterEach(() => {
  vi.restoreAllMocks();
  vi.resetModules();
});

describe('session handling in the API client', () => {
  it('sends cookies and the CSRF header, and never stores a token', async () => {
    window.localStorage.setItem('codelens_session_token', 'old-token-from-an-earlier-version');
    const { default: api } = await import('./api');
    expect(api.defaults.withCredentials).toBe(true);
    expect(api.defaults.headers['X-Requested-With']).toBe('XMLHttpRequest');
    // The leftover token from the localStorage era is removed on load.
    expect(window.localStorage.getItem('codelens_session_token')).toBeNull();
    expect(Object.keys(window.localStorage)).toEqual([]);
  });

  it('re-checks the session when a request comes back 401', async () => {
    const { default: api, AUTH_CHANGED_EVENT } = await import('./api');
    const listener = vi.fn();
    window.addEventListener(AUTH_CHANGED_EVENT, listener);
    const rejected = api.interceptors.response as unknown as {
      handlers: { rejected: (e: unknown) => Promise<unknown> }[];
    };
    const onError = rejected.handlers[0].rejected;
    await expect(onError({ response: { status: 401 }, config: { url: '/api/repositories' } })).rejects.toBeTruthy();
    expect(listener).toHaveBeenCalledTimes(1);
    // A 401 from /auth/me itself just means "signed out" and must not loop.
    await expect(onError({ response: { status: 401 }, config: { url: '/api/auth/me' } })).rejects.toBeTruthy();
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener(AUTH_CHANGED_EVENT, listener);
  });

  it('logout tells the app the session ended even if the request fails', async () => {
    const { default: api, authApi, AUTH_CHANGED_EVENT } = await import('./api');
    const listener = vi.fn();
    window.addEventListener(AUTH_CHANGED_EVENT, listener);
    vi.spyOn(api, 'post').mockRejectedValue(new Error('offline'));
    await expect(authApi.logout()).rejects.toThrow('offline');
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener(AUTH_CHANGED_EVENT, listener);
  });
});
