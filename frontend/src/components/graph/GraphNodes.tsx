import React, { memo } from 'react';
import { Handle, Position, type NodeProps, type Node } from '@xyflow/react';
import { Box, Braces, FileCode2, FlaskConical, FolderTree, Layers } from 'lucide-react';
import clsx from 'clsx';
import { FlowNodeData } from './layout';

type Props = NodeProps<Node<FlowNodeData>>;

const Shell: React.FC<{
  data: FlowNodeData;
  icon: React.ReactNode;
  accent: string;
  title: string;
  subtitle?: string | null;
  badge?: string | null;
}> = ({ data, icon, accent, title, subtitle, badge }) => (
  <div
    className={clsx(
      'w-[220px] h-[56px] rounded-lg border bg-slate-900 px-2.5 py-1.5 flex items-center gap-2 shadow transition-opacity',
      data.center ? 'border-white ring-2 ring-blue-500/60' : data.highlighted ? 'border-amber-400' : 'border-slate-700',
      data.dimmed && 'opacity-35',
    )}
    data-testid="graph-node"
    data-key={data.node.key}
    title={data.node.key}
  >
    <Handle type="target" position={Position.Left} className="!bg-slate-500 !w-1.5 !h-1.5 !border-0" />
    <span className={clsx('shrink-0', accent)}>{icon}</span>
    <div className="min-w-0 flex-1">
      {/* Text only: labels come from repository code and are never rendered as HTML. */}
      <div className="text-[12px] font-mono text-slate-100 truncate">{title}</div>
      {subtitle && <div className="text-[10px] text-slate-500 truncate">{subtitle}</div>}
    </div>
    {badge && <span className="shrink-0 text-[9px] uppercase tracking-wide rounded px-1 py-0.5 bg-slate-800 text-slate-400">{badge}</span>}
    <Handle type="source" position={Position.Right} className="!bg-slate-500 !w-1.5 !h-1.5 !border-0" />
  </div>
);

const location = (data: FlowNodeData) => {
  const n = data.node;
  return n.start_line ? `${n.file_path}:${n.start_line}` : n.file_path;
};

export const FileNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FileCode2 className="w-4 h-4" />} accent="text-violet-400" title={data.node.label}
         subtitle={data.node.module} badge={data.node.language ?? null} />
));
FileNode.displayName = 'FileNode';

export const ModuleNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FolderTree className="w-4 h-4" />} accent="text-slate-300" title={data.node.label}
         subtitle={data.clustered ? `${data.clustered} hidden nodes (clustered)` : data.node.member_count ? `${data.node.member_count} files` : null}
         badge={data.clustered ? 'cluster' : 'module'} />
));
ModuleNode.displayName = 'ModuleNode';

export const ClassNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<Box className="w-4 h-4" />} accent="text-amber-400" title={data.node.label}
         subtitle={location(data)} badge={data.node.kind} />
));
ClassNode.displayName = 'ClassNode';

export const FunctionNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<Braces className="w-4 h-4" />} accent="text-blue-400" title={data.node.label}
         subtitle={location(data)} badge={data.node.kind === 'method' ? 'method' : data.node.kind === 'function' ? 'fn' : data.node.kind} />
));
FunctionNode.displayName = 'FunctionNode';

export const TestNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FlaskConical className="w-4 h-4" />} accent="text-emerald-400" title={data.node.label}
         subtitle={location(data)} badge="test" />
));
TestNode.displayName = 'TestNode';

export const GroupNode = memo(({ data }: Props) => {
  const g = data.group;
  const n = g?.members.length ?? data.node.member_count ?? 0;
  const relation = g?.direction === 'out' ? `used by ${g.parentLabel}` : `depend on ${g?.parentLabel ?? ''}`;
  const hits = g?.highlightedMembers ? ` · ${g.highlightedMembers} affected` : '';
  return (
    <Shell data={data} icon={<Layers className="w-4 h-4" />} accent={data.node.is_test ? 'text-emerald-400' : 'text-sky-300'}
           title={`${data.node.label} (${n})`} subtitle={`${n} ${relation}${hits} · click to expand`} badge="group" />
  );
});
GroupNode.displayName = 'GroupNode';

export const nodeTypes = { file: FileNode, module: ModuleNode, class: ClassNode, function: FunctionNode, test: TestNode, siblings: GroupNode };
