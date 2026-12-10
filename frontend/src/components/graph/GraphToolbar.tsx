import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2, Search } from 'lucide-react';
import { graphApi } from '../../services/api';
import { GraphNodeData } from '../../types';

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
      <div className="relative w-72">
        <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-2" />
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
          className="w-full rounded bg-slate-900 border border-slate-700 pl-7 pr-7 py-1.5 text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-blue-500"
        />
        {results.isFetching && <Loader2 className="w-3.5 h-3.5 text-slate-500 absolute right-2 top-2 animate-spin" />}
        {open && query && results.data && (
          <ul role="listbox" className="absolute z-50 mt-1 w-[28rem] max-h-80 overflow-auto rounded border border-slate-700 bg-slate-950 shadow-xl">
            {results.data.items.length === 0 && <li className="px-3 py-2 text-slate-500">No matches</li>}
            {results.data.items.map((n) => (
              <li key={n.key}>
                <button
                  type="button"
                  role="option"
                  aria-selected={false}
                  className="w-full text-left px-3 py-1.5 hover:bg-slate-800 flex items-center gap-2"
                  onClick={() => {
                    setOpen(false);
                    setQ('');
                    onPick(n);
                  }}
                >
                  <span className="text-[10px] uppercase w-14 shrink-0 text-slate-500">{n.is_test ? 'test' : n.kind}</span>
                  <span className="font-mono text-slate-100 truncate">{n.label}</span>
                  {n.kind !== 'file' && <span className="ml-auto text-slate-500 truncate">{n.file_path}</span>}
                </button>
              </li>
            ))}
            {results.data.total > results.data.items.length && (
              <li className="px-3 py-1.5 text-slate-500">{results.data.total - results.data.items.length} more — refine the search</li>
            )}
          </ul>
        )}
      </div>

      {focused ? (
        <>
          <button type="button" onClick={onOverview} className="rounded border border-slate-700 px-2 py-1 text-slate-300 hover:bg-slate-800">
            ← Overview
          </button>
          <label className="flex items-center gap-1 text-slate-400">
            Direction
            <select
              aria-label="Direction"
              value={view.direction}
              onChange={(e) => onChange({ ...view, direction: e.target.value as GraphDirection })}
              className="bg-slate-900 border border-slate-700 rounded px-1 py-1 text-slate-200"
            >
              <option value="both">Both</option>
              <option value="up">Callers / dependents</option>
              <option value="down">Callees / dependencies</option>
            </select>
          </label>
          <label className="flex items-center gap-1 text-slate-400">
            Depth
            <select
              aria-label="Depth"
              value={view.depth}
              onChange={(e) => onChange({ ...view, depth: Number(e.target.value) })}
              className="bg-slate-900 border border-slate-700 rounded px-1 py-1 text-slate-200"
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
                className={`rounded px-1.5 py-0.5 border ${view.types.includes(t) ? 'border-blue-500 text-blue-200 bg-blue-500/10' : 'border-slate-700 text-slate-500'}`}
              >
                {t.toLowerCase()}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1 text-slate-400" title="Inferred and ambiguous calls are shown dashed and never presented as confirmed.">
            <input type="checkbox" checked={view.showPossible} onChange={(e) => onChange({ ...view, showPossible: e.target.checked })} />
            Possible calls
          </label>
        </>
      ) : (
        <div className="flex rounded border border-slate-700 overflow-hidden" role="group" aria-label="Overview level">
          {(['module', 'file'] as const).map((level) => (
            <button
              key={level}
              type="button"
              aria-pressed={view.level === level}
              onClick={() => onChange({ ...view, level })}
              className={`px-2 py-1 ${view.level === level ? 'bg-slate-700 text-white' : 'text-slate-400 hover:bg-slate-800'}`}
            >
              {level === 'module' ? 'Modules' : 'Files'}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
