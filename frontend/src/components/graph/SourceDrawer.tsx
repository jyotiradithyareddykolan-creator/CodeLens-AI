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
    <div className="absolute inset-x-0 bottom-0 h-[45%] z-40 bg-slate-950 border-t border-slate-700 flex flex-col shadow-2xl" role="dialog" aria-label="Source">
      <div className="px-3 py-2 border-b border-slate-800 flex items-center gap-2 text-xs">
        <FileCode2 className="w-4 h-4 text-blue-400" />
        <span className="font-mono text-slate-100 truncate">{path}{line ? `:${line}` : ''}</span>
        {mismatch && <span className="text-amber-300">file is from a different commit than the graph</span>}
        <button type="button" aria-label="Close source" onClick={onClose} className="ml-auto text-slate-500 hover:text-slate-200"><X className="w-4 h-4" /></button>
      </div>
      <div className="flex-1 overflow-auto">
        {source.isLoading && <Loader2 className="m-3 w-4 h-4 animate-spin text-slate-500" />}
        {source.isError && <p className="p-3 text-xs text-red-300">{apiErrorMessage(source.error, 'Source not available.')}</p>}
        {source.data && (
          <pre className="text-[12px] leading-5 font-mono text-slate-200 min-w-max" data-testid="graph-source">
            {lines.map((text, i) => {
              const n = i + 1;
              const active = n === line;
              return (
                <div key={n} ref={active ? target : undefined} data-line={n}
                     className={active ? 'bg-amber-400/10 border-l-2 border-amber-400' : 'border-l-2 border-transparent'}>
                  <span className="inline-block select-none text-right text-slate-600 pr-3 pl-2" style={{ width: `${width + 2}ch` }}>{n}</span>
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
