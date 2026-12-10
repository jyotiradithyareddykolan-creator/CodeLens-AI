import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { PullRequestsPage } from './PullRequestsPage';
import { PullRequestReportPage } from './PullRequestReportPage';
import { ReviewHistoryPage } from './ReviewHistoryPage';
import { AnalysisReport, AnalysisSummary, Finding, PullRequest, PullRequestDetail, Repository } from '../types';

const api = vi.hoisted(() => ({
  token: 'session-token' as string | null,
  getMe: vi.fn(),
  getRepositories: vi.fn(),
  list: vi.fn(),
  sync: vi.fn(),
  get: vi.fn(),
  analyze: vi.fn(),
  report: vi.fn(),
  findings: vi.fn(),
  hunks: vi.fn(),
  cancel: vi.fn(),
  history: vi.fn(),
}));

vi.mock('../services/api', () => ({
  AUTH_CHANGED_EVENT: 'codelens:auth-changed',
  sessionToken: { get: () => api.token, set: vi.fn(), clear: vi.fn() },
  apiErrorMessage: (e: unknown, fallback = 'Something went wrong.') => (e instanceof Error ? e.message : fallback),
  authApi: { getMe: api.getMe, getLoginUrl: vi.fn(), logout: vi.fn() },
  repositoryApi: { getRepositories: api.getRepositories },
  pullRequestApi: {
    list: api.list, sync: api.sync, get: api.get, analyze: api.analyze, report: api.report, findings: api.findings,
    hunks: api.hunks, cancel: api.cancel, history: api.history,
  },
}));

const HEAD = 'b'.repeat(40);
const repo: Repository = {
  id: 'repo-1', name: 'svc', owner: 'acme', full_name: 'acme/svc', default_branch: 'main', is_private: true,
  is_indexed: true, indexing_status: 'indexed', total_files: 3, total_chunks: 12, last_indexed_commit: 'c'.repeat(40),
  created_at: '2026-12-01T10:00:00Z',
};

function analysis(extra: Partial<AnalysisSummary> = {}): AnalysisSummary {
  return {
    id: 'an-1', status: 'completed', phase: null, progress: 100, trigger: 'manual', base_sha: 'a'.repeat(40), head_sha: HEAD,
    is_current: true, risk_level: 'high', risk_score: 68, total_findings: 2,
    counts: { total: 2, confirmed: 1, potential: 1, by_severity: { high: 1, low: 1 }, by_category: { security: 1, missing_test: 1 } },
    error_message: null, attempts: 1, created_at: '2026-12-01T10:00:00Z', completed_at: '2026-12-01T10:01:00Z', ...extra,
  };
}

function pr(extra: Partial<PullRequest> = {}): PullRequest {
  return {
    id: 'pr-1', repository_id: 'repo-1', repository_full_name: 'acme/svc', pr_number: 7, title: 'Add archive', author_username: 'dev',
    author_avatar_url: null, state: 'open', is_draft: false, base_branch: 'main', head_branch: 'feature', base_sha: 'a'.repeat(40),
    head_sha: HEAD, head_repo_full_name: 'acme/svc', github_pr_url: 'https://github.com/acme/svc/pull/7', additions: 5, deletions: 1,
    changed_files: 1, github_updated_at: '2026-12-01T10:00:00Z', created_at: '2026-12-01T10:00:00Z', latest_analysis: analysis(),
    active_analysis: null, ...extra,
  };
}

const detail = (extra: Partial<PullRequestDetail> = {}): PullRequestDetail => ({ ...pr(), description: 'desc', analyses: [analysis()], ...extra });

const findings: Finding[] = [
  {
    id: 'f1', category: 'security', severity: 'high', kind: 'confirmed_issue', confidence_label: 'high', source: 'static_rule',
    rule_id: 'py.subprocess-shell-true', title: 'Shell command built from input', description: 'shell=True with an f-string.',
    suggestion: 'Pass a list of arguments.', file_path: 'app/service.py', side: 'head', start_line: 3, end_line: 3, commit_sha: HEAD,
    symbol: 'archive', hunk_id: 'H1', snippet: 'subprocess.run(f"tar {name}", shell=True)', evidence: null,
  },
  {
    id: 'f2', category: 'missing_test', severity: 'low', kind: 'potential_risk', confidence_label: 'medium', source: 'static_rule',
    rule_id: 'tests.missing', title: 'No test references `archive`', description: 'No test file mentions it.', suggestion: null,
    file_path: 'app/service.py', side: 'head', start_line: 2, end_line: 4, commit_sha: HEAD, symbol: 'archive', hunk_id: 'H1',
    snippet: null, evidence: null,
  },
];

