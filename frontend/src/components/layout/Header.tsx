import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import { apiErrorMessage, authApi, healthApi } from '../../services/api';
import { startGitHubSignIn, useAuth } from '../../hooks/useAuth';
import { Github, LogOut, Moon, Sun } from 'lucide-react';
import { Theme, saveTheme, useTheme } from '../../theme';

const SECTION: Array<[RegExp, string]> = [
  [/^\/repositories/, 'Repositories'],
  [/^\/chat/, 'Codebase chat'],
  [/^\/pull-requests\/.+/, 'Pull requests / Report'],
  [/^\/pull-requests/, 'Pull requests'],
  [/^\/impact/, 'Dependencies'],
  [/^\/history/, 'Review history'],
  [/^\/settings/, 'Settings'],
  [/^\/auth/, 'Sign in'],
];

export const Header: React.FC = () => {
  const { user, isAuthenticated, isLoading } = useAuth();
  const { pathname } = useLocation();
  const [signingIn, setSigningIn] = useState(false);
  const [signInError, setSignInError] = useState<string | null>(null);
  const theme = useTheme();
  const toggleTheme = () => saveTheme((theme === 'dark' ? 'light' : 'dark') as Theme);

  const handleSignIn = async () => {
    setSignInError(null);
    setSigningIn(true);
    try {
      await startGitHubSignIn();
    } catch (err) {
      setSigningIn(false);
      setSignInError(apiErrorMessage(err, 'Sign-in is unavailable.'));
    }
  };

  const { isSuccess, isError } = useQuery({
    queryKey: ['system-health'],
    queryFn: healthApi.getHealth,
    refetchInterval: 30000,
  });

  const section = SECTION.find(([re]) => re.test(pathname))?.[1] ?? 'Overview';

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-4 border-b border-line bg-canvas/90 px-4 backdrop-blur-sm sm:px-6">
      <p className="truncate text-sm text-ink-muted">{section}</p>

      <div className="flex items-center gap-3">
        <span
          className="hidden items-center gap-1.5 text-xs text-ink-muted sm:inline-flex"
          title={isError ? 'The CodeLens API is not responding' : 'The CodeLens API is responding'}
        >
          <span className={`h-1.5 w-1.5 rounded-full ${isSuccess ? 'bg-ok' : isError ? 'bg-warn' : 'bg-ink-faint'}`} />
          {isSuccess ? 'API online' : isError ? 'API unreachable' : 'Connecting…'}
        </span>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          title={theme === 'dark' ? 'Light theme' : 'Dark theme'}
          className="btn btn-ghost btn-icon btn-sm"
        >
          {theme === 'dark' ? <Sun /> : <Moon />}
        </button>

        <span aria-hidden className="hidden h-4 w-px bg-line sm:block" />

        {isAuthenticated && user ? (
          <div className="flex items-center gap-1">
            <span className="flex items-center gap-2 pl-1 text-sm text-ink-soft">
              {user.avatar_url ? (
                <img src={user.avatar_url} alt="" className="h-6 w-6 rounded-full ring-1 ring-line-strong" />
              ) : (
                <Github className="h-4 w-4" />
              )}
              <span className="hidden font-medium sm:inline">{user.username}</span>
            </span>
            <button onClick={() => authApi.logout()} title="Sign out" aria-label="Sign out" className="btn btn-ghost btn-icon btn-sm">
              <LogOut />
            </button>
          </div>
        ) : (
          <button onClick={handleSignIn} disabled={isLoading || signingIn} className="btn btn-secondary btn-sm">
            <Github />
            <span>{signingIn ? 'Redirecting…' : 'Sign in with GitHub'}</span>
          </button>
        )}
        {signInError && <span role="alert" className="text-xs text-warn">{signInError}</span>}
      </div>
    </header>
  );
};
