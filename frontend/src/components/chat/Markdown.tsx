import React from 'react';
import { CodeBlock } from './CodeBlock';

/**
 * Minimal, safe Markdown renderer for assistant answers. Produces React elements only
 * (no dangerouslySetInnerHTML). Supports headings, paragraphs, bullet/numbered lists,
 * fenced code blocks, inline code, bold, italics, links (HTTPS only; see safeHttpsUrl)
 * and bare https URLs, and citation markers
 * ``[S1]`` / ``[S1, S2]``, which become clickable chips.
 */

export interface CitationMarkerProps {
  sourceId: string;
}

interface Props {
  text: string;
  renderCitation?: (sourceId: string, key: string) => React.ReactNode;
}

type Block =
  | { type: 'code'; lang: string; code: string }
  | { type: 'heading'; level: number; text: string }
  | { type: 'list'; ordered: boolean; items: string[] }
  | { type: 'paragraph'; text: string };

export function parseBlocks(text: string): Block[] {
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*```\s*([\w+#.-]*)\s*$/);
    if (fence) {
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1; // closing fence (or end of text)
      blocks.push({ type: 'code', lang: fence[1], code: code.join('\n') });
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, text: heading[2] });
      i += 1;
      continue;
    }
    const bullet = /^\s*[-*]\s+/;
    const numbered = /^\s*\d+[.)]\s+/;
    if (bullet.test(line) || numbered.test(line)) {
      const ordered = numbered.test(line);
      const marker = ordered ? numbered : bullet;
      const items: string[] = [];
      while (i < lines.length && (marker.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        if (marker.test(lines[i])) items.push(lines[i].replace(marker, ''));
        else items[items.length - 1] += ' ' + lines[i].trim();
        i += 1;
      }
      blocks.push({ type: 'list', ordered, items });
      continue;
    }
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^\s*```/.test(lines[i]) && !/^#{1,4}\s/.test(lines[i])
      && !bullet.test(lines[i]) && !numbered.test(lines[i])) {
      para.push(lines[i]);
      i += 1;
    }
    blocks.push({ type: 'paragraph', text: para.join('\n') });
  }
  return blocks;
}

const MAX_URL_LENGTH = 2048;
const UNSAFE_URL_CHARS = /[\s\u0000-\u001f\u007f<>"'\\`]/;

/**
 * The (trimmed) URL if ``raw`` is an absolute ``https://host`` URL without credentials,
 * otherwise null. Everything else (http:, javascript:, data:, file:, relative or
 * malformed URLs) must never become a clickable link.
 */
export function safeHttpsUrl(raw: string): string | null {
  const value = raw.trim();
  if (!value || value.length > MAX_URL_LENGTH || UNSAFE_URL_CHARS.test(value)) return null;
  // Require the literal prefix: browsers also accept ``https:host`` and normalize it.
  if (!/^https:\/\/[^/]/i.test(value)) return null;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' || !url.hostname || url.username || url.password) return null;
  return value; // validated above; kept as written
}

// Groups: 1 inline code, 2 citation markers, 3 bold, 4 Markdown link (any target; only
// safe HTTPS targets are linked), 5 bare https URL, 6 italics. The link target may hold
// one level of balanced parentheses, e.g. ``javascript:alert(1)``.
const INLINE = /(`[^`\n]+`)|(\[S\d{1,3}(?:\s*,\s*S\d{1,3})*\])|(\*\*[^*\n]+\*\*)|(\[[^\]\n]+\]\([ \t]*(?:[^()\s]|\([^()\s]*\))+[ \t]*\))|(https:\/\/[^\s<>()[\]`"']+)|(\*[^*\n]+\*)/g;
const TRAILING_PUNCTUATION = /[.,;:!?]+$/;

function link(key: string, href: string, label: React.ReactNode): React.ReactNode {
  return <a key={key} href={href} target="_blank" rel="noopener noreferrer nofollow" className="link underline">{label}</a>;
}

export function renderInline(text: string, renderCitation?: Props['renderCitation'], keyPrefix = 'i'): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const match of text.matchAll(INLINE)) {
    const start = match.index ?? 0;
    if (start > last) out.push(text.slice(last, start));
    const token = match[0];
    const key = `${keyPrefix}-${n++}`;
    if (match[1]) {
      out.push(<code key={key} className="rounded-sm border border-line/70 bg-raised px-1 py-px font-mono text-[0.86em] text-ink">{token.slice(1, -1)}</code>);
    } else if (match[2]) {
      const ids = token.slice(1, -1).split(',').map((s) => s.trim());
      out.push(
        <span key={key} className="inline-flex gap-0.5 align-baseline">
          {ids.map((id) => (renderCitation ? renderCitation(id, `${key}-${id}`) : <span key={id}>[{id}]</span>))}
        </span>,
      );
    } else if (match[3]) {
      out.push(<strong key={key} className="font-semibold text-ink">{renderInline(token.slice(2, -2), renderCitation, key)}</strong>);
    } else if (match[4]) {
      const close = token.indexOf('](');
      const label = token.slice(1, close);
      const href = safeHttpsUrl(token.slice(close + 2, -1));
      // Unsafe targets keep only their label, as plain text.
      out.push(href ? link(key, href, label) : label);
    } else if (match[5]) {
      const trailing = token.match(TRAILING_PUNCTUATION)?.[0] ?? '';
      const url = token.slice(0, token.length - trailing.length);
      const href = safeHttpsUrl(url);
      out.push(href ? link(key, href, url) : url);
      if (trailing) out.push(trailing);
    } else if (match[6]) {
      out.push(<em key={key}>{token.slice(1, -1)}</em>);
    }
    last = start + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export const Markdown: React.FC<Props> = ({ text, renderCitation }) => (
  <div className="space-y-3 break-words text-[14px] leading-[1.65] text-ink-soft">
    {parseBlocks(text).map((block, i) => {
      const key = `b${i}`;
      switch (block.type) {
        case 'code':
          return <CodeBlock key={key} code={block.code} language={block.lang} />;
        case 'heading': {
          const cls = block.level <= 2 ? 'mt-4 font-display text-[15px] font-semibold text-ink' : 'mt-3 text-sm font-semibold text-ink';
          return <p key={key} className={cls} role="heading" aria-level={block.level + 2}>{renderInline(block.text, renderCitation, key)}</p>;
        }
        case 'list': {
          const items = block.items.map((item, j) => <li key={j}>{renderInline(item, renderCitation, `${key}-${j}`)}</li>);
          return block.ordered
            ? <ol key={key} className="list-decimal space-y-1.5 pl-5 marker:text-ink-faint">{items}</ol>
            : <ul key={key} className="list-disc space-y-1.5 pl-5 marker:text-ink-faint">{items}</ul>;
        }
        default:
          return <p key={key} className="whitespace-pre-wrap">{renderInline(block.text, renderCitation, key)}</p>;
      }
    })}
  </div>
);
