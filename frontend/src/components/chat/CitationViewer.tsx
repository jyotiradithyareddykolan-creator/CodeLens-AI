import React, { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import axios from 'axios';
import { AlertTriangle, FileCode2, Loader2, X } from 'lucide-react';
import { apiErrorMessage, chatApi } from '../../services/api';
import { Citation } from '../../types';
import { HighlightedCode } from './CodeBlock';

interface Props {
  repoId: string;
  citation: Citation;
  onClose: () => void;
}

export function citationLabel(c: Pick<Citation, 'file_path' | 'start_line' | 'end_line'>): string {
  return c.start_line === c.end_line ? `${c.file_path}:${c.start_line}` : `${c.file_path}:${c.start_line}-${c.end_line}`;
}

interface Line {
  number: number;
  text: string;
}

const CodeLines: React.FC<{ lines: Line[]; from: number; to: number; language: string }> = ({ lines, from, to, language }) => {
  const firstHighlighted = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    firstHighlighted.current?.scrollIntoView?.({ block: 'center' });
  }, [from, to, lines.length]);
  const width = String(lines.length ? lines[lines.length - 1].number : 1).length;
  return (
    <pre className="text-[12px] leading-5 font-mono text-slate-200 min-w-max" data-testid="citation-code">
      {lines.map((line) => {
        const active = line.number >= from && line.number <= to;
        return (
          <div
            key={line.number}
            ref={active && line.number === from ? firstHighlighted : undefined}
            data-line={line.number}
            data-highlighted={active || undefined}
            className={active ? 'bg-amber-400/10 border-l-2 border-amber-400' : 'border-l-2 border-transparent'}
          >
            <span className="inline-block select-none text-right text-slate-600 pr-3 pl-2" style={{ width: `${width + 2}ch` }}>
              {line.number}
            </span>
            <HighlightedCode code={line.text || ' '} language={language} />
          </div>
        );
      })}
    </pre>
  );
};

/** Side panel showing the cited file with the cited lines highlighted. */
export const CitationViewer: React.FC<Props> = ({ repoId, citation, onClose }) => {
  const source = useQuery({
    queryKey: ['chat-source', repoId, citation.file_path],
    queryFn: () => chatApi.getSource(repoId, citation.file_path),
    retry: false,
    staleTime: 60_000,
  });

  // Chunk ids change whenever a file is re-chunked, so a missing id means the cited
  // lines may have moved: fall back to the exact code captured with the answer.
  const current = source.data && source.data.chunks.some((c) => c.chunk_id === citation.chunk_id);
  const missing = source.isError && axios.isAxiosError(source.error) && source.error.response?.status === 404;
  const snippetLines: Line[] = citation.snippet.split('\n').map((text, i) => ({ number: citation.start_line + i, text }));

  return (
    <aside
      className="absolute inset-y-0 right-0 z-40 w-full sm:w-[34rem] max-w-full shadow-2xl xl:shadow-none xl:static xl:z-auto xl:w-[34rem] shrink-0 flex flex-col bg-slate-950 border-l border-slate-800"
      aria-label="Cited source"
    >
      <div className="p-3 border-b border-slate-800 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-100">
            <FileCode2 className="w-4 h-4 text-blue-400 shrink-0" />
            <span className="font-mono truncate" title={citation.file_path}>{citation.file_path}</span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400 font-mono flex flex-wrap gap-x-3">
            <span>lines {citation.start_line}-{citation.end_line}</span>
            {citation.symbol && <span>{citation.symbol_type ? `${citation.symbol_type} ` : ''}{citation.symbol}</span>}
            {citation.commit_sha && <span>@ {citation.commit_sha.slice(0, 10)}</span>}
          </div>
          {citation.note && <p className="mt-1 text-[11px] text-slate-400">{citation.note}</p>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close source viewer" className="p-1 rounded hover:bg-slate-800 text-slate-400">
          <X className="w-4 h-4" />
        </button>
      </div>

      <div className="flex-1 overflow-auto">
        {source.isLoading && (
          <div className="p-6 flex items-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading file…</div>
        )}
        {source.data && current && (
          <CodeLines lines={source.data.content.split('\n').map((text, i) => ({ number: i + 1, text }))}
            from={citation.start_line} to={citation.end_line} language={citation.file_path} />
        )}
        {(missing || (source.data && !current) || (source.isError && !missing)) && (
          <div>
            <div className="m-3 p-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 text-[11px] text-amber-200 flex gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                {missing
                  ? 'This file is no longer in the current index (deleted or renamed). Showing the code captured when this answer was written.'
                  : source.data
                    ? 'This file changed after the answer was written, so line numbers may differ now. Showing the code captured with the answer.'
                    : `${apiErrorMessage(source.error, 'Could not load the file.')} Showing the code captured with the answer.`}
              </span>
            </div>
            <CodeLines lines={snippetLines} from={citation.start_line} to={citation.end_line} language={citation.file_path} />
          </div>
        )}
      </div>
    </aside>
  );
};
