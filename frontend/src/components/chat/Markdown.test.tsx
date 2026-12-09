import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Markdown, parseBlocks } from './Markdown';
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
