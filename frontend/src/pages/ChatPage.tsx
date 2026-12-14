import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle, ArrowUp, ArrowUpRight, Boxes, Database, GitCommit, Github, KeyRound, Loader2, MessageSquareText, Network, PanelLeft,
  Route, Workflow,
} from 'lucide-react';
import { BrandMark } from '../components/layout/BrandMark';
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

// One icon per suggested question, in the same order.
const SUGGESTION_ICONS = [Boxes, KeyRound, Workflow, Database, Route, Network];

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
      <div className="p-4 sm:p-6 lg:p-8"><div className="panel empty">
        <div className="empty-mark"><MessageSquareText /></div>
        <h2 className="empty-title">Sign in to chat with your codebase</h2>
        <p className="empty-text">Ask questions about an indexed repository and get answers that cite the code.</p>
        {authLoading ? <Loader2 className="mt-5 h-4 w-4 animate-spin text-ink-muted" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)} className="btn btn-primary mt-5">
            <Github /> Sign in with GitHub
          </button>
        )}
      </div></div>
    );
  }
  if (repositories.isLoading) {
    return <div className="flex items-center justify-center gap-2 p-10 text-sm text-ink-muted" role="status"><Loader2 className="h-4 w-4 animate-spin" /> Loading repositories…</div>;
  }
  if (repositories.isError) {
    return <div className="p-4 sm:p-6 lg:p-8"><div role="alert" className="callout callout-bad"><AlertCircle /><span>{apiErrorMessage(repositories.error)}</span></div></div>;
  }
  if (indexed.length === 0) {
    return (
      <div className="p-4 sm:p-6 lg:p-8">
        <div className="panel empty">
          <div className="empty-mark"><MessageSquareText /></div>
          <h2 className="empty-title">No indexed repositories yet</h2>
          <p className="empty-text">Chat answers from a repository's index. Connect and index a repository first.</p>
          <Link to="/repositories" className="btn btn-primary mt-5">Go to repositories</Link>
        </div>
      </div>
    );
  }

  const showEmpty = !conversationId || (conversationForRepo && messages.length === 0 && !pendingQuestion);
  const conversationMissing = Boolean(conversationId) && conversation.isError;

  return (
    <div className="relative flex h-[calc(100vh-3.5rem)] min-h-[30rem] overflow-hidden">
      {/* Conversations */}
      <div className={`${sidebarOpen ? 'flex' : 'hidden'} absolute inset-y-0 left-0 z-30 w-72 shrink-0 flex-col border-r border-line bg-canvas shadow-float md:static md:flex md:shadow-none`}>
        <div className="border-b border-line p-3">
          <label htmlFor="chat-repo" className="field-label">Repository</label>
          <select
            id="chat-repo"
            value={repoId ?? ''}
            onChange={(e) => setRoute({ repo: e.target.value, conversation: null })}
            className="input"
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
      {sidebarOpen && <button type="button" aria-label="Close sidebar" onClick={() => setSidebarOpen(false)} className="scrim absolute inset-0 z-20 md:hidden" />}

      {/* Conversation */}
      <section className="flex min-w-0 flex-1 flex-col bg-surface">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 md:px-6">
          <button type="button" onClick={() => setSidebarOpen(true)} aria-label="Open conversations" className="btn btn-ghost btn-icon btn-sm md:hidden">
            <PanelLeft />
          </button>
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-baseline gap-3">
              <h1 className="truncate text-sm font-semibold text-ink">{conversationForRepo?.title ?? 'New conversation'}</h1>
              <span className="hidden truncate text-xs text-ink-muted sm:inline">{repo?.full_name}</span>
            </div>
          </div>
          {repo?.last_indexed_commit && (
            <span className="inline-flex shrink-0 items-center gap-1.5 rounded border border-line bg-sunken px-1.5 py-0.5 font-mono text-2xs text-ink-muted" title="Answers use this indexed commit">
              <GitCommit className="h-3 w-3 text-ink-faint" />{repo.last_indexed_commit.slice(0, 10)}
            </span>
          )}
        </header>

        <div className="flex-1 overflow-y-auto" aria-live="polite">
          <div className="mx-auto flex min-h-full w-full max-w-[50rem] flex-col gap-7 px-4 py-6 md:px-8 md:py-8">
          <IndexFreshnessNotice repoId={repoId} />
          {conversationMissing && (
            <div role="alert" className="callout callout-bad">
              <AlertCircle />{apiErrorMessage(conversation.error, 'Conversation not found.')}
            </div>
          )}
          {conversationId && conversation.isLoading && (
            <div className="flex items-center gap-2 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading conversation…</div>
          )}
          {showEmpty && !conversationMissing && !pendingQuestion && (
            <div className="my-auto flex flex-col gap-7 py-4">
              <div>
                <span className="mb-4 grid h-10 w-10 place-items-center rounded-lg border border-line bg-sunken text-ink">
                  <BrandMark className="h-5 w-5" />
                </span>
                <h2 className="font-display text-[22px] font-semibold tracking-[-0.015em] text-ink">Ask about {repo?.name}</h2>
                <p className="mt-1.5 max-w-[60ch] text-sm text-ink-muted">
                  Answers are written from code found in this repository's index, by meaning and by keyword, and every
                  claim links to the exact file and lines it came from.
                </p>
              </div>
              <div>
                <p className="mb-2 text-xs font-medium text-ink-muted">Start with a question</p>
                <div className="grid gap-2 sm:grid-cols-2">
                  {SUGGESTED_QUESTIONS.map((q, i) => {
                    const Icon = SUGGESTION_ICONS[i % SUGGESTION_ICONS.length];
                    return (
                      <button key={q} type="button" onClick={() => ask(q)} disabled={send.isPending}
                        className="group flex items-start gap-3 rounded-lg border border-line bg-surface px-3 py-2.5 text-left text-sm text-ink-soft shadow-press transition-[border-color,background-color,color] hover:border-line-strong hover:bg-sunken hover:text-ink disabled:opacity-50">
                        <Icon className="mt-0.5 h-4 w-4 shrink-0 text-ink-faint transition-colors group-hover:text-accent" strokeWidth={1.75} />
                        <span className="flex-1">{q}</span>
                        <ArrowUpRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-faint opacity-0 transition-opacity group-hover:opacity-100" />
                      </button>
                    );
                  })}
                </div>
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
              <div className="flex items-center gap-3 text-sm text-ink-muted" role="status">
                <span className="grid h-6 w-6 place-items-center rounded-md border border-line bg-sunken"><Loader2 className="h-3.5 w-3.5 animate-spin text-accent" /></span>
                Searching the codebase and writing a grounded answer…
              </div>
            </>
          )}
          {sendError && (
            <div className="callout callout-bad" role="alert">
              <AlertCircle />
              <span className="flex-1">{sendError}</span>
              <button type="button" onClick={() => ask(input)} className="btn btn-secondary btn-sm -my-1">Retry</button>
            </div>
          )}
          <div ref={bottomRef} />
          </div>
        </div>

        <form className="shrink-0 px-4 pb-4 pt-2 md:px-8" onSubmit={(e) => { e.preventDefault(); ask(input); }}>
          <div className="mx-auto w-full max-w-[50rem] rounded-lg border border-line-strong bg-field shadow-float transition-[border-color,box-shadow] focus-within:border-accent/60 focus-within:ring-[3px] focus-within:ring-accent/15">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  ask(input);
                }
              }}
              rows={2}
              maxLength={2000}
              disabled={send.isPending || conversationMissing}
              aria-label="Ask a question about the code"
              placeholder="e.g. Where is authentication handled, and which functions call verify_token?"
              className="block max-h-48 min-h-[3.25rem] w-full resize-none bg-transparent px-3.5 pt-3 text-sm leading-6 text-ink placeholder:text-ink-faint focus:outline-none focus-visible:outline-none disabled:opacity-60"
            />
            <div className="flex items-center justify-between gap-3 px-2.5 pb-2.5 pl-3.5">
              <p className="hidden flex-wrap items-center gap-x-1.5 text-2xs text-ink-faint sm:flex">
                <span className="kbd">Enter</span> to send <span className="mx-1 text-line-strong">/</span> <span className="kbd">Shift</span>+<span className="kbd">Enter</span> new line
              </p>
              <span className="num ml-auto text-2xs text-ink-faint">{input.length > 1500 ? `${input.length}/2000` : ''}</span>
              <button type="submit" disabled={!input.trim() || send.isPending || conversationMissing}
                className="btn btn-primary h-8 pl-2.5 pr-3">
                {send.isPending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
                <span>Ask</span>
              </button>
            </div>
          </div>
          <p className="mx-auto mt-2 w-full max-w-[50rem] text-center text-2xs text-ink-faint">Answers come only from the indexed code and can still be wrong. Check the cited lines.</p>
        </form>
      </section>

      {citation && repoId && <CitationViewer repoId={repoId} citation={citation} onClose={() => setCitation(null)} />}
    </div>
  );
};
