import React, { useEffect, useMemo, useState } from 'react';
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { GraphEdgeData, GraphNodeData } from '../../types';
import { nodeTypes } from './GraphNodes';
import { EDGE_STYLE, MAX_RENDERED_NODES, clusterByModule, groupSiblings, isGroupKey, layoutGraph } from './layout';

interface Props {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  center?: string | null;
  highlighted?: Set<string>;
  showPossible?: boolean;
  onSelect: (node: GraphNodeData) => void;
  onOpen?: (node: GraphNodeData) => void;
}

/**
 * React Flow canvas: dagre layout. Crowded sibling sets (many callers / callees of one node)
 * are grouped by file into expandable group nodes; above MAX_RENDERED_NODES the least-connected
 * remaining nodes are clustered by module.
 */
export const GraphCanvas: React.FC<Props> = ({ nodes, edges, center, highlighted, showPossible = true, onSelect, onOpen }) => {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  useEffect(() => setExpanded(new Set()), [nodes, center]); // a new neighbourhood starts collapsed

  const grouped = useMemo(() => groupSiblings(nodes, edges, { center, expanded }), [nodes, edges, center, expanded]);
  const clustered = useMemo(
    () => clusterByModule(grouped.nodes, grouped.edges, MAX_RENDERED_NODES, center ? [center] : []),
    [grouped, center],
  );
  const layout = useMemo(
    () => layoutGraph(clustered.nodes, clustered.edges, { center, highlighted, showPossible, groups: grouped.groups }),
    [clustered, center, highlighted, showPossible, grouped.groups],
  );
  const byKey = useMemo(() => new Map(clustered.nodes.map((n) => [n.key, n])), [clustered.nodes]);
  const clusterCount = Object.keys(clustered.clusters).length;
  const groupList = Object.values(grouped.groups);
  const collapsedCount = groupList.filter((g) => !expanded.has(g.key)).length;
  const toggle = (key: string) => setExpanded((prev) => {
    const next = new Set(prev);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });

  if (!nodes.length) {
    return <div className="h-full flex items-center justify-center text-sm text-slate-500">Nothing to show for this selection.</div>;
  }
  return (
    <div className="relative h-full w-full" data-testid="graph-canvas">
      <ReactFlowProvider>
        <ReactFlow
          // Re-fit when the drawn set changes (a group expanded / collapsed).
          key={layout.nodes.length}
          nodes={layout.nodes}
          edges={layout.edges}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={{ maxZoom: 1 }}
          minZoom={0.1}
          nodesConnectable={false}
          nodesDraggable
          elementsSelectable
          onNodeClick={(_, n) => {
            if (isGroupKey(n.id)) return toggle(n.id);
            const node = byKey.get(n.id);
            if (node && !node.key.startsWith('cluster:')) onSelect(node);
          }}
          onNodeDoubleClick={(_, n) => {
            const node = byKey.get(n.id);
            if (node && onOpen && !node.key.startsWith('cluster:') && !isGroupKey(node.key)) onOpen(node);
          }}
          proOptions={{ hideAttribution: true }}
          colorMode="dark"
        >
          <Background gap={20} color="#1e293b" />
          <Controls showInteractive={false} />
          <MiniMap pannable zoomable nodeColor={(n) => (n.data as { center?: boolean }).center ? '#3b82f6' : '#334155'} maskColor="rgba(2,6,23,0.7)" />
        </ReactFlow>
      </ReactFlowProvider>
      {groupList.length > 0 && (
        <div className="absolute left-2 top-2 max-w-[60%] flex flex-wrap items-center gap-1.5 text-[10px] bg-slate-950/90 border border-slate-800 rounded px-2 py-1"
             data-testid="group-controls">
          <span className="text-slate-400">
            {nodes.length} nodes · {groupList.length} file group{groupList.length === 1 ? '' : 's'} ({collapsedCount} collapsed)
          </span>
          {collapsedCount > 0 && (
            <button type="button" className="text-sky-300 hover:underline" onClick={() => setExpanded(new Set(groupList.map((g) => g.key)))}>
              Expand all
            </button>
          )}
          {expanded.size > 0 && (
            <button type="button" className="text-sky-300 hover:underline" onClick={() => setExpanded(new Set())}>Collapse all</button>
          )}
          {groupList.filter((g) => expanded.has(g.key)).map((g) => (
            <button key={g.key} type="button" onClick={() => toggle(g.key)} aria-label={`Collapse ${g.file}`}
                    className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300 hover:bg-slate-700">
              {g.file.split('/').pop()} ({g.members.length}) ×
            </button>
          ))}
        </div>
      )}
      <div className="absolute left-2 bottom-2 flex flex-wrap gap-2 text-[10px] bg-slate-950/80 rounded px-2 py-1 pointer-events-none">
        {Object.entries(EDGE_STYLE).filter(([type]) => edges.some((e) => e.type === type)).map(([type, s]) => (
          <span key={type} className="flex items-center gap-1 text-slate-400">
            <span className="inline-block w-4 h-0.5" style={{ background: s.stroke }} />
            {s.label}
          </span>
        ))}
        {edges.some((e) => e.possible) && <span className="text-slate-400">- - - possible (inferred / ambiguous)</span>}
        {clusterCount > 0 && <span className="text-amber-300">{nodes.length} nodes: some grouped into {clusterCount} module clusters</span>}
      </div>
    </div>
  );
};
