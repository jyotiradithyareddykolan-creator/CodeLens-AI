import React from 'react';

/**
 * The CodeLens mark: a lens on its optical axis, with a brass focal point.
 * Drawn inline so it inherits the text colour and stays sharp at any size.
 */
export const BrandMark: React.FC<{ className?: string }> = ({ className = 'h-6 w-6' }) => (
  <svg viewBox="0 0 24 24" className={className} aria-hidden="true" fill="none">
    <circle cx="12" cy="12" r="7.25" stroke="currentColor" strokeWidth="1.6" />
    <path d="M7.6 9.8a4.9 4.9 0 0 1 3.3-3.2" stroke="rgb(var(--c-accent))" strokeWidth="1.6" strokeLinecap="round" />
    <circle cx="12" cy="12" r="2.1" fill="rgb(var(--c-accent))" />
    <path d="M1.5 12h2.4M20.1 12h2.4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);
