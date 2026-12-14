import React, { useState } from 'react';
import { Check, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';
import { ConversationSummary } from '../../types';

interface Props {
  conversations: ConversationSummary[];
  loading: boolean;
  error?: string | null;
  activeId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
}

const ConversationItem: React.FC<{
  conversation: ConversationSummary;
  active: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
}> = ({ conversation, active, onSelect, onRename, onDelete }) => {
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [title, setTitle] = useState(conversation.title);

  if (editing) {
    return (
      <form
        className="flex items-center gap-1 px-2 py-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) onRename(title.trim());
          setEditing(false);
        }}
      >
        <input
          autoFocus
          value={title}
          maxLength={255}
          onChange={(e) => setTitle(e.target.value)}
          aria-label="Conversation title"
          className="input h-7 min-w-0 flex-1 px-2 text-xs"
        />
        <button type="submit" aria-label="Save title" className="btn btn-ghost btn-icon btn-sm !text-ok"><Check /></button>
        <button type="button" aria-label="Cancel rename" onClick={() => { setTitle(conversation.title); setEditing(false); }}
          className="btn btn-ghost btn-icon btn-sm"><X /></button>
      </form>
    );
  }

  return (
    <div className={`group relative flex items-center rounded-md transition-colors ${active ? 'bg-surface shadow-press ring-1 ring-line' : 'hover:bg-ink/[0.04]'}`}>
      <button type="button" onClick={onSelect} className="flex-1 min-w-0 text-left px-2.5 py-2" aria-current={active || undefined}>
        <div className={`truncate text-sm ${active ? 'font-medium text-ink' : 'text-ink-soft'}`}>{conversation.title}</div>
        <div className="num text-2xs text-ink-faint">
          {conversation.message_count} message{conversation.message_count === 1 ? '' : 's'} · {new Date(conversation.updated_at).toLocaleDateString()}
        </div>
      </button>
      {confirming ? (
        <div className="flex items-center gap-1 pr-1.5">
          <button type="button" onClick={onDelete} className="btn btn-danger btn-sm h-6 px-1.5 text-2xs">Delete</button>
          <button type="button" onClick={() => setConfirming(false)} className="btn btn-ghost btn-sm h-6 px-1.5 text-2xs">Keep</button>
        </div>
      ) : (
        <div className="flex items-center pr-1 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus-within:opacity-100">
          <button type="button" onClick={() => setEditing(true)} aria-label={`Rename ${conversation.title}`}
            className="btn btn-ghost btn-icon btn-sm h-6 w-6"><Pencil className="!h-3 !w-3" /></button>
          <button type="button" onClick={() => setConfirming(true)} aria-label={`Delete ${conversation.title}`}
            className="btn btn-ghost btn-icon btn-sm h-6 w-6 hover:!text-bad"><Trash2 className="!h-3 !w-3" /></button>
        </div>
      )}
    </div>
  );
};

export const ConversationSidebar: React.FC<Props> = ({ conversations, loading, error, activeId, onSelect, onNew, onRename, onDelete }) => (
  <div className="flex flex-col min-h-0 flex-1">
    <div className="p-3">
      <button type="button" onClick={onNew}
        className="btn btn-secondary w-full">
        <Plus /> New conversation
      </button>
    </div>
    <p className="flex items-center justify-between px-4 pb-1.5 pt-1 text-xs font-medium text-ink-muted">
      <span>Conversations</span>
      {conversations.length > 0 && <span className="num font-normal text-ink-faint">{conversations.length}</span>}
    </p>
    <div className="flex-1 space-y-px overflow-y-auto px-2 pb-3">
      {loading && <div className="flex items-center gap-2 px-2 py-3 text-xs text-ink-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…</div>}
      {error && <p className="px-2 py-3 text-xs text-bad">{error}</p>}
      {!loading && !error && conversations.length === 0 && (
        <p className="px-2 py-3 text-xs text-ink-faint">No conversations yet. Ask a question to start one.</p>
      )}
      {conversations.map((c) => (
        <ConversationItem key={c.id} conversation={c} active={c.id === activeId} onSelect={() => onSelect(c.id)}
          onRename={(title) => onRename(c.id, title)} onDelete={() => onDelete(c.id)} />
      ))}
    </div>
  </div>
);
