import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { AlertCircle, Loader2 } from 'lucide-react';
import { notifyAuthChanged } from '../services/api';

const ERROR_MESSAGES: Record<string, string> = {
  access_denied: 'GitHub authorization was cancelled.',
  invalid_state: 'The sign-in request expired or was not started from CodeLens. Please try again.',
  missing_code: 'GitHub did not return an authorization code. Please try again.',
  token_exchange_failed: 'GitHub rejected the sign-in. Check the GitHub App client credentials.',
  profile_failed: 'Could not read your GitHub profile. Please try again.',
  github_unavailable: 'GitHub could not be reached. Please try again shortly.',
  account_disabled: 'This CodeLens account is disabled.',
};

/**
 * Landing page for the OAuth redirect. The backend has already set the HttpOnly session
 * cookie; the URL fragment only carries "status=signed_in" or an error code.
 */
export const AuthCallbackPage: React.FC = () => {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  // StrictMode runs effects twice in development; the fragment is consumed on the first run.
  const handled = useRef(false);

  useEffect(() => {
    if (handled.current) return;
    handled.current = true;
    const params = new URLSearchParams(window.location.hash.replace(/^#/, ''));
    window.history.replaceState(null, '', window.location.pathname);

    const errorCode = params.get('error');
    if (params.get('status') === 'signed_in') {
      notifyAuthChanged();
      navigate('/repositories', { replace: true });
    } else {
      setError(ERROR_MESSAGES[errorCode ?? ''] ?? 'Sign-in failed. Please try again.');
    }
  }, [navigate]);

  if (!error) {
    return (
      <div className="flex items-center justify-center gap-2 p-12 text-sm text-ink-muted" role="status">
        <Loader2 className="h-4 w-4 animate-spin" />
        <span>Completing sign-in…</span>
      </div>
    );
  }

  return (
    <div className="panel empty mx-auto mt-8 max-w-md">
      <div className="empty-mark text-warn"><AlertCircle /></div>
      <h1 className="empty-title">Sign-in did not complete</h1>
      <p className="empty-text">{error}</p>
      <Link to="/repositories" className="btn btn-secondary mt-5">
        Back to repositories
      </Link>
    </div>
  );
};
