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

/** How strongly a change is likely to reach this item, from the ranking score. */
function strength(score: number): { level: 1 | 2 | 3; label: string; tone: string } {
  if (score >= 1) return { level: 3, label: 'Strong link', tone: 'bg-bad' };
  if (score >= 0.5) return { level: 2, label: 'Moderate link', tone: 'bg-warn' };
  return { level: 1, label: 'Weak link', tone: 'bg-ink-faint' };
}

const StrengthMeter: React.FC<{ score: number }> = ({ score }) => {
  const s = strength(score);
  return (
    <span className="flex items-center gap-1.5" title={`${s.label} (score ${score.toFixed(2)})`}>
      <span aria-hidden className="flex gap-0.5">
        {[1, 2, 3].map((i) => (
          <span key={i} className={`h-2.5 w-1 rounded-[1px] ${i <= s.level ? s.tone : 'bg-line'}`} />
        ))}
      </span>
      <span className="num w-8 text-right font-mono text-[10px] text-ink-muted">{score.toFixed(2)}</span>
    </span>
  );
};

const ItemRow: React.FC<{ item: ImpactItem; onSelect: Props['onSelect'] }> = ({ item, onSelect }) => (
  <li>
    <button type="button" className="group -mx-2 w-[calc(100%+1rem)] rounded-md px-2 py-2.5 text-left transition-colors hover:bg-sunken" onClick={() => onSelect(item)}>
      <div className="flex items-center gap-2">
        <span className="truncate font-mono text-[12px] font-medium text-ink">{item.node.label}</span>
        {item.possible && <ResolutionBadge resolution={item.resolution === 'resolved' ? 'inferred' : item.resolution} />}
        <span className="ml-auto shrink-0"><StrengthMeter score={item.score} /></span>
      </div>
      <div className="mt-0.5 flex items-center gap-1.5 truncate font-mono text-[10.5px] text-ink-faint">
        <span className="truncate">{item.node.file_path}</span>
        <span className="shrink-0 font-sans text-2xs">{item.direct ? 'direct' : `depth ${item.depth}`}</span>
      </div>
      {item.via.length > 0 && (
        <div className="mt-1 truncate font-mono text-[10.5px] text-ink-muted" title={item.via.map((v) => v.name ?? v.target).join(' → ')}>
          {item.via.map((v) => v.name ?? v.target.split('::').pop()).join(' → ')}
        </div>
      )}
      {/* Plain text: explanations quote code identifiers and are never rendered as HTML. */}
      <div className="mt-1 line-clamp-2 text-xs leading-5 text-ink-muted" title={item.explanation}>{item.explanation}</div>
    </button>
  </li>
);

const GroupHeading: React.FC<{ children: React.ReactNode; count: number }> = ({ children, count }) => (
  <p className="mb-0.5 mt-3 flex items-center justify-between text-2xs font-medium text-ink-muted first:mt-0">
    <span>{children}</span>
    <span className="num font-normal text-ink-faint">{count}</span>
  </p>
);

