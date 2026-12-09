import { afterEach, describe, expect, it, vi } from 'vitest';
import api, { chatApi } from './api';

afterEach(() => vi.restoreAllMocks());

describe('chatApi', () => {
  it('calls the repository-scoped and conversation endpoints', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: [] });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} });
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({ data: {} });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ data: null });

    await chatApi.listConversations('r1');
    await chatApi.createConversation('r1');
    await chatApi.getConversation('c1');
    await chatApi.renameConversation('c1', 'New title');
    await chatApi.deleteConversation('c1');
    await chatApi.listMessages('c1');
    await chatApi.sendMessage('c1', 'How does auth work?');
    await chatApi.getSource('r1', 'app/auth.py');

    expect(get).toHaveBeenCalledWith('/api/repositories/r1/conversations');
    expect(post).toHaveBeenCalledWith('/api/repositories/r1/conversations', {});
    expect(get).toHaveBeenCalledWith('/api/conversations/c1');
    expect(patch).toHaveBeenCalledWith('/api/conversations/c1', { title: 'New title' });
    expect(del).toHaveBeenCalledWith('/api/conversations/c1');
    expect(get).toHaveBeenCalledWith('/api/conversations/c1/messages');
    expect(post).toHaveBeenCalledWith('/api/conversations/c1/messages', { content: 'How does auth work?' }, { timeout: 120_000 });
    expect(get).toHaveBeenCalledWith('/api/repositories/r1/index/source', { params: { path: 'app/auth.py' } });
  });
});
