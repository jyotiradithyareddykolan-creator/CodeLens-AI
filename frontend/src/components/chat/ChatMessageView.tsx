import React from 'react';
import { Bot, FileCode2, ShieldAlert, ShieldCheck, ShieldQuestion, User } from 'lucide-react';
import { ChatMessage, Citation, EvidenceLevel } from '../../types';
import { Markdown } from './Markdown';
import { citationLabel } from './CitationViewer';

const EVIDENCE: Record<EvidenceLevel, { label: string; cls: string; icon: React.ElementType }> = {
  sufficient: { label: 'Grounded in cited code', cls: 'text-emerald-300 border-emerald-500/30 bg-emerald-500/10', icon: ShieldCheck },
  partial: { label: 'Partially supported by retrieved code', cls: 'text-amber-300 border-amber-500/30 bg-amber-500/10', icon: ShieldQuestion },
  insufficient: { label: 'Not enough evidence in the index', cls: 'text-rose-300 border-rose-500/30 bg-rose-500/10', icon: ShieldAlert },
};

interface Props {
  message: ChatMessage;
  activeCitation?: Citation | null;
  onOpenCitation: (citation: Citation) => void;
  pending?: boolean;
}

export const ChatMessageView: React.FC<Props> = ({ message, activeCitation, onOpenCitation, pending }) => {
  if (message.role === 'user') {
    return (
      <div className="flex justify-end gap-2" data-testid="message-user">
        <div className={`max-w-[85%] rounded-2xl rounded-tr-sm px-4 py-2.5 bg-blue-600 text-white text-[13px] whitespace-pre-wrap break-words ${pending ? 'opacity-70' : ''}`}>
          {message.content}
        </div>
        <div className="w-7 h-7 rounded-full bg-slate-800 flex items-center justify-center shrink-0"><User className="w-3.5 h-3.5 text-slate-300" /></div>
      </div>
    );
  }

  const bySource = new Map<string, Citation>();
  for (const c of message.citations) if (!bySource.has(c.source_id)) bySource.set(c.source_id, c);
  const ordinal = new Map<string, number>(Array.from(bySource.keys()).map((id, i) => [id, i + 1]));
  const evidence = message.evidence ? EVIDENCE[message.evidence] : null;

  const renderCitation = (sourceId: string, key: string) => {
    const citation = bySource.get(sourceId);
    if (!citation) return null;
    return (
      <button
        key={key}
        type="button"
        onClick={() => onOpenCitation(citation)}
        title={citationLabel(citation)}
        aria-label={`Open citation ${ordinal.get(sourceId)}: ${citationLabel(citation)}`}
        className="px-1.5 rounded bg-blue-500/15 border border-blue-500/30 text-[10px] font-semibold text-blue-300 hover:bg-blue-500/30 align-super leading-4"
      >
        {ordinal.get(sourceId)}
      </button>
    );
  };

  return (
    <div className="flex gap-2" data-testid="message-assistant">
      <div className="w-7 h-7 rounded-full bg-blue-600/15 border border-blue-500/30 flex items-center justify-center shrink-0">
        <Bot className="w-3.5 h-3.5 text-blue-300" />
      </div>
      <div className="min-w-0 flex-1 max-w-[92%] space-y-2">
        <div className="rounded-2xl rounded-tl-sm px-4 py-3 bg-slate-800/60 border border-slate-800">
          <Markdown text={message.content} renderCitation={renderCitation} />
          {message.relationships && (
            <p className="mt-2 pt-2 border-t border-slate-700/60 text-[12px] text-slate-400">
              <span className="font-semibold text-slate-300">How these relate: </span>{message.relationships}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {evidence && (
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] ${evidence.cls}`}>
              <evidence.icon className="w-3 h-3" /> {evidence.label}
            </span>
          )}
          {message.commit_sha && <span className="text-[10px] font-mono text-slate-500">@ {message.commit_sha.slice(0, 10)}</span>}
        </div>
        {message.citations.length > 0 && (
          <div className="space-y-1" aria-label="Citations">
            {message.citations.map((c, i) => {
              const active = activeCitation && activeCitation.chunk_id === c.chunk_id && activeCitation.start_line === c.start_line
                && activeCitation.end_line === c.end_line;
              return (
                <button
                  key={`${c.chunk_id}-${c.start_line}-${i}`}
                  type="button"
                  onClick={() => onOpenCitation(c)}
                  className={`w-full text-left flex items-center gap-2 px-2.5 py-1.5 rounded-lg border text-[11px] transition ${
                    active ? 'border-blue-500/60 bg-blue-500/10' : 'border-slate-800 bg-slate-900 hover:border-slate-700'
                  }`}
                >
                  <span className="text-[10px] font-semibold text-blue-300 w-4 text-center">{ordinal.get(c.source_id) ?? '·'}</span>
                  <FileCode2 className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                  <span className="font-mono text-slate-200 truncate">{citationLabel(c)}</span>
                  {c.symbol && <span className="text-slate-500 truncate">{c.symbol}</span>}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
