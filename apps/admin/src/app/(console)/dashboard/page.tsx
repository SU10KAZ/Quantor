'use client';

import { readiness, type ReadinessResponse } from '@quantor/api-client';
import { Button, StatusBadge } from '@quantor/ui';
import { useQuery } from '@tanstack/react-query';
import Link from 'next/link';

import { Glyph } from '@/components/common/Glyph';
import { Section } from '@/components/common/Section';
import { AccessRequestsCard } from '@/components/users/AccessRequestsCard';
import { env } from '@/lib/env';
import {
  useFeatureFlags,
  useJobStats,
  useMeta,
  usePendingUsersCount,
  useTenderHubStatus,
} from '@/lib/queries';
import { NOT_MEASURED, statusView, type ProbeStatus } from '@/lib/status';

const COMPONENT_STATUS: Record<string, ProbeStatus> = {
  ok: 'healthy',
  outdated: 'degraded',
  degraded: 'degraded',
  unavailable: 'unavailable',
};
const SERVICES = [
  ['database', 'PostgreSQL'],
  ['database_schema', 'Схема базы'],
  ['object_storage', 'Объектное хранилище'],
] as const;
const AUTH_MODE_LABEL = {
  oidc: 'Провайдер OIDC',
  local: 'Почта и пароль',
  dev: 'Без проверки',
} as const;

// При отказе обязательной службы API возвращает результат проверки с HTTP 503.
// Прокси может вернуть вместо него собственную страницу ошибки.
const isReport = (value: unknown): value is ReadinessResponse =>
  typeof value === 'object' &&
  value !== null &&
  'status' in value &&
  value.status === 'degraded' &&
  'schema_revision' in value &&
  typeof value.schema_revision === 'string' &&
  'components' in value &&
  Array.isArray(value.components) &&
  value.components.every(
    (item: unknown) =>
      typeof item === 'object' &&
      item !== null &&
      'name' in item &&
      typeof item.name === 'string' &&
      'status' in item &&
      ['ok', 'degraded', 'outdated', 'unavailable'].includes(String(item.status)) &&
      'duration_ms' in item &&
      typeof item.duration_ms === 'number' &&
      (!('detail' in item) || item.detail == null || typeof item.detail === 'string'),
  );

