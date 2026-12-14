import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { OverviewPage } from './OverviewPage';

const api = vi.hoisted(() => ({ repos: vi.fn(), history: vi.fn() }));
const auth = vi.hoisted(() => ({ isAuthenticated: true }));

vi.mock('../hooks/useAuth', () => ({ useAuth: () => auth }));
vi.mock('../components/overview/SystemStatusPanel', () => ({ SystemStatusPanel: () => <section>System status</section> }));
vi.mock('../services/api', () => ({
  apiErrorMessage: (e: unknown) => (e instanceof Error ? e.message : 'error'),
  repositoryApi: { getRepositories: api.repos },
  pullRequestApi: { history: api.history },
}));

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><OverviewPage /></QueryClientProvider>);
}

const tile = (name: string) => screen.getByText(name).nextElementSibling?.textContent;

beforeEach(() => {
  vi.clearAllMocks();
  auth.isAuthenticated = true;
});
afterEach(cleanup);

describe('OverviewPage', () => {
  it('shows system status only to signed-in users', async () => {
    api.repos.mockResolvedValue([]);
    api.history.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    expect(screen.getByText('System status')).toBeTruthy();
    cleanup();

    auth.isAuthenticated = false;
    renderPage();
    expect(screen.queryByText('System status')).toBeNull();
    expect(screen.getByText(/Sign in with GitHub/)).toBeTruthy();
    expect(api.repos).toHaveBeenCalledTimes(1); // no data requests while signed out
  });

  it('shows real totals, including completed PR reports', async () => {
    api.repos.mockResolvedValue([{ total_files: 10, total_chunks: 40 }, { total_files: 5, total_chunks: 2 }]);
    api.history.mockResolvedValue({ items: [], total: 7 });
    renderPage();
    await screen.findByText('7');
    expect(tile('Connected Repositories')).toBe('2');
    expect(tile('Indexed Source Files')).toBe('15');
    expect(tile('Indexed Code Chunks')).toBe('42');
    expect(api.history).toHaveBeenCalledWith({ status: 'completed', limit: 1 });
  });

  it('says when figures could not be loaded instead of showing dashes silently', async () => {
    api.repos.mockRejectedValue(new Error('Server unavailable'));
    api.history.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    expect((await screen.findByRole('alert')).textContent).toContain('Server unavailable');
    expect(tile('Connected Repositories')).toBe('—');
  });
});
