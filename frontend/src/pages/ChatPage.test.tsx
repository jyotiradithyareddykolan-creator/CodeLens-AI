import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ChatPage, SUGGESTED_QUESTIONS } from './ChatPage';
import { ChatMessage, ChatTurn, Citation, ConversationDetail, ConversationSummary, Repository, SourceFile } from '../types';

const api = vi.hoisted(() => ({
  token: 'session-token' as string | null,
  getMe: vi.fn(),
  getRepositories: vi.fn(),
  listConversations: vi.fn(),
  createConversation: vi.fn(),
  getConversation: vi.fn(),
  renameConversation: vi.fn(),
  deleteConversation: vi.fn(),
  sendMessage: vi.fn(),
  indexStatus: vi.fn(),
  getSource: vi.fn(),
}));

vi.mock('../services/api', () => ({
  AUTH_CHANGED_EVENT: 'codelens:auth-changed',
  sessionToken: { get: () => api.token, set: vi.fn(), clear: vi.fn() },
  apiErrorMessage: (e: unknown, fallback = 'Something went wrong.') => (e instanceof Error ? e.message : fallback),
  authApi: { getMe: api.getMe, getLoginUrl: vi.fn(), logout: vi.fn() },
  repositoryApi: { getRepositories: api.getRepositories },
  indexingApi: { status: api.indexStatus },
  chatApi: {
    listConversations: api.listConversations, createConversation: api.createConversation,
    getConversation: api.getConversation, renameConversation: api.renameConversation,
    deleteConversation: api.deleteConversation, sendMessage: api.sendMessage, getSource: api.getSource,
  },
}));

const repo: Repository = {
  id: 'repo-1', name: 'svc', owner: 'acme', full_name: 'acme/svc', default_branch: 'main', is_private: true,
  is_indexed: true, indexing_status: 'indexed', total_files: 3, total_chunks: 12, last_indexed_commit: 'abcdef1234567890',
  created_at: '2026-11-14T10:00:00Z',
};
const repo2: Repository = { ...repo, id: 'repo-2', name: 'web', full_name: 'acme/web' };
const unindexed: Repository = { ...repo, id: 'repo-3', name: 'new', full_name: 'acme/new', is_indexed: false, total_chunks: 0 };

const citation: Citation = {
  source_id: 'S1', chunk_id: 'chunk-1', file_path: 'app/auth.py', start_line: 6, end_line: 8,
  chunk_start_line: 6, chunk_end_line: 11, symbol: 'verify_token', symbol_type: 'function',
  commit_sha: 'abcdef1234567890', snippet: 'def verify_token(token):\n    payload = decode(token)\n    return payload',
  note: 'definition',
};

function summary(id: string, title: string, repositoryId = 'repo-1', count = 2): ConversationSummary {
  return { id, repository_id: repositoryId, title, message_count: count, created_at: '2026-11-14T10:00:00Z', updated_at: '2026-11-14T10:00:00Z' };
}

function message(role: 'user' | 'assistant', content: string, extra: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: `${role}-${content.slice(0, 8)}`, conversation_id: 'conv-1', role, content, citations: [], relevant_files: [],
    created_at: '2026-11-14T10:00:00Z', ...extra,
  };
}

function detail(id: string, messages: ChatMessage[], title = 'Auth questions'): ConversationDetail {
  return { ...summary(id, title, 'repo-1', messages.length), repository_full_name: 'acme/svc', messages };
}

const answer = message('assistant', 'Tokens are checked by `verify_token` [S1].', {
  citations: [citation], evidence: 'sufficient', commit_sha: 'abcdef1234567890', relevant_files: ['app/auth.py'],
});

const source: SourceFile = {
  file_id: 'f1', file_path: 'app/auth.py', language: 'python', commit_sha: 'abcdef1234567890', line_count: 11,
  content: ['import jwt', '', 'ALG = "HS256"', '', '', 'def verify_token(token):', '    payload = decode(token)',
    '    return payload', '', '', 'def other():'].join('\n'),
  chunks: [{ chunk_id: 'chunk-1', start_line: 6, end_line: 8, symbol: 'verify_token', chunk_type: 'function' }],
};

let location = '';
const LocationProbe = () => {
  location = useLocation().search;
  return null;
};

