import axios from 'axios';
import {
  SystemHealth,
  ReadinessCheck,
  Repository,
  AnalysisHistory,
  AnalysisReport,
  AnalysisRequestResult,
  AnalysisStatus,
  AnalysisSummary,
  FileHunks,
  Finding,
  FindingCategory,
  FindingKind,
  FindingSeverity,
  PullRequestDetail,
  PullRequestList,
  SyncResult,
  CurrentUserResponse,
  InstallationList,
  InstallationRepository,
  IndexingJob,
  IndexingStatus,
  IndexedFileInfo,
  ChunkInfo,
  ChatTurn,
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  SourceFile,
  GraphOverview,
  GraphRelations,
  GraphSearchResult,
  GraphStatusInfo,
  ImpactResult,
  ImpactTargetInput,
  Subgraph,
} from '../types';

const TOKEN_STORAGE_KEY = 'codelens_session_token';
export const AUTH_CHANGED_EVENT = 'codelens:auth-changed';

// Session token helpers. Storage access is wrapped because it can throw
// (private browsing, blocked site data).
export const sessionToken = {
  get(): string | null {
    try {
      return window.localStorage.getItem(TOKEN_STORAGE_KEY);
    } catch {
      return null;
    }
  },
  set(token: string): void {
    try {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } catch {
      /* ignore */
    }
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
  },
  clear(): void {
    try {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } catch {
      /* ignore */
    }
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
  },
};

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || '',
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  const token = sessionToken.get();
  if (token) {
    config.headers = config.headers ?? {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    // An expired or revoked session token: drop it so the UI shows the sign-in prompt.
    if (error?.response?.status === 401 && sessionToken.get()) {
      sessionToken.clear();
    }
    return Promise.reject(error);
  },
);

/** Human-readable message from an API error, without exposing internals. */
export function apiErrorMessage(error: unknown, fallback = 'Something went wrong.'): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (error.response?.status === 401) return 'Please sign in with GitHub.';
    if (!error.response) return 'Cannot reach the CodeLens backend.';
  }
  return fallback;
}

export interface ConnectRepositoryInput {
  installation_id: string;
  github_repo_id: number;
}

export const healthApi = {
  getHealth: async (): Promise<SystemHealth> => {
    const res = await api.get<SystemHealth>('/health');
    return res.data;
  },
  /** Real dependency checks. 503 still carries per-service details, so it is not an error here. */
  getReadiness: async (details = true): Promise<ReadinessCheck> => {
    const res = await api.get<ReadinessCheck>('/ready', {
      params: details ? { details: true } : {},
      validateStatus: (s) => s === 200 || s === 503,
    });
    return res.data;
  },
};

export const githubApi = {
  getInstallations: async (): Promise<InstallationList> => {
    const res = await api.get<InstallationList>('/api/github/installations');
    return res.data;
  },
  getInstallationRepositories: async (installationId: string): Promise<InstallationRepository[]> => {
    const res = await api.get<InstallationRepository[]>(
      `/api/github/installations/${installationId}/repositories`,
    );
    return res.data;
  },
};

export const repositoryApi = {
  getRepositories: async (): Promise<Repository[]> => {
    const res = await api.get<Repository[]>('/api/repositories');
    return res.data;
  },
  connectRepository: async (data: ConnectRepositoryInput): Promise<Repository> => {
    const res = await api.post<Repository>('/api/repositories/connect', data);
    return res.data;
  },
  disconnectRepository: async (id: string): Promise<{ status: string }> => {
    const res = await api.delete<{ status: string }>(`/api/repositories/${id}`);
    return res.data;
  },
  getRepositoryStatus: async (id: string): Promise<any> => {
    const res = await api.get(`/api/repositories/${id}/status`);
    return res.data;
  },
};