function report(extra: Partial<AnalysisReport> = {}): AnalysisReport {
  return {
    ...analysis(), pull_request_id: 'pr-1', repository_id: 'repo-1', pr_number: 7, pr_title: 'Add archive',
    summary: 'One **confirmed** security issue.', summary_source: 'llm', merge_base_sha: 'c'.repeat(40), index_commit_sha: 'c'.repeat(40),
    stats: {
      files: { total: 1, analyzed: 1, skipped: {}, listing_source: 'compare', truncated: false },
      categories: { bug: { status: 'completed' }, performance: { status: 'failed', reason: 'Gemini rate limit reached.' } },
      risk_factors: [{ name: 'serious_findings', points: 10, detail: '1 confirmed high/critical finding' }],
      index: { indexed: true, commit: 'c'.repeat(40), matches_merge_base: true },
      ai: { enabled: true, disabled_reason: null, model: 'gemini' },
    },
    started_at: null,
    files: [{ path: 'app/service.py', previous_path: null, status: 'modified', language: 'python', is_test: false, additions: 3,
      deletions: 1, analyzed: true, skip_reason: null, patch_truncated: false,
      changed_symbols: [{ name: 'archive', kind: 'function', change: 'added', side: 'head', start_line: 2, end_line: 4, signature: null, is_public: true }],
      hunk_count: 1 },
    { path: '.env', previous_path: null, status: 'modified', language: null, is_test: false, additions: 1, deletions: 0, analyzed: false,
      skip_reason: 'sensitive_filename', patch_truncated: false, changed_symbols: null, hunk_count: 0 }],
    impacts: [{ source_symbol: 'archive', source_file_path: 'app/service.py', affected_symbol: 'archive', affected_file_path: 'app/api.py', impact_type: 'direct' }],
    current_head_sha: HEAD, superseded_by_newer_commits: false, ...extra,
  };
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/pull-requests" element={<PullRequestsPage />} />
          <Route path="/pull-requests/:prId" element={<PullRequestReportPage />} />
          <Route path="/history" element={<ReviewHistoryPage />} />
          <Route path="/repositories" element={<p>Repositories page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.token = 'session-token';
  vi.clearAllMocks();
  api.getMe.mockResolvedValue({ authenticated: true, user: { username: 'dev', is_active: true } });
  api.getRepositories.mockResolvedValue([repo]);
  api.list.mockResolvedValue({ items: [pr()], total: 1, repository_indexed: true, last_indexed_commit: 'c'.repeat(40) });
  api.get.mockResolvedValue(detail());
  api.report.mockResolvedValue(report());
  api.findings.mockResolvedValue(findings);
  api.hunks.mockResolvedValue({
    path: 'app/service.py', status: 'modified', redacted: false,
    hunks: [{ id: 'H1', header: '@@ -1,2 +1,4 @@', section: '', lines: [
      { kind: 'ctx', old: 1, new: 1, text: 'import subprocess' },
      { kind: 'add', old: null, new: 2, text: 'def archive(name):' },
      { kind: 'add', old: null, new: 3, text: '    subprocess.run(f"tar {name}", shell=True)' },
      { kind: 'del', old: 2, new: null, text: 'x = 1' },
    ] }],
  });
});
afterEach(cleanup);

