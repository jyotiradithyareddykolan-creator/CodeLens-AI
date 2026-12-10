import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Network } from 'lucide-react';
import clsx from 'clsx';
import { AnalysisStats, GraphEvidenceStats, Impact } from '../../types';
import { shortSha } from './labels';

interface Props {
  repositoryId: string;
  impacts: Impact[];
  stats: AnalysisStats | null;
}

const TYPE_CLASS: Record<string, string> = {
  breaking: 'text-rose-300',
  direct: 'text-amber-200',
  indirect: 'text-slate-300',
  potential: 'text-slate-400 italic',
  test: 'text-emerald-300',
};

export function dependencyLink(repositoryId: string, path: string, symbol?: string | null): string {
  const p = new URLSearchParams({ repo: repositoryId, path, impact: '1' });
  if (symbol && symbol !== '<module>') p.set('symbol', symbol);
  return `/impact?${p.toString()}`;
}

/** PR report: relationships frozen with this analysis (graph call sites, dependents, tests, importers). */
/** Why graph evidence is not current, in words (older reports only know about stale files). */
export function graphFreshnessNotes(graph: GraphEvidenceStats): string[] {
  const notes: string[] = [];
  if (graph.stale_files?.length) notes.push(`${graph.stale_files.length} changed file(s) indexed at another version`);
  if (graph.graph_behind_index) notes.push('graph older than the indexed snapshot');
  if (graph.confidence === 'stale' && !notes.length) notes.push('some files indexed at another version');
  if (graph.indexing_pending) notes.push('newer indexing was pending');
  return notes;
}

export const PRImpactPanel: React.FC<Props> = ({ repositoryId, impacts, stats }) => {
  const [filter, setFilter] = useState<'all' | 'calls' | 'tests' | 'imports'>('all');
  const graph = stats?.graph;
  const rows = useMemo(() => impacts.filter((i) => {
    if (filter === 'calls') return i.relationship_kind && i.relationship_kind !== 'IMPORTS' && !i.is_test;
    if (filter === 'tests') return i.is_test;
    if (filter === 'imports') return i.relationship_kind === 'IMPORTS' || !i.relationship_kind;
    return true;
  }), [impacts, filter]);
  const sources = useMemo(() => {
    const seen = new Map<string, Impact>();
    impacts.forEach((i) => seen.set(`${i.source_file_path}::${i.source_symbol}`, i));
    return [...seen.values()].slice(0, 6);
  }, [impacts]);

  return (
    <section className="space-y-2" aria-label="Impact">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-white">Impact</h3>
        {graph?.used ? (
          <span className={clsx('text-[10px] rounded px-1.5 py-0.5', graph.confidence === 'current' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-amber-500/15 text-amber-300')}>
            dependency graph @ {shortSha(graph.commit)}{graphFreshnessNotes(graph).map((n) => ` · ${n}`).join('')}
          </span>
        ) : stats?.index?.indexed ? (
          <span className="text-[10px] rounded px-1.5 py-0.5 bg-slate-700/60 text-slate-300">imports only: {graph?.reason ?? 'no dependency graph'}</span>
        ) : null}
        {impacts.length > 0 && (
          <div className="ml-auto flex gap-1 text-[10px]" role="group" aria-label="Impact filter">
            {(['all', 'calls', 'tests', 'imports'] as const).map((f) => (
              <button key={f} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}
                      className={clsx('rounded px-1.5 py-0.5', filter === f ? 'bg-slate-700 text-white' : 'text-slate-500 hover:text-slate-300')}>
                {f}
              </button>
            ))}
          </div>
        )}
      </div>
      {graph?.used && (
        <p className="text-[11px] text-slate-400">
          {graph.call_sites} confirmed call site(s), {graph.possible_call_sites} possible (inferred or ambiguous, not confirmed),{' '}
          {graph.indirect_dependents} indirect dependent(s), {graph.tests_reaching} test(s) reaching the changed code
          {graph.possible_tests_reaching ? ` (+${graph.possible_tests_reaching} only through possible paths)` : ''},{' '}
          {graph.untested_callers} caller(s) no test calls.{graph.truncated ? ' Truncated at the analysis limits.' : ''}
        </p>
      )}
      {stats?.regression_explanation && <p className="text-xs text-slate-300">{stats.regression_explanation}</p>}
      {impacts.length === 0 ? (
        <p className="text-xs text-slate-500">
          {stats?.index?.indexed ? 'No indexed code depends on the changed symbols.' : 'Index the repository to see which code depends on the changed files.'}
        </p>
      ) : (
        <div className="rounded-xl border border-slate-800 overflow-x-auto">
          <table className="w-full text-left text-[11px]">
            <thead className="bg-slate-900 text-slate-400">
              <tr>
                <th className="px-3 py-2 font-medium">Changed</th>
                <th className="px-3 py-2 font-medium">Affected</th>
                <th className="px-3 py-2 font-medium">Relationship</th>
                <th className="px-3 py-2 font-medium">Impact</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800 font-mono">
              {rows.map((i, n) => (
                <tr key={n} className="text-slate-300 align-top" title={i.description ?? undefined}>
                  <td className="px-3 py-1.5">{i.source_file_path} · {i.source_symbol}</td>
                  <td className="px-3 py-1.5">
                    {i.affected_symbol !== '<module>' && <span className="text-slate-100">{i.affected_symbol}</span>}
                    <div className="text-slate-500">{i.affected_file_path}{i.source_line ? `:${i.source_line}` : ''}</div>
                  </td>
                  <td className="px-3 py-1.5 text-slate-400">
                    {(i.relationship_kind ?? 'IMPORTS').toLowerCase().replace('_', ' ')}
                    {i.depth && i.depth > 1 ? ` · depth ${i.depth}` : ''}
                    {i.resolution && i.resolution !== 'resolved' ? ` · ${i.resolution} (possible)` : ''}
                    {i.stale ? ' · stale' : ''}
                  </td>
                  <td className={clsx('px-3 py-1.5', TYPE_CLASS[i.impact_type] ?? 'text-slate-400')}>{i.impact_type}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {sources.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <Network className="w-3.5 h-3.5 text-blue-400" />
          <span className="text-slate-500">Explore in Dependency Analysis:</span>
          {sources.map((s) => (
            <Link key={`${s.source_file_path}::${s.source_symbol}`} to={dependencyLink(repositoryId, s.source_file_path, s.source_symbol)}
                  className="font-mono text-blue-400 hover:underline">
              {s.source_symbol === '<module>' ? s.source_file_path : s.source_symbol}
            </Link>
          ))}
        </div>
      )}
      {stats?.index?.indexed && !stats.index.matches_merge_base && (
        <p className="text-[10px] text-slate-500">The index is at {shortSha(stats.index.commit)}, not the PR&apos;s merge base; graph and importer data may be slightly stale.</p>
      )}
    </section>
  );
};