function renderPage(path = '/chat') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/chat" element={<><ChatPage /><LocationProbe /></>} />
          <Route path="/repositories" element={<p>Repositories page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.token = 'session-token';
  vi.clearAllMocks();
  api.getMe.mockResolvedValue({ authenticated: true, user: { username: 'dev', is_active: true } });
  api.getRepositories.mockResolvedValue([repo, repo2, unindexed]);
  api.listConversations.mockResolvedValue([]);
  api.indexStatus.mockResolvedValue({ repository_id: 'repo-1', is_indexed: true, last_indexed_commit: 'abcdef1234567890',
    active_job: null, latest_job: null });
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('ChatPage', () => {
  it('asks signed-out users to sign in', async () => {
    api.token = null;
    renderPage();
    expect(await screen.findByText('Sign in to chat with your codebase')).toBeTruthy();
    expect(api.getRepositories).not.toHaveBeenCalled();
  });

  it('explains that a repository must be indexed first', async () => {
    api.getRepositories.mockResolvedValue([unindexed]);
    renderPage();
    expect(await screen.findByText('No indexed repositories yet')).toBeTruthy();
  });

  it('shows the repository, indexed commit, only indexed repos and suggested questions', async () => {
    renderPage();
    expect(await screen.findByText('Ask about svc')).toBeTruthy();
    expect(screen.getByText('abcdef1234')).toBeTruthy();
    const select = screen.getByLabelText('Repository') as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.text)).toEqual(['acme/svc', 'acme/web']);
    for (const q of SUGGESTED_QUESTIONS) expect(screen.getByText(q)).toBeTruthy();
    expect(await screen.findByText(/No conversations yet/)).toBeTruthy();
  });

  it('says when a newer commit is being indexed and answers use the published snapshot', async () => {
    api.indexStatus.mockResolvedValue({ repository_id: 'repo-1', is_indexed: true,
      last_indexed_commit: 'abcdef1234567890', target_commit_sha: '9999999999aaaa',
      active_job: { id: 'j', status: 'running', commit_sha: '9999999999aaaa' }, latest_job: null });
    renderPage();
    const notice = await screen.findByTestId('index-freshness');
    expect(notice.textContent).toMatch(/Commit 9999999999 is being indexed.*snapshot at abcdef1234/);
    expect(api.indexStatus).toHaveBeenCalledWith('repo-1');
  });

  it('a suggested question creates a conversation, sends it and renders the cited answer', async () => {
    const created = summary('conv-1', 'New Conversation', 'repo-1', 0);
    api.createConversation.mockResolvedValue(created);
    api.getConversation.mockResolvedValue(detail('conv-1', []));
    let resolve: (t: ChatTurn) => void = () => undefined;
    api.sendMessage.mockReturnValue(new Promise<ChatTurn>((r) => { resolve = r; }));
    renderPage();
    fireEvent.click(await screen.findByText(SUGGESTED_QUESTIONS[1]));

    expect(await screen.findByText(/Searching the codebase/)).toBeTruthy();
    await waitFor(() => expect(api.sendMessage).toHaveBeenCalledWith('conv-1', SUGGESTED_QUESTIONS[1]));
    expect(api.createConversation).toHaveBeenCalledWith('repo-1');
    expect(location).toContain('conversation=conv-1');

    resolve({
      conversation: summary('conv-1', SUGGESTED_QUESTIONS[1]),
      user_message: message('user', SUGGESTED_QUESTIONS[1]),
      assistant_message: answer,
    });
    expect(await screen.findByText('verify_token', { selector: 'code' })).toBeTruthy();
    expect(screen.getByText('Grounded in cited code')).toBeTruthy();
    expect(screen.getByText('app/auth.py:6-8')).toBeTruthy();
    expect(screen.queryByText(/Searching the codebase/)).toBeNull();
    expect(screen.getAllByText(SUGGESTED_QUESTIONS[1]).length).toBeGreaterThan(0);
  });

  it('typing a question and pressing Enter sends it to the open conversation', async () => {
    api.listConversations.mockResolvedValue([summary('conv-1', 'Auth questions')]);
    api.getConversation.mockResolvedValue(detail('conv-1', []));
    api.sendMessage.mockResolvedValue({ conversation: summary('conv-1', 'Auth questions'),
      user_message: message('user', 'Where is get_engine?'), assistant_message: answer });
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    const box = await screen.findByLabelText('Ask a question about the code');
    fireEvent.change(box, { target: { value: 'Where is get_engine?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(api.sendMessage).toHaveBeenCalledWith('conv-1', 'Where is get_engine?'));
    expect(api.createConversation).not.toHaveBeenCalled();
    expect(await screen.findByText('Where is get_engine?')).toBeTruthy();
  });

  it('shows errors, keeps the question and retries', async () => {
    api.getConversation.mockResolvedValue(detail('conv-1', []));
    api.sendMessage.mockRejectedValueOnce(new Error('The AI model is rate limited right now.'));
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    const box = await screen.findByLabelText('Ask a question about the code') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'How does auth work?' } });
    fireEvent.click(screen.getByRole('button', { name: /Ask/ }));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByText('The AI model is rate limited right now.')).toBeTruthy();
    expect(box.value).toBe('How does auth work?');

    api.sendMessage.mockResolvedValueOnce({ conversation: summary('conv-1', 'Auth'), user_message: message('user', 'How does auth work?'), assistant_message: answer });
    fireEvent.click(screen.getByText('Retry'));
    await waitFor(() => expect(api.sendMessage).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Grounded in cited code')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('switches between conversations', async () => {
    api.listConversations.mockResolvedValue([summary('conv-1', 'Auth questions'), summary('conv-2', 'DB questions')]);
    api.getConversation.mockImplementation(async (id: string) =>
      id === 'conv-1' ? detail('conv-1', [message('user', 'First conversation question'), answer], 'Auth questions')
        : detail('conv-2', [message('user', 'Second conversation question')], 'DB questions'));
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    expect(await screen.findByText('First conversation question')).toBeTruthy();
    fireEvent.click(screen.getByText('DB questions'));
    expect(await screen.findByText('Second conversation question')).toBeTruthy();
    expect(screen.queryByText('First conversation question')).toBeNull();
    expect(location).toContain('conversation=conv-2');
  });

  it('renames and deletes conversations', async () => {
    api.listConversations.mockResolvedValue([summary('conv-1', 'Auth questions')]);
    api.getConversation.mockResolvedValue(detail('conv-1', [message('user', 'q'), answer]));
    api.renameConversation.mockResolvedValue(summary('conv-1', 'Token handling'));
    api.deleteConversation.mockResolvedValue(undefined);
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    fireEvent.click(await screen.findByLabelText('Rename Auth questions'));
    fireEvent.change(screen.getByLabelText('Conversation title'), { target: { value: 'Token handling' } });
    fireEvent.click(screen.getByLabelText('Save title'));
    await waitFor(() => expect(api.renameConversation).toHaveBeenCalledWith('conv-1', 'Token handling'));
    expect((await screen.findAllByText('Token handling')).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByLabelText('Delete Token handling'));
    fireEvent.click(screen.getByText('Delete'));
    await waitFor(() => expect(api.deleteConversation).toHaveBeenCalledWith('conv-1'));
    await waitFor(() => expect(location).not.toContain('conversation='));
  });

  it('clicking a citation opens the file with the cited lines highlighted', async () => {
    api.getConversation.mockResolvedValue(detail('conv-1', [message('user', 'q'), answer]));
    api.getSource.mockResolvedValue(source);
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    fireEvent.click(await screen.findByLabelText('Open citation 1: app/auth.py:6-8'));
    const viewer = await screen.findByLabelText('Cited source');
    await waitFor(() => expect(api.getSource).toHaveBeenCalledWith('repo-1', 'app/auth.py'));
    const code = await within(viewer).findByTestId('citation-code');
    const highlighted = Array.from(code.querySelectorAll('[data-highlighted]')).map((el) => el.getAttribute('data-line'));
    expect(highlighted).toEqual(['6', '7', '8']);
    expect(code.querySelectorAll('[data-line]')).toHaveLength(11);
    expect(within(viewer).getByText('app/auth.py')).toBeTruthy();
    expect(within(viewer).getByText('lines 6-8')).toBeTruthy();
    fireEvent.click(within(viewer).getByLabelText('Close source viewer'));
    expect(screen.queryByLabelText('Cited source')).toBeNull();
  });

  it('falls back to the captured snippet when the file changed since the answer', async () => {
    api.getConversation.mockResolvedValue(detail('conv-1', [message('user', 'q'), answer]));
    api.getSource.mockResolvedValue({ ...source, chunks: [{ ...source.chunks[0], chunk_id: 'chunk-new' }] });
    renderPage('/chat?repo=repo-1&conversation=conv-1');
    fireEvent.click(await screen.findByText('app/auth.py:6-8'));
    const viewer = await screen.findByLabelText('Cited source');
    expect(await within(viewer).findByText(/changed after the answer was written/)).toBeTruthy();
    const code = within(viewer).getByTestId('citation-code');
    expect(Array.from(code.querySelectorAll('[data-line]')).map((el) => el.getAttribute('data-line'))).toEqual(['6', '7', '8']);
  });
});
