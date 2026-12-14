import React, { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FileCode2, Loader2, X } from 'lucide-react';
import { apiErrorMessage, chatApi } from '../../services/api';
import { HighlightedCode } from '../chat/CodeBlock';

interface Props {
  repoId: string;
  path: string;
  line?: number | null;
  graphCommit?: string | null;
  onClose: () => void;
}

/** Read-only view of an indexed file, scrolled to ``line``. Code is rendered as text. */
export const SourceDrawer: React.FC<Props> = ({ repoId, path, line, graphCommit, onClose }) => {
  const source = useQuery({
    queryKey: ['graph-source', repoId, path],
    queryFn: () => chatApi.getSource(repoId, path),
    retry: false,
    staleTime: 60_000,
  });
  const target = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    target.current?.scrollIntoView?.({ block: 'center' });
  }, [source.data, line]);
  const lines = source.data ? source.data.content.split('\n') : [];
  const width = String(lines.length || 1).length;
  const mismatch = source.data?.commit_sha && graphCommit && source.data.commit_sha !== graphCommit;

  return (
    <div className="absolute inset-x-0 bottom-0 z-40 flex h-[45%] animate-fade-in flex-col border-t border-line-strong bg-canvas shadow-float" role="dialog" aria-label="Source">
      <div className="flex items-center gap-2 border-b border-line bg-surface px-3 py-2 text-xs">
        <FileCode2 className="h-4 w-4 text-ink-faint" />
        <span className="truncate font-mono text-[12px] text-ink">{path}{line ? `:${line}` : ''}</span>
        {mismatch && <span className="text-warn">file is from a different commit than the graph</span>}
        <button type="button" aria-label="Close source" onClick={onClose} className="btn btn-ghost btn-icon btn-sm ml-auto"><X /></button>
      </div>
      <div className="flex-1 overflow-auto">
        {source.isLoading && <Loader2 className="m-3 h-4 w-4 animate-spin text-ink-faint" />}
        {source.isError && <p className="p-3 text-xs text-bad">{apiErrorMessage(source.error, 'Source not available.')}</p>}
        {source.data && (
          <pre className="min-w-max py-2 font-mono text-[12.5px] leading-5 text-ink" data-testid="graph-source">
            {lines.map((text, i) => {
              const n = i + 1;
              const active = n === line;
              return (
                <div key={n} ref={active ? target : undefined} data-line={n}
                     className={active ? 'border-l-2 border-accent bg-accent/[0.08]' : 'border-l-2 border-transparent'}>
                  <span className="inline-block select-none pl-2 pr-4 text-right text-ink-faint" style={{ width: `${width + 2}ch` }}>{n}</span>
                  <HighlightedCode code={text || ' '} language={source.data.language} />
                </div>
              );
            })}
          </pre>
        )}
      </div>
    </div>
  );
};
