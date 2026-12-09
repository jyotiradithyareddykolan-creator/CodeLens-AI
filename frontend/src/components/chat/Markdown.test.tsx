import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Markdown, parseBlocks, safeHttpsUrl } from './Markdown';
import { languageFor, tokenize } from './highlight';

afterEach(cleanup);

describe('Markdown', () => {
  it('parses blocks', () => {
    const blocks = parseBlocks('# Title\n\nSome text\nmore\n\n- a\n- b\n\n1. one\n2. two\n\n```python\ndef f():\n    pass\n```');
    expect(blocks.map((b) => b.type)).toEqual(['heading', 'paragraph', 'list', 'list', 'code']);
    expect(blocks[4]).toEqual({ type: 'code', lang: 'python', code: 'def f():\n    pass' });
  });

  it('renders citation markers as clickable chips', () => {
    const onClick = vi.fn();
    render(
      <Markdown
        text="Verified in `verify_token` [S1, S2] and **bold**."
        renderCitation={(id, key) => <button key={key} onClick={() => onClick(id)}>{id}</button>}
      />,
    );
    fireEvent.click(screen.getByText('S2'));
    expect(onClick).toHaveBeenCalledWith('S2');
    expect(screen.getByText('verify_token').tagName).toBe('CODE');
    expect(screen.getByText('bold').tagName).toBe('STRONG');
  });

  it('never renders raw HTML from the answer', () => {
    const { container } = render(<Markdown text={'<img src=x onerror="alert(1)"> <script>alert(1)</script>'} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect(container.textContent).toContain('<script>');
  });

  it('only links http(s) URLs', () => {
    const { container } = render(<Markdown text="[ok](https://example.com) [bad](javascript:alert(1))" />);
    const links = container.querySelectorAll('a');
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute('href')).toBe('https://example.com');
    expect(links[0].getAttribute('rel')).toContain('noopener');
  });

  it('links only safe https URLs and keeps unsafe link labels as plain text', () => {
    const { container } = render(
      <Markdown
        text={[
          '[docs](https://example.com/a?b=1) [plain](http://example.com) [js](javascript:alert(1))',
          '[js2]( JaVaScRiPt:alert(document.cookie) ) [data](data:text/html,<script>alert(1)</script>)',
          '[file](file:///etc/passwd) [rel](/settings) [proto](//evil.example) [creds](https://user:pw@evil.example)',
          '[port](https://example.com:99999) [empty](https://) [wiki](https://en.wikipedia.org/wiki/Foo_(bar))',
        ].join('\n')}
      />,
    );
    const hrefs = Array.from(container.querySelectorAll('a')).map((a) => a.getAttribute('href'));
    expect(hrefs).toEqual(['https://example.com/a?b=1', 'https://en.wikipedia.org/wiki/Foo_(bar)']);
    for (const label of ['plain', 'js', 'js2', 'data', 'file', 'rel', 'proto', 'creds', 'port', 'empty']) {
      expect(container.textContent).toContain(label);
    }
    // Unsafe targets are dropped entirely, not shown as text either.
    expect(container.textContent).not.toMatch(/javascript:|data:text|file:\/\/|http:\/\/example/i);
    expect(container.querySelectorAll('script')).toHaveLength(0);
  });

  it('autolinks bare https URLs only, outside code', () => {
    const { container } = render(
      <Markdown text={'See https://example.com/docs. Not http://example.com or javascript:alert(1).\n`https://in.code` and\n```\nfetch("https://api.example.com")\n```'} />,
    );
    const links = container.querySelectorAll('a');
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute('href')).toBe('https://example.com/docs');
    expect(links[0].textContent).toBe('https://example.com/docs');
    expect(links[0].getAttribute('rel')).toContain('noopener');
    expect(container.textContent).toContain('https://example.com/docs. Not http://example.com or javascript:alert(1).');
    expect(container.querySelector('code')?.textContent).toBe('https://in.code');
    expect(container.querySelector('pre')?.textContent).toContain('fetch("https://api.example.com")');
  });

  it('keeps citations, bold and inline code next to links', () => {
    const { container } = render(
      <Markdown
        text="**Auth** in `app/auth.py:12` [S1] per [spec](https://example.com/spec) [S2, S3]."
        renderCitation={(id, key) => <button key={key}>{id}</button>}
      />,
    );
    expect(Array.from(container.querySelectorAll('button')).map((b) => b.textContent)).toEqual(['S1', 'S2', 'S3']);
    expect(container.querySelector('strong')?.textContent).toBe('Auth');
    expect(container.querySelector('code')?.textContent).toBe('app/auth.py:12');
    expect(container.querySelector('a')?.getAttribute('href')).toBe('https://example.com/spec');
  });

  it('safeHttpsUrl rejects malformed and unsafe URLs', () => {
    expect(safeHttpsUrl(' https://example.com ')).toBe('https://example.com');
    expect(safeHttpsUrl('HTTPS://Example.com/x')).toBe('HTTPS://Example.com/x');
    for (const bad of ['http://example.com', 'javascript:alert(1)', 'data:text/html,x', 'file:///etc/passwd',
      'https://', 'https:example.com', '//example.com', 'https://exa mple.com', 'https://a.com/"onmouseover=x',
      'https://u:p@example.com', 'https://example.com:99999', 'vbscript:msgbox', '', `https://${'a'.repeat(2100)}.com`]) {
      expect(safeHttpsUrl(bad)).toBeNull();
    }
  });

  it('renders code blocks with syntax highlighting', () => {
    const { container } = render(<Markdown text={'```ts\nconst x = "hi"; // note\n```'} />);
    expect(container.querySelector('pre')?.textContent).toContain('const x = "hi"; // note');
    expect(container.querySelector('.text-violet-300')?.textContent).toBe('const');
    expect(container.querySelector('.text-emerald-300')?.textContent).toBe('"hi"');
  });
});

describe('highlight', () => {
  it('maps languages and tokenizes python', () => {
    expect(languageFor('app/main.py')).toBe('python');
    expect(languageFor('src/App.tsx')).toBe('javascript');
    expect(languageFor('README')).toBe('plain');
    const tokens = tokenize('def run(x):  # go\n    return "a"', 'python');
    const kinds = Object.fromEntries(tokens.filter((t) => t.kind !== 'plain').map((t) => [t.text, t.kind]));
    expect(kinds).toMatchObject({ def: 'keyword', run: 'function', '# go': 'comment', return: 'keyword', '"a"': 'string' });
    expect(tokens.map((t) => t.text).join('')).toBe('def run(x):  # go\n    return "a"');
  });
});
