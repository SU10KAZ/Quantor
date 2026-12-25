'use client';

import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import type { IWorkspaceCadRoof } from '@/components/workspace/cad/types';
import { cadErrorText } from '@/lib/cad/errors';
import {
  formatRoofArea,
  roofAreaNumbers,
  ROOF_STATUS_TEXTS,
  ROOF_WARNING_TEXTS,
} from '@/lib/cad/roof';
import {
  useCadRoofTemplates,
  useDeleteCadRoofDecision,
  useDeleteCadRoofLost,
  usePutCadRoofDecision,
} from '@/lib/cad/roof-queries';
import { useHasPermission } from '@/lib/session';

import { RoofAreaRow } from './RoofAreaRow';
import { RoofTemplates } from './RoofTemplates';

const ACTION = 'max-md:h-[44px]';

/**
 * Раздел «Кровля» (ADR-0064): суммы по решениям, участки и составы проекта. Участки даёт движок,
 * решение и состав - человек; все величины считает сервер. `null` - не определено, а не ноль.
 */
export const RoofPanel: FC<IWorkspaceCadRoof> = ({ data, params, activeAreaId, onSelectArea }) => {
  const canWrite = useHasPermission('document.upload');
  const templates = useCadRoofTemplates(params.projectId);
  const put = usePutCadRoofDecision();
  const clear = useDeleteCadRoofDecision();
  const lost = useDeleteCadRoofLost();
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pending = put.isPending || clear.isPending || lost.isPending;
  const computed = data.status === 'ok' || data.status === 'partial';
  const fail = { onError: (failure: unknown) => setError(cadErrorText(failure)) };
  const decide = (areaId: string, decision: 'accepted' | 'excluded', templateId: string | null) => {
    setError(null);
    const body = { decision, template_id: templateId, walls_sha256: data.walls_sha256 };
    put.mutate({ params, areaId, body }, fail);
  };
  const sums: readonly (readonly [string, number | null])[] = [
    ['Принято', data.accepted_m2],
    ['Не проверено', data.unreviewed_m2],
    ['Исключено', data.excluded_m2],
    ['Принято без состава', data.no_template_m2],
  ];
  // Состояние расчёта уже сказано вверху, потерянные решения - отдельной строкой с кнопкой.
  const warnings = data.warnings.filter(
    ({ code }) =>
      code !== 'roof_not_computed' &&
      code !== 'roof_partial' &&
      (code !== 'decision_lost' || data.lost_decisions === 0),
  );

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-5)]">
      <div className="flex min-w-0 flex-col gap-[var(--s-1)]">
        <p className="text-sm font-medium">
          {data.status === null
            ? (data.message ?? ROOF_STATUS_TEXTS.missing)
            : ROOF_STATUS_TEXTS[data.status]}
        </p>
        {data.status !== null && data.message !== null && (
          <p className="text-xs break-words text-muted">{data.message}</p>
        )}
      </div>

      <dl
        aria-label="Суммы кровли"
        className="m-0 grid grid-cols-[minmax(0,1fr)_auto] gap-x-[var(--s-3)] gap-y-[var(--s-2)] text-xs"
      >
        {sums.map(([title, value]) => (
          <div key={title} className="contents">
            <dt className="text-muted">{title}</dt>
            <dd className="m-0 text-right font-medium">{formatRoofArea(value)}</dd>
          </div>
        ))}
      </dl>

      {warnings.length > 0 && (
        <ul
          aria-label="Предупреждения кровли"
          className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0"
        >
          {warnings.map((warning) => {
            const numbers = roofAreaNumbers(data.areas, warning.area_ids);
            return (
              <li key={warning.code} className="text-xs break-words text-warning">
                {ROOF_WARNING_TEXTS[warning.code]}
                {numbers.length > 0 && ` Участки: ${numbers.join(', ')}.`}
              </li>
            );
          })}
        </ul>
      )}

      {data.lost_decisions > 0 && (
        <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
          <p className="text-xs text-warning">
            Решения, не нашедшие участка: {data.lost_decisions}
          </p>
          {canWrite && computed && !confirming && (
            <Button
              compact
              className={`self-start ${ACTION}`}
              disabled={pending}
              onClick={() => setConfirming(true)}
            >
              Удалить
            </Button>
          )}
          {canWrite && computed && confirming && (
            <div role="alert" className="flex flex-wrap items-center gap-[var(--s-2)]">
              <span className="text-xs">Удалить эти решения?</span>
              <Button
                compact
                variant="danger"
                className={ACTION}
                disabled={pending}
                onClick={() => {
                  setError(null);
                  lost.mutate(
                    { params, wallsSha256: data.walls_sha256 },
                    { ...fail, onSettled: () => setConfirming(false) },
                  );
                }}
              >
                Удалить
              </Button>
              <Button compact className={ACTION} onClick={() => setConfirming(false)}>
                Отмена
              </Button>
            </div>
          )}
        </div>
      )}

      {error !== null && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}

      {data.areas.length > 0 ? (
        <ul
          aria-label="Участки кровли"
          className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0"
        >
          {data.areas.map((area, index) => (
            <RoofAreaRow
              key={area.id}
              area={area}
              number={index + 1}
              templates={templates.data ?? []}
              selected={area.id === activeAreaId}
              canWrite={canWrite}
              pending={pending}
              onSelect={() => onSelectArea(area.id === activeAreaId ? null : area.id)}
              onAccept={(templateId) => decide(area.id, 'accepted', templateId)}
              onExclude={() => decide(area.id, 'excluded', null)}
              onClear={() => {
                setError(null);
                clear.mutate({ params, areaId: area.id, wallsSha256: data.walls_sha256 }, fail);
              }}
            />
          ))}
        </ul>
      ) : (
        computed && <p className="text-xs text-muted">Участков кровли на листе нет.</p>
      )}

      <RoofTemplates projectId={params.projectId} canWrite={canWrite} />
    </div>
  );
};
