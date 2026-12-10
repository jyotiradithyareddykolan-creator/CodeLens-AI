import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, Github, GitCommit, Loader2, MessageSquareCode, PanelLeft, Send, Sparkles } from 'lucide-react';
import { apiErrorMessage, chatApi, repositoryApi } from '../services/api';
import { startGitHubSignIn, useAuth } from '../hooks/useAuth';
import { ChatMessage, ChatTurn, Citation, ConversationDetail, ConversationSummary } from '../types';
import { ConversationSidebar } from '../components/chat/ConversationSidebar';
import { ChatMessageView } from '../components/chat/ChatMessageView';
import { CitationViewer } from '../components/chat/CitationViewer';
import { IndexFreshnessNotice } from '../components/indexing/IndexFreshnessNotice';

export const SUGGESTED_QUESTIONS = [
  'Explain the overall architecture of this repository.',
  'How does authentication work?',
  'Explain the repository indexing pipeline.',
  'Where are the database models defined?',
  'Trace the API request flow from the frontend to the backend.',
  'What are the most important dependencies between modules?',
];

const conversationsKey = (repoId: string) => ['chat-conversations', repoId];
const conversationKey = (id: string) => ['chat-conversation', id];

export const ChatPage: React.FC = () => {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const repoParam = params.get('repo');
  const conversationId = params.get('conversation');
  const [input, setInput] = useState('');
  const [citation, setCitation] = useState<Citation | null>(null);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [sendError, setSendError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const repositories = useQuery({ queryKey: ['repositories'], queryFn: repositoryApi.getRepositories, enabled: isAuthenticated });
  const indexed = useMemo(() => (repositories.data ?? []).filter((r) => r.is_indexed && r.total_chunks > 0), [repositories.data]);
  const repo = indexed.find((r) => r.id === repoParam) ?? (repoParam ? undefined : indexed[0]);
  const repoId = repo?.id ?? null;

  const conversations = useQuery({
    queryKey: conversationsKey(repoId ?? ''),
    queryFn: () => chatApi.listConversations(repoId as string),
    enabled: Boolean(repoId),
  });
  const conversation = useQuery({
    queryKey: conversationKey(conversationId ?? ''),
    queryFn: () => chatApi.getConversation(conversationId as string),
    enabled: Boolean(conversationId),
    retry: false,
  });
  const conversationForRepo = conversation.data && conversation.data.repository_id === repoId ? conversation.data : undefined;
  const messages: ChatMessage[] = conversationForRepo?.messages ?? [];

  const setRoute = (next: { repo?: string | null; conversation?: string | null }) => {
    const p = new URLSearchParams();
    const r = next.repo !== undefined ? next.repo : repoId;
    const c = next.conversation !== undefined ? next.conversation : conversationId;
    if (r) p.set('repo', r);
    if (c) p.set('conversation', c);
    setParams(p, { replace: false });
  };

  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' });
  }, [messages.length, pendingQuestion]);

  useEffect(() => {
    setCitation(null);
    setSendError(null);
  }, [conversationId, repoId]);

  const send = useMutation({
    mutationFn: async (question: string): Promise<ChatTurn> => {
      let id = conversationForRepo?.id ?? null;
      if (!id) {
        const created = await chatApi.createConversation(repoId as string);
        id = created.id;
        queryClient.setQueryData<ConversationDetail>(conversationKey(id), {
          ...created, repository_full_name: repo?.full_name ?? '', messages: [],
        });
        setRoute({ conversation: id });
      }
      return chatApi.sendMessage(id, question);
    },
    onMutate: (question) => {
      setPendingQuestion(question);
      setSendError(null);
    },
    onSuccess: (turn) => {
      queryClient.setQueryData<ConversationDetail>(conversationKey(turn.conversation.id), (old) => ({
        ...(old ?? { repository_full_name: repo?.full_name ?? '', messages: [] }),
        ...turn.conversation,
        messages: [...(old?.messages ?? []), turn.user_message, turn.assistant_message],
      }));
      queryClient.setQueryData<ConversationSummary[]>(conversationsKey(turn.conversation.repository_id), (old) =>
        [turn.conversation, ...(old ?? []).filter((c) => c.id !== turn.conversation.id)]);
      setInput('');
    },
    onError: (error, question) => {
      setSendError(apiErrorMessage(error, 'The question could not be answered.'));
      setInput(question);
      if (repoId) queryClient.invalidateQueries({ queryKey: conversationsKey(repoId) });
    },
    onSettled: () => setPendingQuestion(null),
  });

  const rename = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => chatApi.renameConversation(id, title),
    onSuccess: (updated) => {
      queryClient.setQueryData<ConversationSummary[]>(conversationsKey(updated.repository_id), (old) =>
        (old ?? []).map((c) => (c.id === updated.id ? updated : c)));
      queryClient.setQueryData<ConversationDetail>(conversationKey(updated.id), (old) => (old ? { ...old, title: updated.title } : old));
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => chatApi.deleteConversation(id),
    onSuccess: (_, id) => {
      if (repoId) queryClient.setQueryData<ConversationSummary[]>(conversationsKey(repoId), (old) => (old ?? []).filter((c) => c.id !== id));
      queryClient.removeQueries({ queryKey: conversationKey(id) });
      if (id === conversationId) setRoute({ conversation: null });
    },
  });

  const ask = (question: string) => {
    const q = question.trim();
    if (!q || send.isPending || !repoId) return;
    setInput(q);
    send.mutate(q);
  };

  // ---------------------------------------------------------------- gates
  if (!isAuthenticated) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-10 text-center space-y-3">
        <MessageSquareCode className="w-8 h-8 text-blue-400 mx-auto" />
        <h2 className="text-base font-semibold text-white">Sign in to chat with your codebase</h2>
        {authLoading ? <Loader2 className="w-4 h-4 animate-spin mx-auto text-slate-400" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium">
            <Github className="w-4 h-4" /> Sign in with GitHub
          </button>
        )}
      </div>
    );
  }
  if (repositories.isLoading) {
    return <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading repositories…</div>;
  }
  if (repositories.isError) {
    return <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300">{apiErrorMessage(repositories.error)}</div>;
  }
  if (indexed.length === 0) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-10 text-center space-y-2">
        <MessageSquareCode className="w-8 h-8 text-blue-400 mx-auto" />
        <h2 className="text-base font-semibold text-white">No indexed repositories yet</h2>
        <p className="text-xs text-slate-400">AI Codebase Chat answers from a repository's index. Connect and index a repository first.</p>
        <Link to="/repositories" className="inline-block mt-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium">Go to Repositories</Link>
      </div>
    );
  }

  const showEmpty = !conversationId || (conversationForRepo && messages.length === 0 && !pendingQuestion);
  const conversationMissing = Boolean(conversationId) && conversation.isError;

  return (
    <div className="relative h-[calc(100vh-8rem)] min-h-[32rem] flex rounded-xl bg-slate-900 border border-slate-800 overflow-hidden">
      {/* Sidebar */}
      <div className={`${sidebarOpen ? 'flex' : 'hidden'} md:flex absolute md:static inset-y-0 left-0 z-30 w-64 shrink-0 flex-col bg-slate-950 md:bg-slate-950/50 border-r border-slate-800`}>
        <div className="p-3 border-b border-slate-800">
          <label htmlFor="chat-repo" className="text-[10px] uppercase tracking-wide text-slate-500">Repository</label>
          <select
            id="chat-repo"
            value={repoId ?? ''}
            onChange={(e) => setRoute({ repo: e.target.value, conversation: null })}
            className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-blue-500"
          >
            {indexed.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
        </div>
        <ConversationSidebar
          conversations={conversations.data ?? []}
          loading={conversations.isLoading}
          error={conversations.isError ? apiErrorMessage(conversations.error) : null}
          activeId={conversationId}
          onSelect={(id) => { setRoute({ conversation: id }); setSidebarOpen(false); }}
          onNew={() => { setRoute({ conversation: null }); setInput(''); setSidebarOpen(false); }}
          onRename={(id, title) => rename.mutate({ id, title })}
          onDelete={(id) => remove.mutate(id)}
        />
      </div>
      {sidebarOpen && <button type="button" aria-label="Close sidebar" onClick={() => setSidebarOpen(false)} className="md:hidden absolute inset-0 z-20 bg-black/50" />}

      {/* Conversation */}
      <section className="flex-1 min-w-0 flex flex-col">
        <header className="px-4 py-3 border-b border-slate-800 bg-slate-950/40 flex items-center gap-3">
          <button type="button" onClick={() => setSidebarOpen(true)} aria-label="Open conversations" className="md:hidden p-1 rounded hover:bg-slate-800 text-slate-300">
            <PanelLeft className="w-4 h-4" />
          </button>
          <MessageSquareCode className="w-5 h-5 text-blue-400 shrink-0" />
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-white truncate">{conversationForRepo?.title ?? 'AI Codebase Chat'}</h2>
            <div className="text-[11px] text-slate-400 flex items-center gap-2 font-mono truncate">
              <span className="truncate">{repo?.full_name}</span>
              {repo?.last_indexed_commit && (
                <span className="flex items-center gap-1 shrink-0" title="Indexed commit"><GitCommit className="w-3 h-3" />{repo.last_indexed_commit.slice(0, 10)}</span>
              )}
            </div>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto p-4 md:p-6 space-y-5" aria-live="polite">
          <IndexFreshnessNotice repoId={repoId} />
          {conversationMissing && (
            <div className="p-3 rounded-lg border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300">
              {apiErrorMessage(conversation.error, 'Conversation not found.')}
            </div>
          )}
          {conversationId && conversation.isLoading && (
            <div className="flex items-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading conversation…</div>
          )}
          {showEmpty && !conversationMissing && !pendingQuestion && (
            <div className="h-full flex flex-col items-center justify-center text-center gap-4 py-6">
              <div className="w-12 h-12 rounded-full bg-blue-600/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
                <Sparkles className="w-6 h-6" />
              </div>
              <div className="max-w-md space-y-1">
                <h3 className="text-base font-semibold text-slate-200">Ask about {repo?.name}</h3>
                <p className="text-xs text-slate-400">
                  Answers are generated from code retrieved from this repository's index (hybrid vector + keyword search) and cite exact files and lines.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 w-full max-w-2xl">
                {SUGGESTED_QUESTIONS.map((q) => (
                  <button key={q} type="button" onClick={() => ask(q)} disabled={send.isPending}
                    className="text-left px-3 py-2.5 rounded-lg border border-slate-800 bg-slate-950/60 hover:border-blue-500/50 hover:bg-slate-800/60 text-xs text-slate-300 transition disabled:opacity-50">
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <ChatMessageView key={m.id} message={m} activeCitation={citation} onOpenCitation={setCitation} />
          ))}
          {pendingQuestion && (
            <>
              <ChatMessageView pending message={{
                id: 'pending', conversation_id: conversationId ?? '', role: 'user', content: pendingQuestion,
                citations: [], relevant_files: [], created_at: new Date().toISOString(),
              }} onOpenCitation={setCitation} />
              <div className="flex items-center gap-2 text-xs text-slate-400 pl-9" role="status">
                <Loader2 className="w-4 h-4 animate-spin text-blue-400" /> Searching the codebase and writing a grounded answer…
              </div>
            </>
          )}
          {sendError && (
            <div className="flex items-start gap-2 p-3 rounded-lg border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300" role="alert">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span className="flex-1">{sendError}</span>
              <button type="button" onClick={() => ask(input)} className="underline hover:text-rose-200">Retry</button>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form className="p-3 md:p-4 border-t border-slate-800 bg-slate-950/60" onSubmit={(e) => { e.preventDefault(); ask(input); }}>
          <div className="flex gap-2 items-end">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  ask(input);
                }
              }}
              rows={1}
              maxLength={2000}
              disabled={send.isPending || conversationMissing}
              aria-label="Ask a question about the code"
              placeholder="e.g. Where is authentication handled, and which functions call verify_token?"
              className="flex-1 resize-none max-h-40 bg-slate-900 border border-slate-800 rounded-lg px-4 py-2.5 text-xs text-slate-200 focus:outline-none focus:border-blue-500 transition disabled:opacity-60"
            />
            <button type="submit" disabled={!input.trim() || send.isPending || conversationMissing}
              className="px-4 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium flex items-center gap-2 transition disabled:opacity-50 disabled:cursor-not-allowed">
              {send.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
              <span>Ask</span>
            </button>
          </div>
          <p className="mt-1.5 text-[10px] text-slate-500">Enter to send · Shift+Enter for a new line · Answers can be wrong; check the cited code.</p>
        </form>
      </section>

      {citation && repoId && <CitationViewer repoId={repoId} citation={citation} onClose={() => setCitation(null)} />}
    </div>
  );
};
