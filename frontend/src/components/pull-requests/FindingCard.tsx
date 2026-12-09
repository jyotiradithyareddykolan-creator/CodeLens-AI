import React from 'react';
import { FileCode2 } from 'lucide-react';
import { Finding } from '../../types';
import { CATEGORY_LABEL, KindBadge, SeverityBadge, shortSha } from './labels';

const SOURCE_LABEL: Record<string, string> = {
  static_rule: 'Static rule',
  llm: 'AI reviewer (validated)',
  'static_rule+llm': 'Static rule + AI reviewer',
};

interface Props {
  finding: Finding;
  onOpenFile?: (finding: Finding) => void;
}

export const FindingCard: React.FC<Props> = ({ finding, onOpenFile }) => {
  const lines = finding.start_line === finding.end_line ? `${finding.start_line}` : `${finding.start_line}–${finding.end_line}`;
  return (
    <article className="rounded-lg border border-slate-800 bg-slate-900 p-4 space-y-2" data-testid="finding">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={finding.severity} />
        <KindBadge kind={finding.kind} />
        <span className="text-[10px] text-slate-500">{CATEGORY_LABEL[finding.category] ?? finding.category}</span>
        <span className="text-[10px] text-slate-500">· {finding.confidence_label} confidence</span>
        <span className="text-[10px] text-slate-500">· {SOURCE_LABEL[finding.source] ?? finding.source}</span>
      </div>
      <h4 className="text-sm font-semibold text-slate-100">{finding.title}</h4>
      <button type="button" onClick={() => onOpenFile?.(finding)}
        className="inline-flex items-center gap-1 text-[11px] font-mono text-blue-300 hover:text-blue-200">
        <FileCode2 className="w-3 h-3" />
        {finding.file_path}:{lines}
        <span className="text-slate-500">
          ({finding.side === 'base' ? 'base' : 'head'} {shortSha(finding.commit_sha)})
        </span>
      </button>
      <p className="text-xs text-slate-300 whitespace-pre-wrap">{finding.description}</p>
      {finding.snippet && (
        <pre className="text-[11px] font-mono bg-slate-950 border border-slate-800 rounded p-2 overflow-x-auto text-slate-300">
          {finding.snippet}
        </pre>
      )}
      {finding.suggestion && <p className="text-xs text-emerald-300/90">Suggestion: {finding.suggestion}</p>}
    </article>
  );
};