/** Ranked "what may be affected" list. A dependency means code may be affected, not that it breaks. */
export const ImpactPanel: React.FC<Props> = ({ result, loading, error, depth, includePossible, onOptions, onSelect, onSource, onClose }) => {
  const [group, setGroup] = useState<'items' | 'files' | 'modules' | 'tests'>('items');
  return (
    <aside className="flex min-h-0 w-96 shrink-0 animate-slide-in-right flex-col border-l border-line bg-surface" aria-label="Change impact">
      <div className="space-y-3 border-b border-line p-4">
        <div className="flex items-center justify-between">
          <h3 className="section-title">Change impact</h3>
          <button type="button" aria-label="Close impact" onClick={onClose} className="btn btn-ghost btn-icon btn-sm -mr-1.5"><X /></button>
        </div>
        {result && (
          <>
            <p className="text-xs text-ink-muted">
              If <span className="font-mono font-medium text-ink">{result.targets.map((t) => t.label).join(', ')}</span> changes:{' '}
              {result.counts.direct ?? 0} direct, {result.counts.indirect ?? 0} indirect, {result.counts.tests ?? 0} tests
              {result.counts.possible ? `, ${result.counts.possible} possible` : ''}.
            </p>
            <dl aria-hidden className="grid grid-cols-4 overflow-hidden rounded-md border border-line bg-sunken">
              {([['Direct', result.counts.direct], ['Indirect', result.counts.indirect], ['Tests', result.counts.tests], ['Possible', result.counts.possible]] as const).map(([name, value], i) => (
                <div key={name} className={`px-2.5 py-2 ${i ? 'border-l border-line' : ''}`}>
                  <dt className="text-[10.5px] text-ink-muted">{name}</dt>
                  <dd className="num font-display text-base font-semibold text-ink">{value ?? 0}</dd>
                </div>
              ))}
            </dl>
          </>
        )}
        <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted">
          <label className="flex items-center gap-1">
            Depth
            <select aria-label="Impact depth" value={depth} onChange={(e) => onOptions({ depth: Number(e.target.value), includePossible })}
                    className="input h-7 w-auto text-xs">
              {[1, 2, 3, 4, 5, 6].map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-1">
            <input type="checkbox" className="accent-[rgb(var(--c-accent))]" checked={includePossible} onChange={(e) => onOptions({ depth, includePossible: e.target.checked })} />
            Include possible relationships
          </label>
        </div>
        <div className="segmented" role="tablist">
          {(['items', 'files', 'modules', 'tests'] as const).map((g) => (
            <button key={g} type="button" role="tab" aria-selected={group === g} onClick={() => setGroup(g)}
                    className={group === g ? 'is-active' : undefined}>
              {g === 'items' ? 'Symbols' : g[0].toUpperCase() + g.slice(1)}
            </button>
          ))}
        </div>
      </div>
      <div className="flex-1 space-y-2 overflow-auto px-4 py-3 text-xs">
        {loading && <p className="flex items-center gap-2 text-ink-muted" role="status"><Loader2 className="h-4 w-4 animate-spin" /> Tracing dependents…</p>}
        {error && <p className="callout callout-bad text-xs" role="alert"><AlertTriangle />{error}</p>}
        {result?.truncated && (
          <p className="callout callout-warn text-xs"><AlertTriangle /> Truncated at the analysis limits ({result.limits.max_nodes} nodes / {result.limits.max_edges} edges).</p>
        )}
        {result && result.cycles.length > 0 && (
          <p className="callout callout-warn text-xs"><AlertTriangle /><span>Circular dependency: <span className="font-mono">{result.cycles[0].join(' → ')}</span></span></p>
        )}
        {result && group === 'items' && (
          result.items.length ? (
            <div>
              {[{ title: 'Directly affected', items: result.items.filter((i) => i.direct) },
                { title: 'Further away', items: result.items.filter((i) => !i.direct) }]
                .filter((g) => g.items.length > 0)
                .map((g) => (
                  <section key={g.title}>
                    <GroupHeading count={g.items.length}>{g.title}</GroupHeading>
                    <ul className="divide-y divide-line/70">{g.items.map((i) => <ItemRow key={i.node.key} item={i} onSelect={onSelect} />)}</ul>
                  </section>
                ))}
            </div>
          ) : <p className="py-6 text-center text-ink-muted">No dependents found in the indexed code.</p>
        )}
        {result && group === 'tests' && (
          result.tests.length ? (
            <ul>{result.tests.map((i) => (
              <li key={i.node.key} className="border-b border-line/70 last:border-0">
                <button type="button" className="group -mx-2 flex w-[calc(100%+1rem)] items-start gap-2.5 rounded-md px-2 py-2.5 text-left transition-colors hover:bg-sunken"
                        onClick={() => onSource(i.node.file_path ?? '', i.node.start_line)}>
                  <FlaskConical className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ok" />
                  <span className="min-w-0">
                    <span className="block truncate font-mono text-[12px] font-medium text-ink">{i.node.label}</span>
                    <span className="block truncate text-2xs text-ink-faint">{i.node.file_path} · {i.test_relation === 'direct' ? 'calls it directly' : i.test_relation === 'imports_module' ? 'imports the module' : 'reaches it indirectly'}</span>
                  </span>
                </button>
              </li>
            ))}</ul>
          ) : <p className="callout callout-warn text-xs"><AlertTriangle /><span>No tests reach this code through the graph. Consider adding coverage.</span></p>
        )}
        {result && (group === 'files' || group === 'modules') && (
          <ul className="divide-y divide-line/70">{(() => {
            const groups = group === 'files' ? result.files : result.modules;
            const max = Math.max(1, ...groups.map((g) => g.count));
            return groups.map((g) => (
              <li key={g.key} className="py-2">
                <div className="flex items-center gap-2">
                  {group === 'files' ? (
                    <button type="button" className="truncate font-mono text-[12px] text-ink hover:underline" onClick={() => onSource(g.key)}>{g.label}</button>
                  ) : <span className="truncate font-mono text-[12px] text-ink">{g.label}</span>}
                  <span className="num ml-auto shrink-0 text-ink-muted">{g.count} ({g.direct} direct)</span>
                </div>
                <div aria-hidden className="mt-1.5 flex h-1 overflow-hidden rounded-full bg-line">
                  <span className="h-full bg-warn" style={{ width: `${(g.direct / max) * 100}%` }} />
                  <span className="h-full bg-ink-faint/60" style={{ width: `${((g.count - g.direct) / max) * 100}%` }} />
                </div>
              </li>
            ));
          })()}</ul>
        )}
      </div>
    </aside>
  );
};
