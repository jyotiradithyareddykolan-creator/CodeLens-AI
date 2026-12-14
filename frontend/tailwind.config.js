/** @type {import('tailwindcss').Config} */

// CodeLens design tokens. Colours are CSS variables (see src/index.css) so that
// opacity modifiers such as `border-accent/30` keep working.
const token = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        field: token('field'),
        sidebar: token('sidebar'),
        sunken: token('sunken'),
        surface: token('surface'),
        raised: token('raised'),
        line: { DEFAULT: token('line'), strong: token('line-strong') },
        ink: {
          DEFAULT: token('ink'),
          soft: token('ink-soft'),
          muted: token('ink-muted'),
          faint: token('ink-faint'),
        },
        accent: {
          DEFAULT: token('accent'),
          hover: token('accent-hover'),
          ink: token('accent-ink'),
          soft: 'rgb(var(--c-accent) / 0.12)',
        },
        ok: { DEFAULT: token('ok'), soft: 'rgb(var(--c-ok) / 0.12)' },
        warn: { DEFAULT: token('warn'), soft: 'rgb(var(--c-warn) / 0.12)' },
        bad: { DEFAULT: token('bad'), soft: 'rgb(var(--c-bad) / 0.12)' },
        info: { DEFAULT: token('info'), soft: 'rgb(var(--c-info) / 0.12)' },
        // Syntax highlighting only (see src/components/chat/highlight.ts).
        // The class names are kept from the original highlighter; the colours follow the theme.
        violet: { 300: 'rgb(var(--syn-keyword) / <alpha-value>)' },    // keywords
        emerald: { 300: 'rgb(var(--syn-string) / <alpha-value>)' },    // strings
        amber: { 300: 'rgb(var(--syn-number) / <alpha-value>)' },      // numbers
        sky: { 300: 'rgb(var(--syn-function) / <alpha-value>)' },      // function names
        pink: { 300: 'rgb(var(--syn-decorator) / <alpha-value>)' },    // decorators
        cyan: { 300: 'rgb(var(--syn-type) / <alpha-value>)' },         // types
      },
      fontFamily: {
        sans: ['"Segoe UI Variable Text"', '"Segoe UI Variable"', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', '"Helvetica Neue"', 'Arial', 'sans-serif'],
        display: ['"Segoe UI Variable Display"', '"Segoe UI Variable"', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', '"Helvetica Neue"', 'Arial', 'sans-serif'],
        mono: ['"JetBrains Mono"', '"Cascadia Code"', '"Cascadia Mono"', '"SF Mono"', 'ui-monospace', 'Menlo', 'Consolas', 'monospace'],
      },
      fontSize: {
        '2xs': ['11px', { lineHeight: '16px' }],
        xs: ['12px', { lineHeight: '17px' }],
        sm: ['13px', { lineHeight: '20px' }],
        base: ['14px', { lineHeight: '22px' }],
      },
      borderRadius: {
        sm: '3px',
        DEFAULT: '4px',
        md: '6px',
        lg: '8px',
        xl: '10px',
      },
      boxShadow: {
        // One elevation for things that float above the page: menus, drawers, dialogs.
        float: 'var(--shadow-float)',
        // Hairline lift for primary buttons.
        press: 'var(--shadow-press)',
        node: 'var(--shadow-node)',
      },
      keyframes: {
        'fade-in': { from: { opacity: '0' }, to: { opacity: '1' } },
        'slide-in-right': { from: { transform: 'translateX(12px)', opacity: '0' }, to: { transform: 'none', opacity: '1' } },
      },
      animation: {
        'fade-in': 'fade-in 140ms ease-out',
        'slide-in-right': 'slide-in-right 180ms cubic-bezier(.2,.8,.2,1)',
      },
    },
  },
  plugins: [],
};
