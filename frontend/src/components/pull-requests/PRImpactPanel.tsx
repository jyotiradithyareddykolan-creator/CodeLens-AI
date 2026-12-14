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
  breaking: 'text-bad',
  direct: 'text-warn',
  indirect: 'text-ink-soft',
  potential: 'text-ink-muted italic',
  test: 'text-ok',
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
    <section className="space-y-3" aria-label="Impact">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="section-title">Impact</h2>
        {graph?.used ? (
          <span className={clsx('badge', graph.confidence === 'current' ? 'badge-ok' : 'badge-warn')}>
            dependency graph @ {shortSha(graph.commit)}{graphFreshnessNotes(graph).map((n) => ` · ${n}`).join('')}
          </span>
        ) : stats?.index?.indexed ? (
          <span className="badge">imports only: {graph?.reason ?? 'no dependency graph'}</span>
        ) : null}
        {impacts.length > 0 && (
          <div className="segmented ml-auto" role="group" aria-label="Impact filter">
            {(['all', 'calls', 'tests', 'imports'] as const).map((f) => (
              <button key={f} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {f}
              </button>
            ))}
          </div>
        )}
      </div>
      {graph?.used && (
        <p className="text-xs text-ink-muted">
          {graph.call_sites} confirmed call site(s), {graph.possible_call_sites} possible (inferred or ambiguous, not confirmed),{' '}
          {graph.indirect_dependents} indirect dependent(s), {graph.tests_reaching} test(s) reaching the changed code
          {graph.possible_tests_reaching ? ` (+${graph.possible_tests_reaching} only through possible paths)` : ''},{' '}
          {graph.untested_callers} caller(s) no test calls.{graph.truncated ? ' Truncated at the analysis limits.' : ''}
        </p>
      )}
      {stats?.regression_explanation && <p className="text-xs text-ink-soft">{stats.regression_explanation}</p>}
      {impacts.length === 0 ? (
        <p className="text-sm text-ink-muted">
          {stats?.index?.indexed ? 'No indexed code depends on the changed symbols.' : 'Index the repository to see which code depends on the changed files.'}
        </p>
      ) : (
        <div className="panel overflow-x-auto">
          <table className="data-table text-xs [&_td]:py-2">
            <thead>
              <tr>
                <th className="pl-4">Changed</th>
                <th>Affected</th>
                <th>Relationship</th>
                <th className="pr-4">Impact</th>
              </tr>
            </thead>
            <tbody className="font-mono text-[12px]">
              {rows.map((i, n) => (
                <tr key={n} className="text-ink-soft align-top" title={i.description ?? undefined}>
                  <td className="pl-4">{i.source_file_path} · {i.source_symbol}</td>
                  <td>
                    {i.affected_symbol !== '<module>' && <span className="text-ink">{i.affected_symbol}</span>}
                    <div className="text-ink-faint">{i.affected_file_path}{i.source_line ? `:${i.source_line}` : ''}</div>
                  </td>
                  <td className="font-sans text-ink-muted">
                    {(i.relationship_kind ?? 'IMPORTS').toLowerCase().replace('_', ' ')}
                    {i.depth && i.depth > 1 ? ` · depth ${i.depth}` : ''}
                    {i.resolution && i.resolution !== 'resolved' ? ` · ${i.resolution} (possible)` : ''}
                    {i.stale ? ' · stale' : ''}
                  </td>
                  <td className={clsx('pr-4 font-sans', TYPE_CLASS[i.impact_type] ?? 'text-ink-muted')}>{i.impact_type}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {sources.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Network className="h-3.5 w-3.5 text-ink-faint" />
          <span className="text-ink-faint">Explore in Dependency Analysis:</span>
          {sources.map((s) => (
            <Link key={`${s.source_file_path}::${s.source_symbol}`} to={dependencyLink(repositoryId, s.source_file_path, s.source_symbol)}
                  className="link font-mono">
              {s.source_symbol === '<module>' ? s.source_file_path : s.source_symbol}
            </Link>
          ))}
        </div>
      )}
      {stats?.index?.indexed && !stats.index.matches_merge_base && (
        <p className="text-xs text-ink-faint">The index is at {shortSha(stats.index.commit)}, not the PR&apos;s merge base; graph and importer data may be slightly stale.</p>
      )}
    </section>
  );
};
