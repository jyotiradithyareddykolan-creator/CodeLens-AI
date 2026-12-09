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
    return <p className="text-xs text-slate-500 px-3 py-4">No diff is stored for this file.</p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950 font-mono text-[11px] leading-5">
      {hunks.map((hunk) => (
        <div key={hunk.id} data-testid={`hunk-${hunk.id}`}>
          <div className="px-3 py-1 bg-slate-900 text-slate-500 border-y border-slate-800 flex gap-2">
            <span className="text-blue-400">{hunk.id}</span>
            <span>{hunk.header}</span>
            {hunk.section && <span className="text-slate-400 truncate">{hunk.section}</span>}
          </div>
          <table className="w-full border-collapse">
            <tbody>
              {hunk.lines.map((line, i) => {
                const mark = isHighlighted(line, highlights);
                const tone = line.kind === 'add' ? 'bg-emerald-500/10 text-emerald-200'
                  : line.kind === 'del' ? 'bg-rose-500/10 text-rose-200' : 'text-slate-300';
                return (
                  <tr key={i} className={`${tone} ${mark ? 'outline outline-1 outline-amber-400/60 bg-amber-400/10' : ''}`}
                    data-highlighted={mark || undefined}>
                    <td className="w-10 select-none text-right pr-2 text-slate-600">{line.old ?? ''}</td>
                    <td className="w-10 select-none text-right pr-2 text-slate-600">{line.new ?? ''}</td>
                    <td className="w-4 select-none text-center text-slate-500">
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
