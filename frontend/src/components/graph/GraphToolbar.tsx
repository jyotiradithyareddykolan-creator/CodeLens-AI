import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2, Search } from 'lucide-react';
import { graphApi } from '../../services/api';
import { GraphNodeData } from '../../types';
import { EDGE_STYLE } from './layout';

export type GraphDirection = 'up' | 'down' | 'both';

export interface GraphView {
  level: 'module' | 'file';
  direction: GraphDirection;
  depth: number;
  types: string[];
  showPossible: boolean;
}

export const RELATIONSHIP_TYPES = ['CALLS', 'IMPORTS', 'REEXPORTS', 'INHERITS', 'IMPLEMENTS', 'CONTAINS'];

interface Props {
  repoId: string;
  graphCommit?: string | null;
  view: GraphView;
  focused: boolean;
  onChange: (view: GraphView) => void;
  onPick: (node: GraphNodeData) => void;
  onOverview: () => void;
}

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export const GraphToolbar: React.FC<Props> = ({ repoId, graphCommit, view, focused, onChange, onPick, onOverview }) => {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const query = useDebounced(q.trim());
  const results = useQuery({
    queryKey: ['graph', repoId, graphCommit ?? '', 'search', query],
    queryFn: () => graphApi.search(repoId, query),
    enabled: query.length >= 1,
    staleTime: 60_000,
  });
  const toggleType = (t: string) =>
    onChange({ ...view, types: view.types.includes(t) ? view.types.filter((x) => x !== t) : [...view.types, t] });

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <div className="relative w-full sm:w-72">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
        <input
          aria-label="Search files and symbols"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          placeholder="Find a file, function or class…"
          maxLength={200}
          className="input px-8"
        />
        {results.isFetching && <Loader2 className="absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 animate-spin text-ink-faint" />}
        {open && query && results.data && (
          <ul role="listbox" className="popover absolute z-50 mt-1 max-h-80 w-[min(28rem,calc(100vw-2rem))] overflow-auto py-1">
            {results.data.items.length === 0 && <li className="px-3 py-2 text-ink-faint">No matches</li>}
            {results.data.items.map((n) => (
              <li key={n.key}>
                <button
                  type="button"
                  role="option"
                  aria-selected={false}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-raised"
                  onClick={() => {
                    setOpen(false);
                    setQ('');
                    onPick(n);
                  }}
                >
                  <span className="w-14 shrink-0 font-mono text-[10px] text-ink-faint">{n.is_test ? 'test' : n.kind}</span>
                  <span className="truncate font-mono text-[12px] text-ink">{n.label}</span>
                  {n.kind !== 'file' && <span className="ml-auto truncate text-2xs text-ink-faint">{n.file_path}</span>}
                </button>
              </li>
            ))}
            {results.data.total > results.data.items.length && (
              <li className="px-3 py-1.5 text-ink-faint">{results.data.total - results.data.items.length} more — refine the search</li>
            )}
          </ul>
        )}
      </div>

      {focused ? (
        <>
          <button type="button" onClick={onOverview} className="btn btn-secondary btn-sm">
            ← Overview
          </button>
          <label className="flex items-center gap-1 text-ink-muted">
            Direction
            <select
              aria-label="Direction"
              value={view.direction}
              onChange={(e) => onChange({ ...view, direction: e.target.value as GraphDirection })}
              className="input h-7 w-auto text-xs"
            >
              <option value="both">Both</option>
              <option value="up">Callers / dependents</option>
              <option value="down">Callees / dependencies</option>
            </select>
          </label>
          <label className="flex items-center gap-1 text-ink-muted">
            Depth
            <select
              aria-label="Depth"
              value={view.depth}
              onChange={(e) => onChange({ ...view, depth: Number(e.target.value) })}
              className="input h-7 w-auto text-xs"
            >
              {[1, 2, 3].map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
          <div className="flex flex-wrap gap-1" role="group" aria-label="Relationship types">
            {RELATIONSHIP_TYPES.map((t) => (
              <button
                key={t}
                type="button"
                aria-pressed={view.types.includes(t)}
                onClick={() => toggleType(t)}
                className={`inline-flex h-6 items-center gap-1.5 rounded border px-1.5 transition-colors ${view.types.includes(t) ? 'border-line-strong bg-raised text-ink' : 'border-line text-ink-faint hover:text-ink-muted'}`}
              >
                <span className="h-0.5 w-2.5 rounded-full" style={{ background: view.types.includes(t) ? EDGE_STYLE[t]?.stroke : 'currentColor' }} />
                {t.toLowerCase()}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1 text-ink-muted" title="Inferred and ambiguous calls are shown dashed and never presented as confirmed.">
            <input type="checkbox" className="accent-[rgb(var(--c-accent))]" checked={view.showPossible} onChange={(e) => onChange({ ...view, showPossible: e.target.checked })} />
            Possible calls
          </label>
        </>
      ) : (
        <div className="segmented" role="group" aria-label="Overview level">
          {(['module', 'file'] as const).map((level) => (
            <button
              key={level}
              type="button"
              aria-pressed={view.level === level}
              onClick={() => onChange({ ...view, level })}
            >
              {level === 'module' ? 'Modules' : 'Files'}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
