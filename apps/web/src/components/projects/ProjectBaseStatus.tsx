'use client';

import type { TenderBaseStatusRead } from '@quantor/api-client';
import Link from 'next/link';
import type { FC } from 'react';

import { Button, StatusBadge, buttonClassName, type BadgeTone } from '@/components/ui';
import { CAD_FEATURE } from '@/lib/cad/access';
import { useFeatures } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { TENDER_CALC_READ, TENDER_EXCHANGE_FEATURE } from '@/lib/tender/access';
import { tenderBaseDownloadUrl, useTenderBaseStatus } from '@/lib/tender/queries';

const STATES: Record<TenderBaseStatusRead['state'], { label: string; tone: BadgeTone }> = {
  waiting: { label: 'Ждём сетку осей', tone: 'neutral' },
  queued: { label: 'В очереди', tone: 'accent' },
  running: { label: 'Собираем базу…', tone: 'accent' },
  released: { label: 'Выпущена', tone: 'success' },
  failed: { label: 'Не удалось выпустить', tone: 'danger' },
  revoked: { label: 'Выпуск отозван', tone: 'warning' },
};

const LINK =
  'inline-flex items-center text-accent underline-offset-4 hover:underline max-lg:min-h-[44px]';

/** База общая для проекта: смена выбранного документа не меняет выпуск. */
export const ProjectBaseStatus: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const features = useFeatures();
  const enabled = features[TENDER_EXCHANGE_FEATURE] === true;
  const cadEnabled = features[CAD_FEATURE] === true;
  const canRead = useHasPermission(TENDER_CALC_READ);
  const query = useTenderBaseStatus(projectId, enabled && canRead);
  if (!enabled) return null;

  const href = `/projects/${projectId}/calcs`;
  const base = query.data;
  const badge = base && STATES[base.state];
  return (
    <aside
      aria-label="База объекта для TENDER"
      className="mb-[var(--s-4)] flex shrink-0 flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-2)] rounded-[var(--radius-md)] border border-border bg-surface px-[var(--s-6)] py-[var(--s-3)] text-xs"
    >
      {canRead ? (
        <>
          <div className="flex flex-1 basis-[250px] flex-wrap items-center gap-x-[var(--s-3)] gap-y-[var(--s-1)]">
            <strong className="text-sm font-medium">База для TENDER</strong>
            <span role="status">
              {query.isError ? (
                <Button compact onClick={() => void query.refetch()}>
                  Обновить статус
                </Button>
              ) : base && badge ? (
                <StatusBadge tone={badge.tone}>
                  {base.state === 'waiting' && !cadEnabled ? 'Нет выпуска' : badge.label}
                </StatusBadge>
              ) : (
                'Загрузка…'
              )}
            </span>
            {base?.state === 'waiting' && cadEnabled && (
              <span className="basis-full text-muted">
                База появится автоматически, когда планы из расчёта будут совмещены по осям в
                «Здании».
              </span>
            )}
            {base?.state === 'released' && (
              <span className="text-muted tabular">
                №{base.number} · видов: {base.views_count}
              </span>
            )}
          </div>
          {base?.release_id && (
            <a
              href={tenderBaseDownloadUrl(projectId, base.release_id)}
              className={buttonClassName({ compact: true })}
              download
            >
              {base.state === 'released' ? 'Скачать ZIP' : `Скачать предыдущую №${base.number}`}
            </a>
          )}
          <Link className={LINK} href={`${href}?tab=base`}>
            История выпусков
          </Link>
          <Link className={LINK} href={href}>
            Расчёты и доступ
          </Link>
        </>
      ) : (
        <Link className={LINK} href={`${href}?tab=tokens`}>
          Доступ к TENDER
        </Link>
      )}
    </aside>
  );
};
