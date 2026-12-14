import React from 'react';
import { DiffHunk } from '../../types';

export interface DiffHighlight {
  side: 'head' | 'base';
  start: number;
  end: number;
}

interface Props {
  hunks: DiffHunk[];
  highlights?: DiffHighlight[];
}

function isHighlighted(line: DiffHunk['lines'][number], highlights: DiffHighlight[]): boolean {
  return highlights.some((h) => {
    const n = h.side === 'base' ? line.old : line.new;
    return n !== null && n >= h.start && n <= h.end && (h.side === 'base' ? line.kind !== 'add' : line.kind !== 'del');
  });
}

/** Read-only unified diff of the stored hunks. Text is rendered as text (no HTML). */
export const DiffViewer: React.FC<Props> = ({ hunks, highlights = [] }) => {
  if (hunks.length === 0) {
    return <p className="px-3 py-4 text-sm text-ink-muted">No diff is stored for this file.</p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-canvas font-mono text-[12px] leading-5">
      {hunks.map((hunk) => (
        <div key={hunk.id} data-testid={`hunk-${hunk.id}`}>
          <div className="flex gap-3 border-b border-line bg-sunken px-3 py-1 font-medium text-ink-muted [&:not(:first-child)]:border-t">
            <span className="text-ink-muted">{hunk.id}</span>
            <span>{hunk.header}</span>
            {hunk.section && <span className="text-ink-muted truncate">{hunk.section}</span>}
          </div>
          <table className="w-full border-collapse">
            <tbody>
              {hunk.lines.map((line, i) => {
                const mark = isHighlighted(line, highlights);
                const tone = line.kind === 'add' ? 'bg-ok/[0.08] text-ink'
                  : line.kind === 'del' ? 'bg-bad/[0.07] text-ink' : 'text-ink-soft';
                return (
                  <tr key={i} className={`${tone} ${mark ? '!bg-warn/[0.08] shadow-[inset_3px_0_0_rgb(var(--c-warn))]' : ''}`}
                    data-highlighted={mark || undefined}>
                    <td className="w-11 select-none pr-2 text-right text-ink-faint/80">{line.old ?? ''}</td>
                    <td className="w-11 select-none border-r border-line/60 pr-2 text-right text-ink-faint/80">{line.new ?? ''}</td>
                    <td className={`w-5 select-none text-center ${line.kind === 'add' ? 'text-ok' : line.kind === 'del' ? 'text-bad' : 'text-ink-faint'}`}>
                      {line.kind === 'add' ? '+' : line.kind === 'del' ? '-' : ' '}
                    </td>
                    <td className="whitespace-pre pr-3">{line.text}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
};
