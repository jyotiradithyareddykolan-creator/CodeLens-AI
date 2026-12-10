import React, { useState } from 'react';
import { AlertTriangle, FlaskConical, Loader2, X } from 'lucide-react';
import { ImpactItem, ImpactResult } from '../../types';
import { ResolutionBadge } from './NodeDetailsPanel';

interface Props {
  result?: ImpactResult;
  loading: boolean;
  error?: string | null;
  depth: number;
  includePossible: boolean;
  onOptions: (o: { depth: number; includePossible: boolean }) => void;
  onSelect: (item: ImpactItem) => void;
  onSource: (path: string, line?: number | null) => void;
  onClose: () => void;
}

const ItemRow: React.FC<{ item: ImpactItem; onSelect: Props['onSelect'] }> = ({ item, onSelect }) => (
  <li className="py-1.5 border-b border-slate-800/70 last:border-0">
    <button type="button" className="w-full text-left" onClick={() => onSelect(item)}>
      <div className="flex items-center gap-2">
        <span className="font-mono text-[12px] text-slate-100 truncate">{item.node.label}</span>
        <span className="ml-auto text-[10px] text-slate-500 whitespace-nowrap">{item.direct ? 'direct' : `depth ${item.depth}`}</span>
        <span className="text-[10px] font-mono text-slate-400 w-10 text-right">{item.score.toFixed(2)}</span>
      </div>
      <div className="text-[11px] text-slate-500 truncate">{item.node.file_path}</div>
      {/* Plain text: explanations quote code identifiers and are never rendered as HTML. */}
      <div className="text-[11px] text-slate-400 mt-0.5 line-clamp-2" title={item.explanation}>{item.explanation}</div>
      {item.possible && <span className="mt-0.5 inline-block"><ResolutionBadge resolution={item.resolution === 'resolved' ? 'inferred' : item.resolution} /></span>}
    </button>
  </li>
);

/** Ranked "what may be affected" list. A dependency means code may be affected, not that it breaks. */
export const ImpactPanel: React.FC<Props> = ({ result, loading, error, depth, includePossible, onOptions, onSelect, onSource, onClose }) => {
  const [group, setGroup] = useState<'items' | 'files' | 'modules' | 'tests'>('items');
  return (
    <aside className="w-96 shrink-0 border-l border-slate-800 bg-slate-950 flex flex-col min-h-0" aria-label="Change impact">
      <div className="p-3 border-b border-slate-800 space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-100">Change impact</h3>
          <button type="button" aria-label="Close impact" onClick={onClose} className="text-slate-500 hover:text-slate-200"><X className="w-4 h-4" /></button>
        </div>
        {result && (
          <p className="text-[11px] text-slate-400">
            If <span className="font-mono text-slate-200">{result.targets.map((t) => t.label).join(', ')}</span> changes:{' '}
            {result.counts.direct ?? 0} direct, {result.counts.indirect ?? 0} indirect, {result.counts.tests ?? 0} tests
            {result.counts.possible ? `, ${result.counts.possible} possible` : ''}.
          </p>
        )}
        <div className="flex items-center gap-3 text-[11px] text-slate-400">
          <label className="flex items-center gap-1">
            Depth
            <select aria-label="Impact depth" value={depth} onChange={(e) => onOptions({ depth: Number(e.target.value), includePossible })}
                    className="bg-slate-900 border border-slate-700 rounded px-1 py-0.5 text-slate-200">
              {[1, 2, 3, 4, 5, 6].map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-1">
            <input type="checkbox" checked={includePossible} onChange={(e) => onOptions({ depth, includePossible: e.target.checked })} />
            Include possible relationships
          </label>
        </div>
        <div className="flex gap-1 text-[11px]" role="tablist">
          {(['items', 'files', 'modules', 'tests'] as const).map((g) => (
            <button key={g} type="button" role="tab" aria-selected={group === g} onClick={() => setGroup(g)}
                    className={`rounded px-2 py-0.5 ${group === g ? 'bg-slate-700 text-white' : 'text-slate-500 hover:text-slate-300'}`}>
              {g === 'items' ? 'Symbols' : g[0].toUpperCase() + g.slice(1)}
            </button>
          ))}
        </div>
      </div>
      <div className="flex-1 overflow-auto p-3 text-xs space-y-2">
        {loading && <Loader2 className="w-4 h-4 animate-spin text-slate-500" />}
        {error && <p className="text-red-300">{error}</p>}
        {result?.truncated && (
          <p className="flex items-center gap-1 text-amber-300"><AlertTriangle className="w-3.5 h-3.5" /> Truncated at the analysis limits ({result.limits.max_nodes} nodes / {result.limits.max_edges} edges).</p>
        )}
        {result && result.cycles.length > 0 && (
          <p className="text-amber-200/80">Circular dependency: {result.cycles[0].join(' → ')}</p>
        )}
        {result && group === 'items' && (
          result.items.length ? <ul>{result.items.map((i) => <ItemRow key={i.node.key} item={i} onSelect={onSelect} />)}</ul>
            : <p className="text-slate-500">No dependents found in the indexed code.</p>
        )}
        {result && group === 'tests' && (
          result.tests.length ? (
            <ul>{result.tests.map((i) => (
              <li key={i.node.key} className="py-1.5 border-b border-slate-800/70">
                <button type="button" className="flex items-center gap-1.5 text-left" onClick={() => onSource(i.node.file_path ?? '', i.node.start_line)}>
                  <FlaskConical className="w-3.5 h-3.5 text-emerald-400" />
                  <span className="font-mono text-slate-100">{i.node.label}</span>
                </button>
                <div className="text-[11px] text-slate-500">{i.node.file_path} · {i.test_relation === 'direct' ? 'calls it directly' : i.test_relation === 'imports_module' ? 'imports the module' : 'reaches it indirectly'}</div>
              </li>
            ))}</ul>
          ) : <p className="text-slate-500">No tests reach this code through the graph. Consider adding coverage.</p>
        )}
        {result && (group === 'files' || group === 'modules') && (
          <ul>{(group === 'files' ? result.files : result.modules).map((g) => (
            <li key={g.key} className="py-1 flex items-center gap-2 border-b border-slate-800/70">
              {group === 'files' ? (
                <button type="button" className="font-mono text-slate-200 truncate hover:underline" onClick={() => onSource(g.key)}>{g.label}</button>
              ) : <span className="font-mono text-slate-200 truncate">{g.label}</span>}
              <span className="ml-auto text-slate-500">{g.count} ({g.direct} direct)</span>
            </li>
          ))}</ul>
        )}
      </div>
    </aside>
  );
};
