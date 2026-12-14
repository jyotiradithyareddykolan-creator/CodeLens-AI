import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Cpu, Database, Layers, Loader2, Search, Server } from 'lucide-react';
import { healthApi } from '../../services/api';
import { ReadinessCheck, ServiceStatus, SystemHealth } from '../../types';

export type CardState = 'checking' | 'healthy' | 'degraded' | 'unavailable' | 'planned';

export interface CardModel {
  key: string;
  title: string;
  state: CardState;
  detail: string;
}

const STATE_LABEL: Record<CardState, string> = {
  checking: 'Checking…',
  healthy: 'Healthy',
  degraded: 'Degraded',
  unavailable: 'Unavailable',
  planned: 'Planned',
};

const STATE_BADGE: Record<CardState, string> = {
  checking: '',
  healthy: 'badge-ok',
  degraded: 'badge-warn',
  unavailable: 'badge-bad',
  planned: '',
};

const REASONS: Record<string, string> = {
  timeout: 'did not respond in time',
  connection_failed: 'connection failed',
  no_workers: 'no worker is running; indexing jobs will wait in the queue',
  broker_unavailable: 'cannot be checked while Redis is unavailable',
};

const reason = (s?: ServiceStatus) => (s?.reason && REASONS[s.reason]) || 'not reachable';
const latency = (s?: ServiceStatus) => (typeof s?.latency_ms === 'number' ? ` · ${Math.round(s.latency_ms)} ms` : '');

/** Turn real /health and /ready?details=true results into card states. Pure for testing. */
export function buildCards(input: {
  health?: SystemHealth;
  healthError: boolean;
  readiness?: ReadinessCheck;
  readinessError: boolean;
  loading: boolean;
}): CardModel[] {
  const { health, healthError, readiness, readinessError, loading } = input;
  const unknown = readinessError || (!loading && !readiness);

  const api: CardModel = { key: 'api', title: 'FastAPI backend', state: 'checking', detail: 'Checking /health…' };
  if (health) {
    api.state = health.status === 'healthy' ? 'healthy' : 'degraded';
    api.detail = `v${health.version} · ${health.environment}`;
  } else if (healthError) {
    api.state = 'unavailable';
    api.detail = 'The API is not responding';
  }

  const card = (key: string, title: string): CardModel => ({ key, title, state: 'checking', detail: 'Checking…' });
  const db = card('database', 'PostgreSQL + pgvector');
  const redis = card('redis', 'Redis (task queue)');
  const workers = card('workers', 'Celery workers');
  if (unknown) {
    for (const c of [db, redis, workers]) {
      c.state = 'unavailable';
      c.detail = 'Status unknown: readiness check failed';
    }
  } else if (readiness) {
    const s = readiness.services ?? {};
    if (s.database?.status === 'ok') {
      if (s.database.engine === 'postgresql' && s.database.vector_extension) {
        db.state = 'healthy';
        db.detail = `Connected · pgvector ${s.database.vector_extension}${latency(s.database)}`;
      } else if (s.database.engine === 'postgresql') {
        db.state = 'degraded';
        db.detail = 'Connected, but the pgvector extension is missing';
      } else {
        db.state = 'degraded';
        db.detail = `Connected to ${s.database.engine ?? 'a non-PostgreSQL database'} · no vector index`;
      }
    } else {
      db.state = 'unavailable';
      db.detail = `Database ${reason(s.database)}`;
    }

    if (s.redis?.status === 'ok') {
      redis.state = 'healthy';
      redis.detail = `Connected${latency(s.redis)}`;
    } else {
      redis.state = 'unavailable';
      redis.detail = `Redis ${reason(s.redis)}`;
    }

    if (!s.workers) {
      workers.state = 'unavailable';
      workers.detail = 'Not reported by the backend';
    } else if (s.workers.status === 'ok') {
      workers.state = 'healthy';
      workers.detail = `${s.workers.count} worker${s.workers.count === 1 ? '' : 's'} online`;
    } else {
      workers.state = s.workers.reason === 'no_workers' ? 'degraded' : 'unavailable';
      workers.detail = `Workers: ${reason(s.workers)}`;
    }
  }

  const retrieval = readiness?.features?.retrieval ?? {};
  const hybrid: CardModel = {
    key: 'retrieval',
    title: 'Hybrid retrieval',
    state: retrieval.hybrid_search === 'implemented' ? 'healthy' : 'planned',
    detail:
      retrieval.hybrid_search === 'implemented'
        ? 'Vector, keyword and symbol search, fused with RRF. Used by codebase chat.'
        : 'Not implemented yet. Vector search exists; keyword and hybrid retrieval arrive in Phase 4.',
  };

  return [api, db, redis, workers, hybrid];
}

