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
    <pre className="min-w-max py-2 font-mono text-[12.5px] leading-5 text-ink" data-testid="citation-code">
      {lines.map((line) => {
        const active = line.number >= from && line.number <= to;
        return (
          <div
            key={line.number}
            ref={active && line.number === from ? firstHighlighted : undefined}
            data-line={line.number}
            data-highlighted={active || undefined}
            className={active ? 'border-l-2 border-accent bg-accent/[0.07]' : 'border-l-2 border-transparent'}
          >
            <span className={`mr-4 inline-block select-none border-r border-line pl-2 pr-3 text-right ${active ? 'text-ink-muted' : 'text-ink-faint'}`} style={{ width: `${width + 3}ch` }}>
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
      className="absolute inset-y-0 right-0 z-40 flex w-full max-w-full shrink-0 animate-slide-in-right flex-col border-l border-line bg-surface shadow-float sm:w-[36rem] 2xl:static 2xl:z-auto 2xl:shadow-none"
      aria-label="Cited source"
    >
      <div className="flex items-start justify-between gap-2 border-b border-line bg-sunken px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-sm font-medium text-ink">
            <FileCode2 className="h-4 w-4 shrink-0 text-ink-faint" />
            <span className="truncate font-mono text-[12.5px]" title={citation.file_path}>{citation.file_path}</span>
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 pl-6 text-xs text-ink-muted">
            <span className="num rounded border border-line bg-surface px-1.5 font-mono text-2xs text-ink-soft">lines {citation.start_line}-{citation.end_line}</span>
            {citation.symbol && <span className="font-mono">{citation.symbol_type ? `${citation.symbol_type} ` : ''}{citation.symbol}</span>}
            {citation.commit_sha && <span className="font-mono text-ink-faint">@ {citation.commit_sha.slice(0, 10)}</span>}
          </div>
          {citation.note && <p className="mt-1.5 pl-6 text-xs text-ink-muted">{citation.note}</p>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close source viewer" className="btn btn-ghost btn-icon btn-sm -mr-1">
          <X />
        </button>
      </div>

      <div className="flex-1 overflow-auto bg-surface">
        {source.isLoading && (
          <div className="flex items-center gap-2 p-6 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading file…</div>
        )}
        {source.data && current && (
          <CodeLines lines={source.data.content.split('\n').map((text, i) => ({ number: i + 1, text }))}
            from={citation.start_line} to={citation.end_line} language={citation.file_path} />
        )}
        {(missing || (source.data && !current) || (source.isError && !missing)) && (
          <div>
            <div className="callout callout-warn m-3 text-xs">
              <AlertTriangle />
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
