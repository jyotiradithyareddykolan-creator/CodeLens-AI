import React, { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Github, Loader2, Network } from 'lucide-react';
import { apiErrorMessage, graphApi, repositoryApi } from '../services/api';
import { startGitHubSignIn, useAuth } from '../hooks/useAuth';
import { GraphNodeData, ImpactItem } from '../types';
import { GraphCanvas } from '../components/graph/GraphCanvas';
import { GraphStatusBanner } from '../components/graph/GraphStatusBanner';
import { GraphToolbar, GraphView, RELATIONSHIP_TYPES } from '../components/graph/GraphToolbar';
import { NodeDetailsPanel } from '../components/graph/NodeDetailsPanel';
import { ImpactPanel } from '../components/graph/ImpactPanel';
import { SourceDrawer } from '../components/graph/SourceDrawer';
import { OVERVIEW_LIMIT, splitKey } from '../components/graph/layout';

/**
 * Dependency Analysis. Deep-linkable state lives in the URL:
 * ?repo=<id>&path=<file>&symbol=<qualified name>&dir=up|down|both&depth=1-3&impact=1&idepth=1-6
 */
export const ImpactPage: React.FC = () => {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [selected, setSelected] = useState<GraphNodeData | null>(null);
  const [source, setSource] = useState<{ path: string; line?: number | null } | null>(null);
  const [level, setLevel] = useState<'module' | 'file'>('module');
  const [types, setTypes] = useState<string[]>(RELATIONSHIP_TYPES);
  const [showPossible, setShowPossible] = useState(false);

  const repositories = useQuery({ queryKey: ['repositories'], queryFn: repositoryApi.getRepositories, enabled: isAuthenticated });
  const indexed = useMemo(() => (repositories.data ?? []).filter((r) => r.is_indexed), [repositories.data]);
  const repoParam = params.get('repo');
  const repo = indexed.find((r) => r.id === repoParam) ?? (repoParam ? undefined : indexed[0]);
  const repoId = repo?.id ?? null;
  const path = params.get('path');
  const symbol = params.get('symbol');
  const direction = (params.get('dir') as GraphView['direction']) || 'both';
  const depth = Math.min(3, Math.max(1, Number(params.get('depth')) || 1));
  const impactOpen = params.get('impact') === '1';
  const impactDepth = Math.min(6, Math.max(1, Number(params.get('idepth')) || 3));
  const impactPossible = params.get('ipossible') !== '0';

  const update = (next: Record<string, string | null>) => {
    const p = new URLSearchParams(params);
    if (repoId && !p.get('repo')) p.set('repo', repoId);
    Object.entries(next).forEach(([k, v]) => (v === null ? p.delete(k) : p.set(k, v)));
    setParams(p);
  };

  const status = useQuery({
    queryKey: ['graph-status', repoId],
    queryFn: () => graphApi.status(repoId as string),
    enabled: Boolean(repoId),
    refetchInterval: (q) => (q.state.data?.status === 'building' ? 5000 : false),
  });
  // Every graph query is keyed by the graph commit: a rebuild never shows cached old data.
  const commit = status.data?.graph_commit_sha ?? '';
  const hasGraph = Boolean(status.data && status.data.status !== 'none');

  const overview = useQuery({
    queryKey: ['graph', repoId, commit, 'overview', level],
    queryFn: () => graphApi.overview(repoId as string, level, OVERVIEW_LIMIT),
    enabled: Boolean(repoId) && hasGraph && !path,
    staleTime: 60_000,
  });
  const neighborhood = useQuery({
    queryKey: ['graph', repoId, commit, 'neighborhood', path, symbol, direction, depth, types.join(','), showPossible],
    queryFn: () => graphApi.neighborhood(repoId as string, {
      path: path as string, qualifiedName: symbol, direction, depth, types, includePossible: showPossible,
    }),
    enabled: Boolean(repoId) && hasGraph && Boolean(path),
    staleTime: 60_000,
    retry: false,
  });
  const impact = useQuery({
    queryKey: ['graph', repoId, commit, 'impact', path, symbol, impactDepth, impactPossible],
    queryFn: () => graphApi.impact(repoId as string, [{ file_path: path as string, qualified_name: symbol }], {
      depth: impactDepth, includePossible: impactPossible,
    }),
    enabled: Boolean(repoId) && hasGraph && Boolean(path) && impactOpen,
    staleTime: 60_000,
    retry: false,
  });
  const rebuild = useMutation({
    mutationFn: () => graphApi.rebuild(repoId as string),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['graph-status', repoId] }),
  });

  const focus = (node: GraphNodeData) => {
    const { path: p, qualifiedName } = splitKey(node.key);
    setSelected(node);
    update({ path: node.file_path ?? p, symbol: node.kind === 'file' ? null : node.qualified_name ?? qualifiedName });
  };
  const openImpact = (node: GraphNodeData) => {
    setSelected(node);
    update({ path: node.file_path ?? node.key, symbol: node.kind === 'file' ? null : node.qualified_name ?? null, impact: '1' });
  };
  const highlighted = useMemo(
    () => (impactOpen && impact.data ? new Set([...impact.data.items, ...impact.data.tests].map((i) => i.node.key)) : undefined),
    [impactOpen, impact.data],
  );

  if (authLoading) return <Loader2 className="w-5 h-5 animate-spin text-slate-500" />;
  if (!isAuthenticated) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-8 text-center space-y-3">
        <p className="text-sm text-slate-300">Sign in with GitHub to explore repository dependencies.</p>
        <button type="button" onClick={startGitHubSignIn} className="inline-flex items-center gap-2 rounded bg-slate-100 text-slate-900 px-3 py-1.5 text-sm font-medium">
          <Github className="w-4 h-4" /> Sign in with GitHub
        </button>
      </div>
    );
  }

  const graph = path ? neighborhood.data : overview.data;
  const loading = path ? neighborhood.isLoading : overview.isLoading;
  const graphError = path ? neighborhood.error : overview.error;
  const view: GraphView = { level, direction, depth, types, showPossible };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white tracking-tight">Dependency Analysis</h2>
          <p className="text-sm text-slate-400 mt-1">
            Imports, calls and inheritance from the indexed code. Dashed edges are possible relationships, never confirmed calls.
          </p>
        </div>
        {indexed.length > 0 && (
          <select
            aria-label="Repository"
            value={repoId ?? ''}
            onChange={(e) => {
              setSelected(null);
              setSource(null);
              setParams(new URLSearchParams({ repo: e.target.value }));
            }}
            className="bg-slate-900 border border-slate-700 rounded px-2 py-1.5 text-sm text-slate-200"
          >
            {indexed.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
        )}
      </div>

      {repositories.isSuccess && indexed.length === 0 && (
        <div className="rounded-xl bg-slate-900 border border-slate-800 p-8 text-center space-y-2">
          <Network className="w-6 h-6 text-blue-400 mx-auto" />
          <p className="text-sm text-slate-300">No indexed repositories yet.</p>
          <Link to="/repositories" className="text-sm text-blue-400 hover:underline">Index a repository</Link>
        </div>
      )}
      {repoParam && repositories.isSuccess && !repo && <p className="text-sm text-red-300">Repository not found or not indexed.</p>}

      {repoId && (
        <>
          <GraphStatusBanner status={status.data} onRebuild={() => rebuild.mutate()} rebuilding={rebuild.isPending}
                             error={rebuild.isError ? apiErrorMessage(rebuild.error) : null} />
          {hasGraph && (
            <GraphToolbar
              repoId={repoId}
              graphCommit={commit}
              view={view}
              focused={Boolean(path)}
              onChange={(v) => {
                setLevel(v.level);
                setTypes(v.types);
                setShowPossible(v.showPossible);
                if (v.direction !== direction || v.depth !== depth) update({ dir: v.direction, depth: String(v.depth) });
              }}
              onPick={focus}
              onOverview={() => {
                setSelected(null);
                update({ path: null, symbol: null, impact: null });
              }}
            />
          )}
          {status.data?.status === 'none' && (
            <p className="text-sm text-slate-400">This repository has no dependency graph yet. Re-index it (or use Rebuild graph) to build one.</p>
          )}
          {hasGraph && (
            <div className="relative h-[calc(100vh-17rem)] min-h-[420px] rounded-xl bg-slate-900 border border-slate-800 flex overflow-hidden">
              <div className="relative flex-1 min-w-0">
                {loading && <div className="absolute inset-0 flex items-center justify-center"><Loader2 className="w-5 h-5 animate-spin text-slate-500" /></div>}
                {graphError && <p className="p-4 text-sm text-red-300">{apiErrorMessage(graphError, 'Could not load the graph.')}</p>}
                {graph && (
                  <GraphCanvas
                    nodes={graph.nodes}
                    edges={graph.edges}
                    center={path ? graph.center : null}
                    highlighted={highlighted}
                    showPossible={showPossible || impactOpen}
                    onSelect={setSelected}
                    onOpen={(n) => (n.kind === 'module' ? setSelected(n) : focus(n))}
                  />
                )}
                {graph && (graph.truncated || Object.keys(graph.hidden ?? {}).length > 0) && (
                  <div className="absolute right-2 top-2 text-[11px] bg-slate-950/90 border border-slate-800 rounded px-2 py-1 text-slate-400 space-x-2">
                    {graph.truncated && <span className="text-amber-300">Showing a bounded subset.</span>}
                    {Object.entries(graph.hidden ?? {}).map(([k, v]) => <span key={k}>{v} {k}</span>)}
                  </div>
                )}
                {source && repoId && (
                  <SourceDrawer repoId={repoId} path={source.path} line={source.line} graphCommit={commit} onClose={() => setSource(null)} />
                )}
              </div>
              {impactOpen && path ? (
                <ImpactPanel
                  result={impact.data}
                  loading={impact.isLoading}
                  error={impact.isError ? apiErrorMessage(impact.error) : null}
                  depth={impactDepth}
                  includePossible={impactPossible}
                  onOptions={(o) => update({ idepth: String(o.depth), ipossible: o.includePossible ? null : '0' })}
                  onSelect={(item: ImpactItem) => setSelected(item.node)}
                  onSource={(p, line) => setSource({ path: p, line })}
                  onClose={() => update({ impact: null })}
                />
              ) : selected ? (
                <NodeDetailsPanel
                  key={selected.key}
                  repoId={repoId}
                  graphCommit={commit}
                  node={selected}
                  onFocus={focus}
                  onImpact={openImpact}
                  onSource={(p, line) => setSource({ path: p, line })}
                />
              ) : null}
            </div>
          )}
        </>
      )}
    </div>
  );
};