export const indexingApi = {
  start: async (repoId: string, forceFull = false): Promise<IndexingJob> => {
    const res = await api.post<IndexingJob>(`/api/repositories/${repoId}/index`, { force_full: forceFull });
    return res.data;
  },
  reindex: async (repoId: string): Promise<IndexingJob> => {
    const res = await api.post<IndexingJob>(`/api/repositories/${repoId}/reindex`);
    return res.data;
  },
  retry: async (repoId: string, jobId: string): Promise<IndexingJob> => {
    const res = await api.post<IndexingJob>(`/api/repositories/${repoId}/index/jobs/${jobId}/retry`);
    return res.data;
  },
  status: async (repoId: string): Promise<IndexingStatus> => {
    const res = await api.get<IndexingStatus>(`/api/repositories/${repoId}/index/status`);
    return res.data;
  },
  jobs: async (repoId: string, limit = 10, skip = 0): Promise<IndexingJob[]> => {
    const res = await api.get<IndexingJob[]>(`/api/repositories/${repoId}/index/jobs`, { params: { limit, skip } });
    return res.data;
  },
  job: async (repoId: string, jobId: string): Promise<IndexingJob> => {
    const res = await api.get<IndexingJob>(`/api/repositories/${repoId}/index/jobs/${jobId}`);
    return res.data;
  },
  files: async (repoId: string, q?: string): Promise<IndexedFileInfo[]> => {
    const res = await api.get<IndexedFileInfo[]>(`/api/repositories/${repoId}/index/files`, {
      params: q ? { q } : {},
    });
    return res.data;
  },
  chunks: async (repoId: string, fileId: string): Promise<ChunkInfo[]> => {
    const res = await api.get<ChunkInfo[]>(`/api/repositories/${repoId}/index/files/${fileId}/chunks`);
    return res.data;
  },
};

export interface NeighborhoodParams {
  path: string;
  qualifiedName?: string | null;
  direction?: 'up' | 'down' | 'both';
  depth?: number;
  types?: string[];
  includePossible?: boolean;
  limit?: number;
}

/** Repeated query parameters as FastAPI expects them (types=A&types=B). */
function graphParams(params: Record<string, unknown>): URLSearchParams {
  const out = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    if (Array.isArray(value)) value.forEach((v) => out.append(key, String(v)));
    else out.append(key, String(value));
  });
  return out;
}

export const graphApi = {
  status: async (repoId: string): Promise<GraphStatusInfo> => {
    const res = await api.get<GraphStatusInfo>(`/api/repositories/${repoId}/graph/status`);
    return res.data;
  },
  rebuild: async (repoId: string): Promise<IndexingJob> => {
    const res = await api.post<IndexingJob>(`/api/repositories/${repoId}/graph/rebuild`);
    return res.data;
  },
  overview: async (repoId: string, level: 'module' | 'file' = 'module', limit = 60): Promise<GraphOverview> => {
    const res = await api.get<GraphOverview>(`/api/repositories/${repoId}/graph/overview`, { params: { level, limit } });
    return res.data;
  },
  search: async (repoId: string, q: string, kind?: string, limit = 20): Promise<GraphSearchResult> => {
    const res = await api.get<GraphSearchResult>(`/api/repositories/${repoId}/graph/search`, {
      params: graphParams({ q, kind, limit }),
    });
    return res.data;
  },
  neighborhood: async (repoId: string, p: NeighborhoodParams): Promise<Subgraph> => {
    const res = await api.get<Subgraph>(`/api/repositories/${repoId}/graph/neighborhood`, {
      params: graphParams({
        path: p.path, qualified_name: p.qualifiedName, direction: p.direction, depth: p.depth, types: p.types,
        include_possible: p.includePossible, limit: p.limit,
      }),
    });
    return res.data;
  },
  callers: async (repoId: string, path: string, qualifiedName: string, includePossible = true, offset = 0, limit = 50): Promise<GraphRelations> => {
    const res = await api.get<GraphRelations>(`/api/repositories/${repoId}/graph/callers`, {
      params: graphParams({ path, qualified_name: qualifiedName, include_possible: includePossible, offset, limit }),
    });
    return res.data;
  },
  callees: async (repoId: string, path: string, qualifiedName?: string | null, offset = 0, limit = 50): Promise<GraphRelations> => {
    const res = await api.get<GraphRelations>(`/api/repositories/${repoId}/graph/callees`, {
      params: graphParams({ path, qualified_name: qualifiedName, offset, limit }),
    });
    return res.data;
  },
  dependents: async (repoId: string, path: string, depth = 1, offset = 0, limit = 50): Promise<GraphRelations> => {
    const res = await api.get<GraphRelations>(`/api/repositories/${repoId}/graph/dependents`, {
      params: graphParams({ path, depth, offset, limit }),
    });
    return res.data;
  },
  impact: async (
    repoId: string,
    targets: ImpactTargetInput[],
    options: { depth?: number; includePossible?: boolean; includeTests?: boolean } = {},
  ): Promise<ImpactResult> => {
    const res = await api.post<ImpactResult>(`/api/repositories/${repoId}/graph/impact`, {
      targets,
      depth: options.depth ?? 3,
      include_possible: options.includePossible ?? true,
      include_tests: options.includeTests ?? true,
    });
    return res.data;
  },
};

