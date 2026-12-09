import React, { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { languageFor, tokenize, TOKEN_CLASS } from './highlight';

export const HighlightedCode: React.FC<{ code: string; language?: string | null }> = ({ code, language }) => {
  const tokens = tokenize(code, languageFor(language));
  return (
    <>
      {tokens.map((t, i) =>
        t.kind === 'plain' ? <React.Fragment key={i}>{t.text}</React.Fragment> : (
          <span key={i} className={TOKEN_CLASS[t.kind]}>{t.text}</span>
        ),
      )}
    </>
  );
};

/** Fenced code block inside an answer: syntax highlighting, horizontal scroll, copy. */
export const CodeBlock: React.FC<{ code: string; language?: string }> = ({ code, language }) => {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  };
  return (
    <div className="my-2 rounded-lg border border-slate-800 bg-slate-950 overflow-hidden">
      <div className="flex items-center justify-between px-3 py-1 border-b border-slate-800 text-[10px] text-slate-500 font-mono">
        <span>{language || 'code'}</span>
        <button type="button" onClick={copy} className="flex items-center gap-1 hover:text-slate-300" aria-label="Copy code">
          {copied ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="p-3 overflow-x-auto text-[12px] leading-relaxed font-mono text-slate-200">
        <code><HighlightedCode code={code} language={language} /></code>
      </pre>
    </div>
  );
};
