import React, { useEffect, useMemo, useState } from 'react';
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { GraphEdgeData, GraphNodeData } from '../../types';
import { useTheme } from '../../theme';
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
  const theme = useTheme();
  // The minimap draws SVG attributes, which cannot read CSS variables: resolve them per theme.
  const colors = useMemo(() => {
    const css = getComputedStyle(document.documentElement);
    const rgb = (name: string, alpha = 1) => `rgb(${css.getPropertyValue(name).trim()} / ${alpha})`;
    return { node: rgb('--c-line-strong'), center: rgb('--c-accent'), mask: rgb('--c-canvas', 0.6) };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme]);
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
    return <div className="flex h-full items-center justify-center text-sm text-ink-muted">Nothing to show for this selection.</div>;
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
          colorMode={theme}
        >
          <Background gap={20} size={1.2} color="rgb(var(--c-line-strong))" />
          <Controls showInteractive={false} position="top-right" />
          <MiniMap pannable zoomable nodeBorderRadius={3} nodeColor={(n) => ((n.data as { center?: boolean }).center ? colors.center : colors.node)} maskColor={colors.mask} />
        </ReactFlow>
      </ReactFlowProvider>
      {groupList.length > 0 && (
        <div className="popover absolute left-3 top-3 flex max-w-[60%] flex-wrap items-center gap-1.5 px-2 py-1 text-2xs"
             data-testid="group-controls">
          <span className="text-ink-muted">
            {nodes.length} nodes · {groupList.length} file group{groupList.length === 1 ? '' : 's'} ({collapsedCount} collapsed)
          </span>
          {collapsedCount > 0 && (
            <button type="button" className="link" onClick={() => setExpanded(new Set(groupList.map((g) => g.key)))}>
              Expand all
            </button>
          )}
          {expanded.size > 0 && (
            <button type="button" className="link" onClick={() => setExpanded(new Set())}>Collapse all</button>
          )}
          {groupList.filter((g) => expanded.has(g.key)).map((g) => (
            <button key={g.key} type="button" onClick={() => toggle(g.key)} aria-label={`Collapse ${g.file}`}
                    className="rounded-sm bg-raised px-1.5 py-0.5 text-ink-soft hover:bg-line">
              {g.file.split('/').pop()} ({g.members.length}) ×
            </button>
          ))}
        </div>
      )}
      <div className="pointer-events-none absolute bottom-3 left-3 flex max-w-[calc(100%-15rem)] flex-wrap gap-x-3.5 gap-y-1 rounded-md border border-line bg-surface/90 px-2.5 py-1.5 text-2xs shadow-press backdrop-blur-sm">
        {Object.entries(EDGE_STYLE).filter(([type]) => edges.some((e) => e.type === type)).map(([type, s]) => (
          <span key={type} className="flex items-center gap-1 text-ink-muted">
            <span className="inline-block h-[2px] w-4 rounded-full" style={{ background: s.stroke }} />
            {s.label}
          </span>
        ))}
        {edges.some((e) => e.possible) && (
          <span className="flex items-center gap-1 text-ink-muted">
            <span className="inline-block w-4 border-t-2 border-dashed border-ink-faint" />possible (inferred / ambiguous)
          </span>
        )}
        {clusterCount > 0 && <span className="text-warn">{nodes.length} nodes: some grouped into {clusterCount} module clusters</span>}
      </div>
    </div>
  );
};
