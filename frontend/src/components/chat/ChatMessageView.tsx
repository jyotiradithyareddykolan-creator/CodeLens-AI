import React from 'react';
import { ChevronRight, FileCode2, GitCommit, ShieldAlert, ShieldCheck, ShieldQuestion } from 'lucide-react';
import { BrandMark } from '../layout/BrandMark';
import { ChatMessage, Citation, EvidenceLevel } from '../../types';
import { Markdown } from './Markdown';
import { citationLabel } from './CitationViewer';

const EVIDENCE: Record<EvidenceLevel, { label: string; cls: string; icon: React.ElementType }> = {
  sufficient: { label: 'Grounded in cited code', cls: 'badge-ok', icon: ShieldCheck },
  partial: { label: 'Partially supported by retrieved code', cls: 'badge-warn', icon: ShieldQuestion },
  insufficient: { label: 'Not enough evidence in the index', cls: 'badge-bad', icon: ShieldAlert },
};

interface Props {
  message: ChatMessage;
  activeCitation?: Citation | null;
  onOpenCitation: (citation: Citation) => void;
  pending?: boolean;
}

/**
 * One turn of a conversation: the question as a compact block on the right, the
 * answer as prose, then its evidence and the cited source files.
 */
export const ChatMessageView: React.FC<Props> = ({ message, activeCitation, onOpenCitation, pending }) => {
  if (message.role === 'user') {
    return (
      <div className="flex justify-end" data-testid="message-user">
        <p
          className={`max-w-[85%] whitespace-pre-wrap break-words rounded-lg rounded-br-sm border border-line bg-raised px-3.5 py-2.5 text-sm leading-6 text-ink ${
            pending ? 'opacity-70' : ''
          }`}
        >
          {message.content}
        </p>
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
        className="mx-px inline-flex h-[17px] min-w-[17px] -translate-y-px items-center justify-center rounded-[3px] border border-accent/30 bg-accent-soft px-1 align-middle font-mono text-[10px] font-semibold leading-none text-accent transition-colors hover:border-accent hover:bg-accent hover:text-accent-ink"
      >
        {ordinal.get(sourceId)}
      </button>
    );
  };

  return (
    <article className="flex gap-3" data-testid="message-assistant">
      <span aria-hidden className="mt-0.5 hidden h-7 w-7 shrink-0 place-items-center rounded-md border border-line bg-sunken text-ink sm:grid">
        <BrandMark className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1 space-y-4">
        <div className="text-ink-soft">
          <Markdown text={message.content} renderCitation={renderCitation} />
          {message.relationships && (
            <p className="mt-4 rounded-md border-l-2 border-line-strong bg-sunken px-3 py-2 text-sm text-ink-muted">
              <span className="font-medium text-ink-soft">How these relate: </span>{message.relationships}
            </p>
          )}
        </div>

        {(evidence || message.commit_sha) && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            {evidence && (
              <span className={`badge ${evidence.cls}`}>
                <evidence.icon className="h-3 w-3" /> {evidence.label}
              </span>
            )}
            {message.commit_sha && (
              <span className="inline-flex items-center gap-1 font-mono text-2xs text-ink-faint" title="Indexed commit used for this answer">
                <GitCommit className="h-3 w-3" />{message.commit_sha.slice(0, 10)}
              </span>
            )}
          </div>
        )}

        {message.citations.length > 0 && (
          <section aria-label="Citations" className="overflow-hidden rounded-md border border-line bg-surface">
            <p className="flex items-center justify-between border-b border-line bg-sunken px-3 py-1.5 text-xs font-medium text-ink-muted">
              <span>Sources</span>
              <span className="num font-normal text-ink-faint">{message.citations.length} {message.citations.length === 1 ? 'reference' : 'references'}</span>
            </p>
            <ol>
              {message.citations.map((c, i) => {
                const active = activeCitation && activeCitation.chunk_id === c.chunk_id && activeCitation.start_line === c.start_line
                  && activeCitation.end_line === c.end_line;
                return (
                  <li key={`${c.chunk_id}-${c.start_line}-${i}`} className="border-t border-line/70 first:border-t-0">
                    <button
                      type="button"
                      onClick={() => onOpenCitation(c)}
                      className={`group flex w-full items-center gap-2.5 px-3 py-2 text-left text-xs transition-colors ${
                        active ? 'bg-accent-soft shadow-[inset_2px_0_0_rgb(var(--c-accent))]' : 'hover:bg-sunken'
                      }`}
                    >
                      <span className={`num grid h-[18px] min-w-[18px] place-items-center rounded-[3px] border font-mono text-[10px] font-semibold ${
                        active ? 'border-accent bg-accent text-accent-ink' : 'border-line-strong bg-sunken text-ink-muted'
                      }`}>
                        {ordinal.get(c.source_id) ?? '·'}
                      </span>
                      <FileCode2 className="h-3.5 w-3.5 shrink-0 text-ink-faint" strokeWidth={1.75} />
                      <span className="truncate font-mono text-[12px] text-ink">{citationLabel(c)}</span>
                      {c.symbol && <span className="ml-auto hidden truncate font-mono text-2xs text-ink-muted sm:inline">{c.symbol}</span>}
                      <ChevronRight className={`h-3.5 w-3.5 shrink-0 text-ink-faint transition-opacity ${c.symbol ? 'sm:ml-0' : 'ml-auto'} ${active ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'}`} />
                    </button>
                  </li>
                );
              })}
            </ol>
          </section>
        )}
      </div>
    </article>
  );
};