describe('PullRequestsPage', () => {
  it('asks signed-out users to sign in', async () => {
    api.token = null;
    renderAt('/pull-requests');
    expect(await screen.findByText('Sign in to analyse pull requests')).toBeTruthy();
    expect(api.list).not.toHaveBeenCalled();
  });

  it('shows pull requests with branches, head and analysis result', async () => {
    renderAt('/pull-requests');
    const row = await screen.findByTestId('pr-row');
    expect(within(row).getByText('#7 Add archive')).toBeTruthy();
    expect(within(row).getByText('feature → main')).toBeTruthy();
    expect(within(row).getByText(HEAD.slice(0, 7))).toBeTruthy();
    expect(within(row).getByText('high risk · 68')).toBeTruthy();
    expect(within(row).getByText('1 confirmed · 1 potential')).toBeTruthy();
    expect(api.list).toHaveBeenCalledWith('repo-1', 'open');
  });

  it('syncs from GitHub and reports the result', async () => {
    api.sync.mockResolvedValue({ synced: 3, created: 2, updated: 1, superseded: 0 });
    renderAt('/pull-requests');
    await screen.findByTestId('pr-row');
    fireEvent.click(screen.getByText('Sync from GitHub'));
    expect(await screen.findByText(/Synced 3 pull request\(s\) from GitHub: 2 new, 1 updated/)).toBeTruthy();
    expect(api.sync).toHaveBeenCalledWith('repo-1');
  });

  it('starts an analysis and shows errors such as rate limits', async () => {
    api.list.mockResolvedValue({ items: [pr({ latest_analysis: null })], total: 1, repository_indexed: false, last_indexed_commit: null });
    api.analyze.mockRejectedValueOnce(new Error('Too many analysis requests. Please wait a moment.'));
    renderAt('/pull-requests');
    expect(await screen.findByText('Not analysed')).toBeTruthy();
    expect(screen.getByText(/This repository is not indexed yet/)).toBeTruthy();
    fireEvent.click(screen.getByText('Analyze'));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('Too many analysis requests');
    expect(api.analyze).toHaveBeenCalledWith('pr-1');
  });

  it('shows progress for an active analysis and disables Analyze', async () => {
    api.list.mockResolvedValue({
      items: [pr({ active_analysis: analysis({ id: 'an-2', status: 'running', phase: 'static_checks', progress: 40 }) })],
      total: 1, repository_indexed: true, last_indexed_commit: null,
    });
    renderAt('/pull-requests');
    expect(await screen.findByText('Running static checks')).toBeTruthy();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('40');
    expect((screen.getByText('Analyze').closest('button') as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows an empty state and a retryable error state', async () => {
    api.list.mockResolvedValueOnce({ items: [], total: 0, repository_indexed: true, last_indexed_commit: null });
    renderAt('/pull-requests');
    expect(await screen.findByText('No open pull requests')).toBeTruthy();
    cleanup();
    api.list.mockRejectedValueOnce(new Error('Cannot reach the CodeLens backend.'));
    renderAt('/pull-requests');
    expect(await screen.findByText('Cannot reach the CodeLens backend.')).toBeTruthy();
    fireEvent.click(screen.getByText('Retry'));
    expect(await screen.findByTestId('pr-row')).toBeTruthy();
  });
});

describe('PullRequestReportPage', () => {
  it('renders summary, risk factors, findings, files, diff and importers', async () => {
    renderAt('/pull-requests/pr-1');
    expect(await screen.findByText('#7 Add archive')).toBeTruthy();
    expect(await screen.findByText('confirmed')).toBeTruthy(); // Markdown bold in the summary
    expect(screen.getByText('1 confirmed high/critical finding')).toBeTruthy();
    expect(await screen.findByText('Shell command built from input')).toBeTruthy();
    expect(screen.getAllByTestId('finding')).toHaveLength(2);
    // Categories that could not be analysed are reported, not hidden.
    expect(screen.getByTestId('not-analysed').textContent).toContain('Performance could not be analysed: Gemini rate limit reached.');
    // Diff of the first analysed file, with the finding lines highlighted.
    expect(await screen.findByTestId('hunk-H1')).toBeTruthy();
    expect(document.querySelectorAll('[data-highlighted="true"]').length).toBeGreaterThan(0);
    expect(screen.getByText('Sensitive file — content hidden')).toBeTruthy();
    expect(screen.getByText('app/api.py')).toBeTruthy();
    expect(api.report).toHaveBeenCalledWith('an-1');
  });

  it('filters findings by category, severity and kind', async () => {
    renderAt('/pull-requests/pr-1');
    await screen.findByText('Shell command built from input');
    fireEvent.click(screen.getByRole('tab', { name: 'Missing tests (1)' }));
    expect(screen.getAllByTestId('finding')).toHaveLength(1);
    expect(screen.getByText('No test references `archive`')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'All (2)' }));
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'confirmed_issue' } });
    expect(screen.getAllByTestId('finding')).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('Severity'), { target: { value: 'critical' } });
    expect(screen.getByText('No findings match these filters.')).toBeTruthy();
  });

  it('shows graph call sites, possible calls and a link to Dependency Analysis', async () => {
    const base = report();
    api.report.mockResolvedValue(report({
      stats: { ...base.stats, graph: { used: true, fallback: null, reason: null, commit: 'c'.repeat(40), confidence: 'current', stale_files: [],
        call_sites: 1, possible_call_sites: 1, indirect_dependents: 2, tests_reaching: 1, untested_callers: 1, truncated: false } },
      impacts: [
        { source_symbol: 'format_name', source_file_path: 'app/service.py', affected_symbol: 'handler', affected_file_path: 'app/api.py',
          impact_type: 'breaking', relationship_kind: 'CALLS', resolution: 'resolved', depth: 1, source_line: 5, is_test: false },
        { source_symbol: 'format_name', source_file_path: 'app/service.py', affected_symbol: 'render', affected_file_path: 'app/view.py',
          impact_type: 'potential', relationship_kind: 'CALLS', resolution: 'inferred', depth: 1, source_line: 9, is_test: false },
        { source_symbol: 'format_name', source_file_path: 'app/service.py', affected_symbol: 'test_handler', affected_file_path: 'tests/test_api.py',
          impact_type: 'test', relationship_kind: 'CALLS', resolution: 'resolved', depth: 2, source_line: 3, is_test: true },
      ],
    }));
    renderAt('/pull-requests/pr-1');
    const panel = await screen.findByRole('region', { name: 'Impact' });
    expect(within(panel).getByText(/dependency graph @ cccccc/)).toBeTruthy();
    expect(within(panel).getByText(/1 confirmed call site\(s\), 1 possible \(inferred or ambiguous, not confirmed\)/)).toBeTruthy();
    expect(within(panel).getByText('app/api.py:5')).toBeTruthy();
    expect(within(panel).getByText(/inferred \(possible\)/)).toBeTruthy();
    fireEvent.click(within(panel).getByRole('button', { name: 'tests' }));
    expect(within(panel).getByText('test_handler')).toBeTruthy();
    expect(within(panel).queryByText('handler')).toBeNull();
    const link = within(panel).getByRole('link', { name: 'format_name' });
    expect(link.getAttribute('href')).toBe('/impact?repo=repo-1&path=app%2Fservice.py&impact=1&symbol=format_name');
  });

  it('labels an import-only fallback', async () => {
    const base = report();
    api.report.mockResolvedValue(report({
      stats: { ...base.stats, graph: { used: false, fallback: 'imports', reason: 'No dependency graph has been built.', commit: null,
        confidence: 'unavailable', stale_files: [], call_sites: 0, possible_call_sites: 0, indirect_dependents: 0, tests_reaching: 0,
        untested_callers: 0, truncated: false } },
    }));
    renderAt('/pull-requests/pr-1');
    expect(await screen.findByText('imports only: No dependency graph has been built.')).toBeTruthy();
  });

  it('warns when the report is for an older commit', async () => {
    api.report.mockResolvedValue(report({ is_current: false, superseded_by_newer_commits: true, current_head_sha: 'd'.repeat(40) }));
    renderAt('/pull-requests/pr-1');
    expect(await screen.findByText(/the pull request is now at dddddd/)).toBeTruthy();
  });

  it('opens a historical report from the version selector', async () => {
    api.get.mockResolvedValue(detail({ analyses: [analysis(), analysis({ id: 'an-old', head_sha: 'e'.repeat(40), is_current: false })] }));
    renderAt('/pull-requests/pr-1');
    await screen.findByText('Shell command built from input');
    fireEvent.change(screen.getByLabelText('Report version'), { target: { value: 'an-old' } });
    await waitFor(() => expect(api.report).toHaveBeenCalledWith('an-old'));
  });

  it('shows progress with cancel while running', async () => {
    const running = analysis({ id: 'an-2', status: 'running', phase: 'reviewing', progress: 55 });
    api.get.mockResolvedValue(detail({ active_analysis: running, latest_analysis: running, analyses: [running] }));
    api.report.mockResolvedValue(report({ ...running }));
    api.cancel.mockResolvedValue({ ...running, status: 'cancelled' });
    renderAt('/pull-requests/pr-1');
    const panel = await screen.findByTestId('progress');
    expect(within(panel).getByText(/AI reviewers running/)).toBeTruthy();
    fireEvent.click(within(panel).getByText('Cancel'));
    await waitFor(() => expect(api.cancel).toHaveBeenCalledWith('an-2'));
  });

  it('shows failed analyses with a retry button', async () => {
    const failed = analysis({ status: 'failed', error_message: 'GitHub is temporarily unavailable.' });
    api.get.mockResolvedValue(detail({ latest_analysis: failed, analyses: [failed] }));
    api.report.mockResolvedValue(report({ ...failed }));
    api.analyze.mockResolvedValue({ analysis: analysis({ status: 'pending' }), created: true, dispatched: true });
    renderAt('/pull-requests/pr-1');
    expect(await screen.findByText('GitHub is temporarily unavailable.')).toBeTruthy();
    fireEvent.click(screen.getByText('Retry'));
    await waitFor(() => expect(api.analyze).toHaveBeenCalledWith('pr-1', false));
  });

  it('shows not-found errors', async () => {
    api.get.mockRejectedValue(new Error('Pull request not found'));
    renderAt('/pull-requests/missing');
    expect(await screen.findByText('Pull request not found')).toBeTruthy();
  });
});

describe('ReviewHistoryPage', () => {
  it('lists past analyses with links to their reports', async () => {
    api.history.mockResolvedValue({
      items: [{ ...analysis(), pull_request_id: 'pr-1', repository_id: 'repo-1', repository_full_name: 'acme/svc', pr_number: 7, pr_title: 'Add archive' }],
      total: 1,
    });
    renderAt('/history');
    const row = await screen.findByTestId('history-row');
    expect(within(row).getByText('#7 Add archive').getAttribute('href')).toBe('/pull-requests/pr-1?analysis=an-1');
    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'failed' } });
    await waitFor(() => expect(api.history).toHaveBeenLastCalledWith({ repository_id: undefined, status: 'failed', skip: 0, limit: 30 }));
  });
});