const Page = () => {
  const meta = useMeta();
  const flags = useFeatureFlags();
  const tenderhub = useTenderHubStatus();
  const stats = useJobStats();
  const pending = usePendingUsersCount();
  const health = useQuery({
    queryKey: ['readiness'],
    queryFn: async () => {
      const result = await readiness({ throwOnError: false });
      if (result.data) return result.data;
      if (result.response?.status === 503 && isReport(result.error)) return result.error;
      throw new Error('Проверка недоступна');
    },
    retry: false,
  });
  const queries = [meta, flags, tenderhub, stats, pending, health];
  const refreshing = queries.some((query) => query.isFetching);
  const failed = queries.some((query) => query.isError);
  const updated = Math.min(...queries.map((query) => query.dataUpdatedAt));
  const jobs = stats.isError ? undefined : stats.data;
  const auth = meta.isError ? undefined : meta.data?.auth_mode;
  const integration = tenderhub.isError ? undefined : tenderhub.data;
  const ready: ReadinessResponse | undefined = health.isError ? undefined : health.data;
  const unavailable = ready?.components.some(
    (item) => item.required !== false && item.status !== 'ok',
  );
  const metrics = [
    ['queued', 'В очереди', jobs?.queued, 'accent'],
    ['running', 'Выполняется', jobs?.running, 'accent'],
    [
      'failed',
      'Отказы заданий за сутки',
      jobs?.failed_recently,
      jobs?.failed_recently ? 'danger' : 'neutral',
    ],
    [
      'workers',
      'Исполнители заданий',
      jobs ? `${jobs.workers_alive} из ${jobs.workers_total}` : undefined,
      !jobs
        ? 'neutral'
        : jobs.workers_alive === 0
          ? 'danger'
          : jobs.workers_alive < jobs.workers_total
            ? 'warning'
            : 'success',
    ],
  ] as const;

  return (
    <Section
      title="Обзор"
      description={
        failed
          ? 'Часть данных недоступна. Повторите запрос.'
          : refreshing
            ? 'Обновляем показатели…'
            : updated
              ? `Данные на ${new Date(updated).toLocaleTimeString('ru-RU')}`
              : 'Состояние платформы'
      }
      actions={
        <Button
          icon={<Glyph name="refresh" size={16} />}
          loading={refreshing}
          onClick={() => queries.forEach((query) => void query.refetch())}
        >
          Обновить
        </Button>
      }
    >
      {unavailable && (
        <Link href="/health" className="rounded-lg bg-danger-soft p-3 text-sm text-danger">
          Сбой обязательных компонентов. Открыть диагностику →
        </Link>
      )}
      <AccessRequestsCard withLink />
      <section aria-label="Задания и исполнители" className="metrics">
        {metrics.map(([key, label, value, tone]) => (
          <Link
            className="metric panel"
            key={key}
            href={key === 'workers' ? '/jobs' : '/jobs?status=' + key}
          >
            <div className="metric-main" data-tone={tone}>
              <span className="metric-icon">
                <Glyph name={key} size={21} />
              </span>
              <strong className="tabular">{value ?? NOT_MEASURED}</strong>
              <span className="metric-label">{label}</span>
            </div>
            <Glyph name="next" size={16} />
          </Link>
        ))}
      </section>
      {jobs?.workers_alive === 0 && (
        <p role="alert" className="text-sm text-danger">
          Нет активных исполнителей. Новые задания остаются в очереди.
        </p>
      )}
      <div className="overview-lists">
        <section className="panel">
          <header>
            <h2>Состояние системы</h2>
            <Link href="/health">
              Диагностика <Glyph name="arrow" size={16} />
            </Link>
          </header>
          {SERVICES.map(([name, label]) => {
            const item = ready?.components.find((component) => component.name === name);
            const view = statusView(
              item ? (COMPONENT_STATUS[item.status] ?? 'unknown') : 'unknown',
            );
            return (
              <div key={name} className="info-row">
                <Glyph name={name} />
                <div>
                  {label}
                  {item?.detail && <small>{item.detail}</small>}
                </div>
                {item && (
                  <span className="tabular text-xs text-muted">
                    {item.duration_ms.toLocaleString('ru-RU')} мс
                  </span>
                )}
                <StatusBadge tone={view.tone}>{view.label}</StatusBadge>
              </div>
            );
          })}
          <footer>
            Ревизия схемы <span className="mono">{ready?.schema_revision ?? NOT_MEASURED}</span>
          </footer>
        </section>
        <section className="panel">
          <header>
            <h2>Конфигурация</h2>
            <Link href="/settings">
              Настройки <Glyph name="arrow" size={16} />
            </Link>
          </header>
          <div className="info-row">
            <Glyph name="auth" />
            <div>Способ входа</div>
            <span className={auth === 'dev' ? 'text-warning' : undefined}>
              {auth ? AUTH_MODE_LABEL[auth] : NOT_MEASURED}
            </span>
          </div>
          <Link href="/feature-flags" className="info-row">
            <Glyph name="feature-flags" />
            <div>Включено возможностей</div>
            <span className="tabular">
              {flags.data && !flags.isError
                ? `${flags.data.filter((flag) => flag.effective).length} из ${flags.data.length}`
                : NOT_MEASURED}
            </span>
            <Glyph name="next" size={15} />
          </Link>
          <Link href="/integrations" className="info-row">
            <Glyph name="integrations" />
            <div>
              TenderHUB
              {integration?.configured && (
                <small>Связанных проектов · {integration.linked_project_count}</small>
              )}
            </div>
            <StatusBadge tone={integration?.configured ? 'success' : 'neutral'}>
              {!integration ? 'неизвестно' : integration.configured ? 'настроен' : 'не настроен'}
            </StatusBadge>
            <Glyph name="next" size={15} />
          </Link>
          <footer>
            Сборка {env.buildVersion} · API{' '}
            {meta.data && !meta.isError
              ? `${meta.data.api_version} · схема ${meta.data.schema_version} · ${meta.data.environment}`
              : NOT_MEASURED}
          </footer>
        </section>
      </div>
    </Section>
  );
};

export default Page;
