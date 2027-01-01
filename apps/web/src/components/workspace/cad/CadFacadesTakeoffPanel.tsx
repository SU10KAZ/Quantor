'use client';

import type { FacadeTakeoffRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button, ButtonLink, SkeletonRows, StatusBadge } from '@/components/ui';
import { facadeAreaTotals, hasTakeoffConflict } from '@/lib/cad/facades-v2';
import {
  FACADE_KIND_LABELS,
  facadeIssueText,
  facadeSystemText,
} from '@/lib/cad/facades-v2-queries';
import { formatNumber } from '@/lib/cad/view-format';

interface ICadFacadesTakeoffPanelProps {
  readonly projectId: string;
  /** `null` - ведомость ещё не пришла или не посчитана. */
  readonly takeoff: FacadeTakeoffRead | null;
  /** Причина отказа; остальная вкладка при этом работает. */
  readonly error: string | null;
  readonly onReload: () => void;
}

const TH = 'px-[var(--s-2)] py-[var(--s-1)] font-medium';
const TD = 'tabular mono px-[var(--s-2)] py-[var(--s-1)] text-right';

const Total: FC<{ readonly label: string; readonly value: number | null }> = ({ label, value }) => (
  <div className="flex flex-col">
    <dt className="text-xs text-muted">{label}</dt>
    <dd className="tabular m-0 text-md font-semibold">{formatNumber(value, 2, 'м²')}</dd>
  </div>
);

const Summary: FC<{ readonly takeoff: FacadeTakeoffRead }> = ({ takeoff }) => {
  const totals = facadeAreaTotals(takeoff.views);
  const conflict = hasTakeoffConflict(takeoff);
  return (
    <>
      <div className="flex flex-wrap items-center gap-[var(--s-2)] text-xs text-muted">
        {conflict && <StatusBadge tone="danger">Конфликт</StatusBadge>}
        {takeoff.incomplete && <StatusBadge tone="warning">Неполно</StatusBadge>}
        {!conflict && !takeoff.incomplete && takeoff.views.length > 0 && (
          <StatusBadge tone="success">Без замечаний</StatusBadge>
        )}
        <span>Посчитано видов: {takeoff.views.length}</span>
      </div>
      {takeoff.views.length === 0 ? (
        <p className="text-xs text-muted">
          Посчитанных фасадов нет: примите векторный вид, привязанный к зданию.
        </p>
      ) : (
        <>
          <dl
            aria-label="Итоги площадей фасада"
            className="m-0 flex flex-wrap gap-x-[var(--s-6)] gap-y-[var(--s-3)]"
          >
            <Total label="Брутто" value={totals.grossM2} />
            <Total label="Вычет проёмов" value={totals.deductedM2} />
            <Total label="Нетто" value={totals.netM2} />
            <Total label="Без отделки" value={totals.unclassifiedM2} />
          </dl>
          {totals.rows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-micro" aria-label="Площади по отделке">
                <thead>
                  <tr className="text-right text-muted">
                    <th className={`${TH} text-left`}>Отделка</th>
                    <th className={TH}>Брутто, м²</th>
                    <th className={TH}>Вычет, м²</th>
                    <th className={TH}>Нетто, м²</th>
                  </tr>
                </thead>
                <tbody>
                  {totals.rows.map((row) => (
                    <tr key={row.key}>
                      <td className="px-[var(--s-2)] py-[var(--s-1)]">
                        {FACADE_KIND_LABELS[row.kind]}, {facadeSystemText(row.system)}
                      </td>
                      <td className={TD}>{formatNumber(row.grossM2)}</td>
                      <td className={TD}>{formatNumber(row.deductedM2)}</td>
                      <td className={TD}>{formatNumber(row.netM2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {(takeoff.warnings.length > 0 || takeoff.unavailable.length > 0) && (
        <ul
          aria-label="Замечания ведомости"
          className="m-0 flex flex-col gap-[var(--s-1)] pl-[var(--s-5)] text-xs text-warning"
        >
          {takeoff.warnings.map((code) => (
            <li key={code}>{facadeIssueText(code)}</li>
          ))}
          {takeoff.unavailable.map(({ kind, reason }, index) => (
            <li key={`${kind}:${index}`}>{reason}</li>
          ))}
        </ul>
      )}
    </>
  );
};

/** Площади принятых фасадов ревизии. Итог складывается из зон облицовки и цоколя. */
export const CadFacadesTakeoffPanel: FC<ICadFacadesTakeoffPanelProps> = ({
  projectId,
  takeoff,
  error,
  onReload,
}) => (
  <section
    aria-label="Площади фасадов"
    className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
  >
    <h4 className="text-sm font-semibold">Площади фасадов</h4>
    {takeoff !== null ? (
      <Summary takeoff={takeoff} />
    ) : error !== null ? (
      <div className="flex flex-col items-start gap-[var(--s-2)]">
        <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
          Площади не посчитаны. {error}
        </p>
        <Button compact onClick={onReload} className="max-md:h-[44px]">
          Повторить
        </Button>
      </div>
    ) : (
      <div role="status" aria-label="Считаем площади фасадов">
        <SkeletonRows rows={2} />
      </div>
    )}
    <ButtonLink
      href={`/projects/${projectId}/vor?view=vor`}
      compact
      className="self-start max-md:h-[44px]"
    >
      Открыть связь с ВОР
    </ButtonLink>
  </section>
);
