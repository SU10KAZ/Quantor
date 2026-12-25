'use client';

import type { FC } from 'react';

import type { CadRoofAreaRead, CadRoofTemplateRead } from '@quantor/api-client';

import { Button, cx } from '@/components/ui';
import {
  formatRoofArea,
  formatRoofMarks,
  formatRoofSlopes,
  formatRoofVolume,
} from '@/lib/cad/roof';
import { formatNumber } from '@/lib/cad/view-format';

interface IRoofAreaRowProps {
  area: CadRoofAreaRead;
  /** Номер участка по порядку ведомости. */
  number: number;
  templates: readonly CadRoofTemplateRead[];
  selected: boolean;
  /** Право записи; без него решения и состав только читаются. */
  canWrite: boolean;
  /** Идёт запись по любому участку листа. */
  pending: boolean;
  onSelect: () => void;
  onAccept: (templateId: string | null) => void;
  onExclude: () => void;
  onClear: () => void;
}

const DECISION_LABELS = { accepted: 'принят', excluded: 'исключён' } as const;
const BADGE =
  'rounded-[var(--radius-xs)] border border-border px-[var(--s-2)] py-[1px] text-micro text-muted';
const ACTION = 'max-md:h-[44px]';

/** Участок кровли: величины движка, решение человека, состав и слои принятого участка. */
export const RoofAreaRow: FC<IRoofAreaRowProps> = ({
  area,
  number,
  templates,
  selected,
  canWrite,
  pending,
  onSelect,
  onAccept,
  onExclude,
  onClear,
}) => {
  const state = area.conflict
    ? 'конфликт'
    : area.decision === null
      ? 'не проверен'
      : DECISION_LABELS[area.decision];
  // Список составов ещё читается, а у участка состав уже есть: название берётся из ведомости.
  const missingOption =
    area.template_id !== null && !templates.some((item) => item.id === area.template_id);

  return (
    <li
      aria-label={`Участок ${number}`}
      className={cx(
        'flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border p-[var(--s-3)]',
        selected ? 'border-accent' : 'border-border',
      )}
    >
      <button
        type="button"
        aria-pressed={selected}
        aria-label={`Показать участок ${number} на чертеже`}
        onClick={onSelect}
        className="flex min-h-[28px] w-full min-w-0 flex-wrap items-center justify-between gap-[var(--s-2)] text-left max-md:min-h-[44px]"
      >
        <span className="text-sm font-medium">
          №&nbsp;{number} · {formatRoofArea(area.area_m2)}
        </span>
        <span className={BADGE}>{state}</span>
      </button>

      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-[var(--s-3)] gap-y-[var(--s-1)] text-xs">
        <dt className="text-muted">Отметки, м</dt>
        <dd className="m-0 break-words">{formatRoofMarks(area.low_mm, area.high_mm)}</dd>
        <dt className="text-muted">Уклоны</dt>
        <dd className="m-0 break-words">{formatRoofSlopes(area.slopes_permille)}</dd>
        <dt className="text-muted">Периметр</dt>
        <dd className="m-0">{formatNumber(area.perimeter_m, 2, 'м')}</dd>
      </dl>

      {area.source === 'lines' && (
        <p className="text-xs text-warning">по линиям — проверьте контур</p>
      )}
      {area.other_marks_mm.length > 0 && (
        <p className="text-xs text-warning">перепад высот внутри участка</p>
      )}
      {area.outdated_m2 !== null && (
        <p className="text-xs text-warning">
          контур изменился после решения: было {formatRoofArea(area.outdated_m2)} — проверьте заново
        </p>
      )}
      {area.conflict && (
        <p role="alert" className="text-xs text-danger">
          два решения, выберите заново
        </p>
      )}

      {canWrite && (
        <div className="flex flex-wrap gap-[var(--s-2)]">
          {area.decision !== 'accepted' && (
            <Button
              compact
              variant="primary"
              disabled={pending}
              className={ACTION}
              aria-label={`Принять участок ${number}`}
              onClick={() => onAccept(area.previous_template_id)}
            >
              Принять
            </Button>
          )}
          {area.decision !== 'excluded' && (
            <Button
              compact
              disabled={pending}
              className={ACTION}
              aria-label={`Исключить участок ${number}`}
              onClick={onExclude}
            >
              Исключить
            </Button>
          )}
          {(area.decision !== null || area.conflict || area.outdated_m2 !== null) && (
            <Button
              compact
              variant="ghost"
              disabled={pending}
              className={ACTION}
              aria-label={`Снять решение по участку ${number}`}
              onClick={onClear}
            >
              Снять решение
            </Button>
          )}
        </div>
      )}

      {area.decision === 'accepted' &&
        (canWrite ? (
          <label className="flex min-w-0 flex-col gap-[var(--s-1)] text-micro text-muted">
            Состав
            <select
              aria-label={`Состав участка ${number}`}
              value={area.template_id ?? ''}
              disabled={pending}
              onChange={(event) => onAccept(event.target.value || null)}
              className="h-[var(--h-ctl)] w-full min-w-0 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-3)] text-base text-text max-md:h-[44px] md:text-sm"
            >
              <option value="">Состав не задан</option>
              {missingOption && (
                <option value={area.template_id ?? ''}>{area.template_name}</option>
              )}
              {templates.map((template) => (
                <option key={template.id} value={template.id}>
                  {template.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p className="text-xs break-words">Состав: {area.template_name ?? 'не задан'}</p>
        ))}

      {area.decision === 'accepted' && area.layers.length > 0 && (
        <details className="min-w-0">
          <summary className="cursor-pointer text-xs text-accent max-md:leading-[44px]">
            Слои состава: {area.layers.length}
          </summary>
          {/* Список, а не таблица: пять столбцов в панель 300 px не помещаются. */}
          <ul
            aria-label={`Слои участка ${number}`}
            className="m-0 flex list-none flex-col p-0 text-micro"
          >
            {area.layers.map((layer, index) => (
              <li
                key={index}
                className="border-t border-border py-[var(--s-2)] [overflow-wrap:anywhere]"
              >
                <p className="font-medium">
                  {layer.work}
                  {layer.coats > 1 && ` ×${layer.coats}`}
                </p>
                {layer.material !== null && <p className="text-muted">{layer.material}</p>}
                <p>Толщина: {formatNumber(layer.thickness_mm, 1, 'мм')}</p>
                <p>Площадь: {formatRoofArea(layer.area_m2)}</p>
                <p>Объём: {formatRoofVolume(layer)}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
};
