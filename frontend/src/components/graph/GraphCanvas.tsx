import React, { useMemo } from 'react';
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { GraphEdgeData, GraphNodeData } from '../../types';
import { nodeTypes } from './GraphNodes';
import { EDGE_STYLE, MAX_RENDERED_NODES, clusterByModule, layoutGraph } from './layout';

interface Props {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  center?: string | null;
  highlighted?: Set<string>;
  showPossible?: boolean;
  onSelect: (node: GraphNodeData) => void;
  onOpen?: (node: GraphNodeData) => void;
}

/** React Flow canvas: dagre layout, module clustering above MAX_RENDERED_NODES. */
export const GraphCanvas: React.FC<Props> = ({ nodes, edges, center, highlighted, showPossible = true, onSelect, onOpen }) => {
  const clustered = useMemo(() => clusterByModule(nodes, edges, MAX_RENDERED_NODES, center ? [center] : []), [nodes, edges, center]);
  const layout = useMemo(
    () => layoutGraph(clustered.nodes, clustered.edges, { center, highlighted, showPossible }),
    [clustered, center, highlighted, showPossible],
  );
  const byKey = useMemo(() => new Map(clustered.nodes.map((n) => [n.key, n])), [clustered.nodes]);
  const clusterCount = Object.keys(clustered.clusters).length;

  if (!nodes.length) {
    return <div className="h-full flex items-center justify-center text-sm text-slate-500">Nothing to show for this selection.</div>;
  }
  return (
    <div className="relative h-full w-full" data-testid="graph-canvas">
      <ReactFlowProvider>
        <ReactFlow
          nodes={layout.nodes}
          edges={layout.edges}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.1}
          nodesConnectable={false}
          nodesDraggable
          elementsSelectable
          onNodeClick={(_, n) => {
            const node = byKey.get(n.id);
            if (node && !node.key.startsWith('cluster:')) onSelect(node);
          }}
          onNodeDoubleClick={(_, n) => {
            const node = byKey.get(n.id);
            if (node && onOpen && !node.key.startsWith('cluster:')) onOpen(node);
          }}
          proOptions={{ hideAttribution: true }}
          colorMode="dark"
        >
          <Background gap={20} color="#1e293b" />
          <Controls showInteractive={false} />
          <MiniMap pannable zoomable nodeColor={(n) => (n.data as { center?: boolean }).center ? '#3b82f6' : '#334155'} maskColor="rgba(2,6,23,0.7)" />
        </ReactFlow>
      </ReactFlowProvider>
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
