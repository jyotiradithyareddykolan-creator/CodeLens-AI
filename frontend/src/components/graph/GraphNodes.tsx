import React, { memo } from 'react';
import { Handle, Position, type NodeProps, type Node } from '@xyflow/react';
import { Box, Braces, FileCode2, FlaskConical, FolderTree, Layers } from 'lucide-react';
import clsx from 'clsx';
import { FlowNodeData } from './layout';

type Props = NodeProps<Node<FlowNodeData>>;

const Shell: React.FC<{
  data: FlowNodeData;
  icon: React.ReactNode;
  title: string;
  subtitle?: string | null;
  badge?: string | null;
}> = ({ data, icon, title, subtitle, badge }) => (
  <div
    className={clsx(
      'group flex h-[56px] w-[220px] items-center gap-2.5 rounded-md border bg-surface py-1.5 pl-2 pr-2.5 shadow-node transition-[opacity,border-color,box-shadow]',
      data.center
        ? 'border-accent shadow-[0_0_0_3px_rgb(var(--c-accent)/0.14)]'
        : data.highlighted
          ? 'border-warn/70 shadow-[0_0_0_3px_rgb(var(--c-warn)/0.12)]'
          : 'border-line-strong hover:border-ink-faint',
      data.dimmed && 'opacity-35',
    )}
    data-testid="graph-node"
    data-key={data.node.key}
    title={data.node.key}
  >
    <Handle type="target" position={Position.Left} className="!h-1.5 !w-1.5 !border-0 !bg-line-strong" />
    <span
      className={clsx(
        'grid h-8 w-8 shrink-0 place-items-center rounded border',
        data.center ? 'border-accent/30 bg-accent-soft text-accent' : 'border-line bg-sunken text-ink-muted group-hover:text-ink',
      )}
    >
      {icon}
    </span>
    <div className="min-w-0 flex-1">
      {/* Text only: labels come from repository code and are never rendered as HTML. */}
      <div className="truncate font-mono text-[12px] font-medium text-ink">{title}</div>
      {subtitle && <div className="truncate font-mono text-[10px] text-ink-faint">{subtitle}</div>}
    </div>
    {badge && <span className="self-start pt-0.5 font-mono text-[10px] text-ink-faint">{badge}</span>}
    <Handle type="source" position={Position.Right} className="!h-1.5 !w-1.5 !border-0 !bg-line-strong" />
  </div>
);

const location = (data: FlowNodeData) => {
  const n = data.node;
  return n.start_line ? `${n.file_path}:${n.start_line}` : n.file_path;
};

export const FileNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FileCode2 className="h-4 w-4" strokeWidth={1.75} />} title={data.node.label}
         subtitle={data.node.module} badge={data.node.language ?? null} />
));
FileNode.displayName = 'FileNode';

export const ModuleNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FolderTree className="h-4 w-4" strokeWidth={1.75} />} title={data.node.label}
         subtitle={data.clustered ? `${data.clustered} hidden nodes (clustered)` : data.node.member_count ? `${data.node.member_count} files` : null}
         badge={data.clustered ? 'cluster' : 'module'} />
));
ModuleNode.displayName = 'ModuleNode';

export const ClassNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<Box className="h-4 w-4" strokeWidth={1.75} />} title={data.node.label}
         subtitle={location(data)} badge={data.node.kind} />
));
ClassNode.displayName = 'ClassNode';

export const FunctionNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<Braces className="h-4 w-4" strokeWidth={1.75} />} title={data.node.label}
         subtitle={location(data)} badge={data.node.kind === 'method' ? 'method' : data.node.kind === 'function' ? 'fn' : data.node.kind} />
));
FunctionNode.displayName = 'FunctionNode';

export const TestNode = memo(({ data }: Props) => (
  <Shell data={data} icon={<FlaskConical className="h-4 w-4" strokeWidth={1.75} />} title={data.node.label}
         subtitle={location(data)} badge="test" />
));
TestNode.displayName = 'TestNode';

export const GroupNode = memo(({ data }: Props) => {
  const g = data.group;
  const n = g?.members.length ?? data.node.member_count ?? 0;
  const relation = g?.direction === 'out' ? `used by ${g.parentLabel}` : `depend on ${g?.parentLabel ?? ''}`;
  const hits = g?.highlightedMembers ? ` · ${g.highlightedMembers} affected` : '';
  return (
    <Shell data={data} icon={<Layers className="h-4 w-4" strokeWidth={1.75} />}
           title={`${data.node.label} (${n})`} subtitle={`${n} ${relation}${hits} · click to expand`} badge="group" />
  );
});
GroupNode.displayName = 'GroupNode';

export const nodeTypes = { file: FileNode, module: ModuleNode, class: ClassNode, function: FunctionNode, test: TestNode, siblings: GroupNode };
