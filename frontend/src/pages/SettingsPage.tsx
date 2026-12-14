import React from 'react';
import { Check, Eye, GitPullRequest, KeyRound, Lock } from 'lucide-react';
import { Theme, saveTheme, useTheme } from '../theme';

const GUARANTEES = [
  {
    icon: Eye,
    title: 'Read-only repository access',
    text: 'The GitHub App asks only for read access to contents, metadata and pull requests. CodeLens cannot push, commit, create branches or change settings.',
  },
  {
    icon: GitPullRequest,
    title: 'Nothing is posted to GitHub',
    text: 'Pull request analyses stay in CodeLens. No comments, reviews, approvals or merges are made on your behalf.',
  },
  {
    icon: Lock,
    title: 'Repository code is never executed',
    text: 'Code is parsed and indexed as text. Builds, tests and scripts from connected repositories are not run.',
  },
  {
    icon: KeyRound,
    title: 'Credentials stay on the server',
    text: 'API keys, the GitHub App key and session secrets are set by the operator in the backend environment and are never sent to the browser.',
  },
];

const THEMES: { id: Theme; label: string; canvas: string; surface: string; line: string; ink: string; accent: string }[] = [
  { id: 'light', label: 'Light', canvas: '#F7F6F2', surface: '#FFFFFF', line: '#E5E3DC', ink: '#24272A', accent: '#1E6B57' },
  { id: 'dark', label: 'Dark', canvas: '#151918', surface: '#1B201F', line: '#2C3331', ink: '#E9EDEB', accent: '#D4AA5C' },
];

/** A settings group: what it is on the left, the content on the right. */
const Section: React.FC<{ id: string; title: string; text: string; children: React.ReactNode }> = ({ id, title, text, children }) => (
  <section aria-labelledby={id} className="grid gap-4 border-t border-line pt-6 md:grid-cols-[14rem_minmax(0,1fr)] md:gap-8">
    <div>
      <h2 id={id} className="section-title">{title}</h2>
      <p className="mt-1 text-xs leading-5 text-ink-muted">{text}</p>
    </div>
    <div className="min-w-0">{children}</div>
  </section>
);

export const SettingsPage: React.FC = () => {
  const theme = useTheme();
  return (
    <div className="page max-w-4xl">
      <div className="page-header">
        <div>
          <h1 className="page-title">Settings</h1>
          <p className="page-lede">
            How CodeLens looks in this browser, and how it treats your repositories. Server credentials and limits are
            configured by the operator in the backend environment, not here.
          </p>
        </div>
      </div>

      <Section id="appearance-title" title="Appearance" text="Saved in this browser only.">
        <div role="radiogroup" aria-label="Theme" className="grid max-w-md grid-cols-2 gap-3">
          {THEMES.map((t) => {
            const selected = theme === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="radio"
                aria-checked={selected}
                onClick={() => saveTheme(t.id)}
                className={`group overflow-hidden rounded-lg border bg-surface text-left transition-[border-color,box-shadow] ${
                  selected ? 'border-accent shadow-[0_0_0_3px_rgb(var(--c-accent)/0.15)]' : 'border-line hover:border-line-strong'
                }`}
              >
                {/* A miniature of the interface in this theme. */}
                <span aria-hidden className="flex h-20 gap-1.5 border-b border-line p-2" style={{ background: t.canvas }}>
                  <span className="w-6 rounded-sm" style={{ background: t.line }} />
                  <span className="flex flex-1 flex-col gap-1.5 rounded-sm border p-1.5" style={{ background: t.surface, borderColor: t.line }}>
                    <span className="h-1.5 w-2/3 rounded-full" style={{ background: t.ink, opacity: 0.8 }} />
                    <span className="h-1 w-full rounded-full" style={{ background: t.line }} />
                    <span className="h-1 w-4/5 rounded-full" style={{ background: t.line }} />
                    <span className="mt-auto h-2.5 w-8 rounded-sm" style={{ background: t.accent }} />
                  </span>
                </span>
                <span className="flex items-center justify-between px-3 py-2 text-sm">
                  <span className={selected ? 'font-medium text-ink' : 'text-ink-soft'}>{t.label}</span>
                  <span className={`grid h-4 w-4 place-items-center rounded-full border ${selected ? 'border-accent bg-accent text-accent-ink' : 'border-line-strong'}`}>
                    {selected && <Check className="h-2.5 w-2.5" strokeWidth={3} />}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      </Section>

      <Section id="permissions-title" title="Security and permissions" text="Guarantees that hold for every connected repository. They cannot be changed here.">
        <ul className="grid gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-2">
          {GUARANTEES.map(({ icon: Icon, title, text }) => (
            <li key={title} className="flex gap-3 bg-surface p-4">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-line bg-sunken text-ink-muted">
                <Icon className="h-4 w-4" strokeWidth={1.75} />
              </span>
              <div>
                <p className="text-sm font-medium text-ink">{title}</p>
                <p className="mt-1 text-xs leading-5 text-ink-muted">{text}</p>
              </div>
            </li>
          ))}
        </ul>
      </Section>
    </div>
  );
};
