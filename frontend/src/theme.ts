import { useSyncExternalStore } from 'react';

// Light/dark theme. The choice is stored in this browser only.
export type Theme = 'light' | 'dark';

const KEY = 'codelens-theme';

export function storedTheme(): Theme {
  try {
    const value = window.localStorage.getItem(KEY);
    if (value === 'light' || value === 'dark') return value;
  } catch {
    // Storage can be unavailable (private mode); fall back to the default.
  }
  return 'light';
}

const EVENT = 'codelens:theme';

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  window.dispatchEvent(new Event(EVENT));
}

const currentTheme = (): Theme => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
const subscribe = (cb: () => void) => {
  window.addEventListener(EVENT, cb);
  return () => window.removeEventListener(EVENT, cb);
};

/** The theme currently applied to the page; re-renders when it changes. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, currentTheme, () => 'light');
}

export function saveTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {
    // Ignore: the theme still applies for this visit.
  }
}