export const chatApi = {
  listConversations: async (repoId: string): Promise<ConversationSummary[]> => {
    const res = await api.get<ConversationSummary[]>(`/api/repositories/${repoId}/conversations`);
    return res.data;
  },
  createConversation: async (repoId: string, title?: string): Promise<ConversationSummary> => {
    const res = await api.post<ConversationSummary>(`/api/repositories/${repoId}/conversations`, title ? { title } : {});
    return res.data;
  },
  getConversation: async (conversationId: string): Promise<ConversationDetail> => {
    const res = await api.get<ConversationDetail>(`/api/conversations/${conversationId}`);
    return res.data;
  },
  renameConversation: async (conversationId: string, title: string): Promise<ConversationSummary> => {
    const res = await api.patch<ConversationSummary>(`/api/conversations/${conversationId}`, { title });
    return res.data;
  },
  deleteConversation: async (conversationId: string): Promise<void> => {
    await api.delete(`/api/conversations/${conversationId}`);
  },
  listMessages: async (conversationId: string): Promise<ChatMessage[]> => {
    const res = await api.get<ChatMessage[]>(`/api/conversations/${conversationId}/messages`);
    return res.data;
  },
  sendMessage: async (conversationId: string, content: string): Promise<ChatTurn> => {
    // Retrieval + generation can take a while; allow up to two minutes.
    const res = await api.post<ChatTurn>(`/api/conversations/${conversationId}/messages`, { content }, { timeout: 120_000 });
    return res.data;
  },
  getSource: async (repoId: string, path: string): Promise<SourceFile> => {
    const res = await api.get<SourceFile>(`/api/repositories/${repoId}/index/source`, { params: { path } });
    return res.data;
  },
};

export interface FindingFilters {
  category?: FindingCategory;
  severity?: FindingSeverity;
  kind?: FindingKind;
}

/** Phase 5 PR analysis. Every call is read-only towards GitHub. */
export const pullRequestApi = {
  list: async (repoId: string, state = 'open', skip = 0, limit = 50): Promise<PullRequestList> => {
    const res = await api.get<PullRequestList>(`/api/repositories/${repoId}/pull-requests`, {
      params: { state, skip, limit },
    });
    return res.data;
  },
  sync: async (repoId: string): Promise<SyncResult> => {
    const res = await api.post<SyncResult>(`/api/repositories/${repoId}/pull-requests/sync`, undefined, { timeout: 60_000 });
    return res.data;
  },
  get: async (prId: string): Promise<PullRequestDetail> => {
    const res = await api.get<PullRequestDetail>(`/api/pull-requests/${prId}`);
    return res.data;
  },
  analyze: async (prId: string, force = false): Promise<AnalysisRequestResult> => {
    const res = await api.post<AnalysisRequestResult>(`/api/pull-requests/${prId}/analyses`, { force });
    return res.data;
  },
  report: async (analysisId: string): Promise<AnalysisReport> => {
    const res = await api.get<AnalysisReport>(`/api/pr-analyses/${analysisId}`);
    return res.data;
  },
  findings: async (analysisId: string, filters: FindingFilters = {}): Promise<Finding[]> => {
    const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => Boolean(v)));
    const res = await api.get<Finding[]>(`/api/pr-analyses/${analysisId}/findings`, { params });
    return res.data;
  },
  hunks: async (analysisId: string, path: string): Promise<FileHunks> => {
    const res = await api.get<FileHunks>(`/api/pr-analyses/${analysisId}/files/hunks`, { params: { path } });
    return res.data;
  },
  cancel: async (analysisId: string): Promise<AnalysisSummary> => {
    const res = await api.post<AnalysisSummary>(`/api/pr-analyses/${analysisId}/cancel`);
    return res.data;
  },
  history: async (params: { repository_id?: string; status?: AnalysisStatus; skip?: number; limit?: number } = {}): Promise<AnalysisHistory> => {
    const query = Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== ''));
    const res = await api.get<AnalysisHistory>('/api/pr-analyses', { params: query });
    return res.data;
  },
};

export const authApi = {
  getLoginUrl: async (): Promise<{ url: string }> => {
    const res = await api.get<{ url: string }>('/api/auth/github');
    return res.data;
  },
  getMe: async (): Promise<CurrentUserResponse> => {
    const res = await api.get<CurrentUserResponse>('/api/auth/me');
    return res.data;
  },
  logout: async (): Promise<void> => {
    try {
      await api.post('/api/auth/logout');
    } finally {
      sessionToken.clear();
    }
  },
};

export default api;
