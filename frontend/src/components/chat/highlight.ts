/**
 * Small, dependency-free syntax highlighter for the languages CodeLens indexes
 * (Python, JavaScript/TypeScript/TSX) plus JSON. Produces tokens that are rendered as
 * React text nodes (never HTML), so repository content cannot inject markup.
 */

export type TokenKind = 'plain' | 'keyword' | 'string' | 'comment' | 'number' | 'function' | 'decorator' | 'type';

export interface Token {
  text: string;
  kind: TokenKind;
}

export type CodeLanguage = 'python' | 'javascript' | 'json' | 'plain';

const PY_KEYWORDS = new Set(
  ('and as assert async await break class continue def del elif else except False finally for from global if ' +
    'import in is lambda None nonlocal not or pass raise return True try while with yield match case self').split(' '),
);
const JS_KEYWORDS = new Set(
  ('abstract as async await break case catch class const continue debugger default delete do else enum export ' +
    'extends false finally for from function if implements import in instanceof interface let new null of private ' +
    'protected public readonly return static super switch this throw true try type typeof undefined var void while ' +
    'with yield').split(' '),
);

export function languageFor(hint?: string | null): CodeLanguage {
  const value = (hint || '').toLowerCase();
  const ext = value.includes('.') ? value.slice(value.lastIndexOf('.') + 1) : value;
  if (['py', 'pyi', 'python'].includes(ext)) return 'python';
  if (['js', 'jsx', 'mjs', 'cjs', 'ts', 'tsx', 'mts', 'cts', 'javascript', 'typescript'].includes(ext)) return 'javascript';
  if (ext === 'json') return 'json';
  return 'plain';
}

const RULES: Record<Exclude<CodeLanguage, 'plain'>, [TokenKind, RegExp][]> = {
  python: [
    ['comment', /#[^\n]*/y],
    ['string', /(?:[rRbBuUfF]{0,2})("""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)/y],
    ['decorator', /@[A-Za-z_][\w.]*/y],
    ['number', /\b(?:0[xob][\da-fA-F_]+|\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?)\b/y],
    ['function', /[A-Za-z_]\w*(?=\s*\()/y],
    ['plain', /[A-Za-z_]\w*/y],
  ],
  javascript: [
    ['comment', /\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)/y],
    ['string', /`(?:\\.|[^`\\])*`?|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?/y],
    ['decorator', /@[A-Za-z_][\w.]*/y],
    ['number', /\b(?:0[xob][\da-fA-F_]+|\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?n?)\b/y],
    ['function', /[A-Za-z_$][\w$]*(?=\s*\()/y],
    ['plain', /[A-Za-z_$][\w$]*/y],
  ],
  json: [
    ['string', /"(?:\\.|[^"\\\n])*"?/y],
    ['number', /-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/y],
    ['plain', /[A-Za-z_]\w*/y],
  ],
};

export function tokenize(code: string, language: CodeLanguage): Token[] {
  if (language === 'plain') return [{ text: code, kind: 'plain' }];
  const rules = RULES[language];
  const keywords = language === 'python' ? PY_KEYWORDS : language === 'javascript' ? JS_KEYWORDS : new Set(['true', 'false', 'null']);
  const tokens: Token[] = [];
  let plain = '';
  let i = 0;
  const flush = () => {
    if (plain) tokens.push({ text: plain, kind: 'plain' });
    plain = '';
  };
  while (i < code.length) {
    let matched = false;
    for (const [kind, rule] of rules) {
      rule.lastIndex = i;
      const m = rule.exec(code);
      if (m && m[0].length > 0) {
        let tokenKind = kind;
        if (kind === 'plain' || kind === 'function') {
          if (keywords.has(m[0])) tokenKind = 'keyword';
          else if (kind === 'plain' && /^[A-Z][A-Za-z0-9]*$/.test(m[0]) && language !== 'json') tokenKind = 'type';
        }
        if (tokenKind === 'plain') plain += m[0];
        else {
          flush();
          tokens.push({ text: m[0], kind: tokenKind });
        }
        i += m[0].length;
        matched = true;
        break;
      }
    }
    if (!matched) {
      plain += code[i];
      i += 1;
    }
  }
  flush();
  return tokens;
}

// Syntax colours. The shades are retuned in tailwind.config.js to sit with the
// CodeLens palette; only code tokens use these colour names.
export const TOKEN_CLASS: Record<TokenKind, string> = {
  plain: '',
  keyword: 'text-violet-300',
  string: 'text-emerald-300',
  comment: 'text-ink-faint italic',
  number: 'text-amber-300',
  function: 'text-sky-300',
  decorator: 'text-pink-300',
  type: 'text-cyan-300',
};
