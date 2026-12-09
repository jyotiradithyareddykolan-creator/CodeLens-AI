import React, { useState } from 'react';
import { Check, Loader2, MessageSquare, Pencil, Plus, Trash2, X } from 'lucide-react';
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
          className="flex-1 min-w-0 bg-slate-950 border border-slate-700 rounded px-2 py-1 text-xs text-slate-100 focus:outline-none focus:border-blue-500"
        />
        <button type="submit" aria-label="Save title" className="p-1 text-emerald-400 hover:bg-slate-800 rounded"><Check className="w-3.5 h-3.5" /></button>
        <button type="button" aria-label="Cancel rename" onClick={() => { setTitle(conversation.title); setEditing(false); }}
          className="p-1 text-slate-400 hover:bg-slate-800 rounded"><X className="w-3.5 h-3.5" /></button>
      </form>
    );
  }

  return (
    <div className={`group flex items-center rounded-lg ${active ? 'bg-blue-600/15 border border-blue-500/30' : 'border border-transparent hover:bg-slate-800/60'}`}>
      <button type="button" onClick={onSelect} className="flex-1 min-w-0 text-left px-2.5 py-2" aria-current={active || undefined}>
        <div className="text-xs text-slate-200 truncate">{conversation.title}</div>
        <div className="text-[10px] text-slate-500">
          {conversation.message_count} message{conversation.message_count === 1 ? '' : 's'} · {new Date(conversation.updated_at).toLocaleDateString()}
        </div>
      </button>
      {confirming ? (
        <div className="flex items-center gap-1 pr-1.5">
          <button type="button" onClick={onDelete} className="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px]">Delete</button>
          <button type="button" onClick={() => setConfirming(false)} className="px-1.5 py-0.5 rounded bg-slate-700 text-slate-200 text-[10px]">Keep</button>
        </div>
      ) : (
        <div className="flex items-center pr-1 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus-within:opacity-100">
          <button type="button" onClick={() => setEditing(true)} aria-label={`Rename ${conversation.title}`}
            className="p-1 text-slate-400 hover:text-slate-200 rounded"><Pencil className="w-3 h-3" /></button>
          <button type="button" onClick={() => setConfirming(true)} aria-label={`Delete ${conversation.title}`}
            className="p-1 text-slate-400 hover:text-rose-400 rounded"><Trash2 className="w-3 h-3" /></button>
        </div>
      )}
    </div>
  );
};

export const ConversationSidebar: React.FC<Props> = ({ conversations, loading, error, activeId, onSelect, onNew, onRename, onDelete }) => (
  <div className="flex flex-col min-h-0 flex-1">
    <div className="p-3">
      <button type="button" onClick={onNew}
        className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium transition">
        <Plus className="w-3.5 h-3.5" /> New conversation
      </button>
    </div>
    <div className="px-3 pb-1 text-[10px] uppercase tracking-wide text-slate-500 flex items-center gap-1">
      <MessageSquare className="w-3 h-3" /> History
    </div>
    <div className="flex-1 overflow-y-auto px-2 pb-3 space-y-1">
      {loading && <div className="flex items-center gap-2 px-2 py-3 text-xs text-slate-400"><Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading…</div>}
      {error && <p className="px-2 py-3 text-xs text-rose-400">{error}</p>}
      {!loading && !error && conversations.length === 0 && (
        <p className="px-2 py-3 text-xs text-slate-500">No conversations yet. Ask a question to start one.</p>
      )}
      {conversations.map((c) => (
        <ConversationItem key={c.id} conversation={c} active={c.id === activeId} onSelect={() => onSelect(c.id)}
          onRename={(title) => onRename(c.id, title)} onDelete={() => onDelete(c.id)} />
      ))}
    </div>
  </div>
);
