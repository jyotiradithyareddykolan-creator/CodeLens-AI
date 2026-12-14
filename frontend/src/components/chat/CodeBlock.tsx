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
    <div className="my-4 overflow-hidden rounded-md border border-line bg-sunken">
      <div className="flex h-8 items-center justify-between border-b border-line px-3 text-2xs text-ink-muted">
        <span className="inline-flex items-center gap-1.5 font-mono">
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-line-strong" />
          {language || 'code'}
        </span>
        <button type="button" onClick={copy} className="flex h-6 items-center gap-1 rounded px-1.5 transition-colors hover:bg-raised hover:text-ink" aria-label="Copy code">
          {copied ? <Check className="h-3 w-3 text-ok" /> : <Copy className="h-3 w-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto px-4 py-3 font-mono text-[12.5px] leading-[1.65] text-ink">
        <code><HighlightedCode code={code} language={language} /></code>
      </pre>
    </div>
  );
};
