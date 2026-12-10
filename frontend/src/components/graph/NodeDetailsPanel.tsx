import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Code2, Crosshair, Loader2, Zap } from 'lucide-react';
import clsx from 'clsx';
import { apiErrorMessage, graphApi } from '../../services/api';
import { GraphNodeData, GraphRelation } from '../../types';

interface Props {
  repoId: string;
  graphCommit?: string | null;
  node: GraphNodeData;
  onFocus: (node: GraphNodeData) => void;
  onImpact: (node: GraphNodeData) => void;
  onSource: (path: string, line?: number | null) => void;
}

export const RESOLUTION_LABEL: Record<string, string> = {
  resolved: 'confirmed',
  inferred: 'possible (inferred)',
  ambiguous: 'possible (ambiguous)',
  unresolved: 'unresolved',
  external: 'external',
  dynamic: 'dynamic',
};

export const ResolutionBadge: React.FC<{ resolution: string }> = ({ resolution }) => (
  <span
    className={clsx(
      'text-[10px] rounded px-1 py-0.5 whitespace-nowrap',
      resolution === 'resolved' && 'bg-emerald-500/15 text-emerald-300',
      (resolution === 'inferred' || resolution === 'ambiguous') && 'bg-amber-500/15 text-amber-300',
      !['resolved', 'inferred', 'ambiguous'].includes(resolution) && 'bg-slate-700/50 text-slate-400',
    )}
  >
    {RESOLUTION_LABEL[resolution] ?? resolution}
  </span>
);

type Tab = 'callers' | 'callees' | 'dependents';

const RelationRow: React.FC<{ item: GraphRelation; onSource: Props['onSource']; onFocus: Props['onFocus'] }> = ({ item, onSource, onFocus }) => (
  <li className="py-1.5 border-b border-slate-800/70 last:border-0">
    <div className="flex items-center gap-2">
      {item.node ? (
        <button type="button" className="font-mono text-[12px] text-blue-300 hover:underline truncate text-left" onClick={() => onFocus(item.node as GraphNodeData)}>
          {item.node.label}
        </button>
      ) : (
        <span className="font-mono text-[12px] text-slate-300 truncate">{item.target_name}</span>
      )}
      <span className="ml-auto"><ResolutionBadge resolution={item.resolution} /></span>
    </div>
    <div className="text-[11px] text-slate-500 flex flex-wrap gap-x-2">
      {item.file_path && (
        <button type="button" className="font-mono hover:text-slate-300" onClick={() => onSource(item.file_path as string, item.line)}>
          {item.file_path}{item.line ? `:${item.line}` : ''}
        </button>
      )}
      {item.call_form && item.call_form !== 'call' && <span>{item.call_form}</span>}
      {item.depth > 1 && <span>depth {item.depth}</span>}
      {item.candidates && item.candidates.length > 0 && <span title={item.candidates.join('\n')}>{item.candidates.length} candidates</span>}
    </div>
  </li>
);

export const NodeDetailsPanel: React.FC<Props> = ({ repoId, graphCommit, node, onFocus, onImpact, onSource }) => {
  const isSymbol = Boolean(node.qualified_name) && node.kind !== 'file';
  const [tab, setTab] = useState<Tab>(isSymbol ? 'callers' : 'dependents');
  const activeTab: Tab = !isSymbol && tab === 'callers' ? 'dependents' : tab;
  const path = node.file_path ?? node.key;
  const relations = useQuery({
    queryKey: ['graph', repoId, graphCommit ?? '', activeTab, node.key],
    queryFn: () => {
      if (activeTab === 'callers') return graphApi.callers(repoId, path, node.qualified_name as string);
      if (activeTab === 'callees') return graphApi.callees(repoId, path, isSymbol ? node.qualified_name : null);
      return graphApi.dependents(repoId, path, 2);
    },
    enabled: node.kind !== 'module',
    staleTime: 60_000,
  });
  const tabs: Tab[] = isSymbol ? ['callers', 'callees'] : ['dependents', 'callees'];

  return (
    <aside className="w-80 shrink-0 border-l border-slate-800 bg-slate-950 flex flex-col min-h-0" aria-label="Node details">
      <div className="p-3 border-b border-slate-800 space-y-1">
        <div className="text-[10px] uppercase tracking-wide text-slate-500">{node.is_test ? `test ${node.kind}` : node.kind}</div>
        <div className="font-mono text-sm text-slate-100 break-all">{node.label}</div>
        {node.file_path && (
          <button type="button" className="font-mono text-[11px] text-slate-400 hover:text-slate-200 break-all text-left" onClick={() => onSource(node.file_path as string, node.start_line)}>
            {node.file_path}{node.start_line ? `:${node.start_line}-${node.end_line}` : ''}
          </button>
        )}
        {node.signature && <pre className="text-[11px] text-slate-400 whitespace-pre-wrap break-all font-mono">{node.signature}</pre>}
        {node.kind !== 'module' && (
          <div className="flex gap-2 pt-1">
            <button type="button" onClick={() => onFocus(node)} className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800">
              <Crosshair className="w-3 h-3" /> Focus
            </button>
            <button type="button" onClick={() => onImpact(node)} className="inline-flex items-center gap-1 rounded bg-blue-600/80 hover:bg-blue-600 px-2 py-1 text-[11px] text-white">
              <Zap className="w-3 h-3" /> Impact
            </button>
            {node.file_path && (
              <button type="button" onClick={() => onSource(node.file_path as string, node.start_line)} className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800">
                <Code2 className="w-3 h-3" /> Source
              </button>
            )}
          </div>
        )}
      </div>
      {node.kind === 'module' ? (
        <p className="p-3 text-xs text-slate-400">Module {node.label}: {node.member_count ?? 0} files. Search for a file in it to explore its relationships.</p>
      ) : (
        <>
          <div className="flex border-b border-slate-800 text-xs" role="tablist">
            {tabs.map((t) => (
              <button key={t} role="tab" aria-selected={activeTab === t} type="button" onClick={() => setTab(t)}
                      className={clsx('flex-1 py-2 capitalize', activeTab === t ? 'text-white border-b-2 border-blue-500' : 'text-slate-500 hover:text-slate-300')}>
                {t}
              </button>
            ))}
          </div>
          <div className="flex-1 overflow-auto p-3 text-xs">
            {relations.isLoading && <Loader2 className="w-4 h-4 animate-spin text-slate-500" />}
            {relations.isError && <p className="text-red-300">{apiErrorMessage(relations.error)}</p>}
            {relations.data && (
              <>
                <p className="text-slate-500 mb-1">
                  {relations.data.total} {activeTab}
                  {relations.data.total > relations.data.items.length && ` (showing ${relations.data.items.length})`}
                </p>
                {relations.data.items.length === 0 && <p className="text-slate-500">None found in the indexed code.</p>}
                <ul>{relations.data.items.map((item, i) => <RelationRow key={`${item.node?.key ?? item.target_name}-${item.line}-${i}`} item={item} onSource={onSource} onFocus={onFocus} />)}</ul>
              </>
            )}
          </div>
        </>
      )}
    </aside>
  );
};