const ICONS: Record<string, React.ElementType> = { api: Cpu, database: Database, redis: Server, workers: Layers, retrieval: Search };

/** Live backend dependency status (refreshes every 30 s). */
export const SystemStatusPanel: React.FC = () => {
  const health = useQuery({ queryKey: ['system-health'], queryFn: healthApi.getHealth, refetchInterval: 30_000 });
  const readiness = useQuery({
    queryKey: ['system-readiness'],
    queryFn: () => healthApi.getReadiness(true),
    refetchInterval: 30_000,
  });
  const cards = buildCards({
    health: health.data,
    healthError: health.isError,
    readiness: readiness.data,
    readinessError: readiness.isError,
    loading: readiness.isLoading,
  });

  const problems = cards.filter((c) => c.state === 'degraded' || c.state === 'unavailable').length;

  const summaryTone = readiness.isLoading ? 'bg-ink-faint' : problems ? 'bg-warn' : 'bg-ok';

  return (
    <section className="panel" aria-labelledby="system-status-title">
      <div className="panel-head">
        <div className="flex items-center gap-2">
          <h2 id="system-status-title" className="section-title">System status</h2>
          {(health.isFetching || readiness.isFetching) && <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-faint" aria-label="Refreshing" />}
        </div>
        <p className="meta flex items-center gap-2">
          <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${summaryTone}`} />
          <span className="font-medium text-ink-soft">
            {readiness.isLoading ? 'Checking services…' : problems ? `${problems} need${problems === 1 ? 's' : ''} attention` : 'All services running'}
          </span>
          <span className="hidden text-ink-faint sm:inline">Refreshes every 30 s</span>
        </p>
      </div>
      <ul>
        {cards.map((c) => {
          const Icon = ICONS[c.key] ?? Layers;
          const attention = c.state === 'degraded' || c.state === 'unavailable';
          return (
            <li
              key={c.key}
              data-testid={`status-${c.key}`}
              className={`grid grid-cols-[2rem_minmax(0,1fr)_auto] items-start gap-x-3 border-t border-line/70 px-4 py-3 transition-colors first:border-t-0 hover:bg-sunken sm:grid-cols-[2rem_13rem_minmax(0,1fr)_auto] sm:items-center ${
                attention ? 'bg-warn-soft/40' : ''
              }`}
            >
              <span className="grid h-8 w-8 place-items-center rounded-md border border-line bg-sunken text-ink-muted">
                <Icon className="h-4 w-4" strokeWidth={1.75} />
              </span>
              <p className="pt-1.5 text-sm font-medium text-ink sm:pt-0">{c.title}</p>
              <p className="col-start-2 row-start-2 text-xs leading-5 text-ink-muted sm:col-start-3 sm:row-start-1">{c.detail}</p>
              <span className={`badge col-start-3 row-start-1 mt-1 sm:col-start-4 sm:mt-0 ${STATE_BADGE[c.state]}`}>
                <span className={`badge-dot ${c.state === 'checking' ? 'animate-pulse' : ''}`} />
                {STATE_LABEL[c.state]}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
};
