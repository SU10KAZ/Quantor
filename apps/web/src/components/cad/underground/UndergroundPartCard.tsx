'use client';

import { useEffect, useRef, type FC } from 'react';

import { WetConfirm } from '@/components/cad/wet/WetConfirm';
import { Button, cx } from '@/components/ui';
import { formatNumber } from '@/lib/cad/view-format';

import { isAbsent, type IPartActions, type Part } from './types';
import { canAccept, reasonText } from './underground-codes';
import {
  KIND_LABELS,
  LOCATION_LABELS,
  SECTIONS,
  formatArea,
  formatLength,
} from './underground-texts';
import { ScaleLink, SheetNameText } from './UndergroundSheet';

interface IPartCardProps {
  readonly projectId: string;
  readonly part: Part;
  readonly parts: readonly Part[];
  readonly active: boolean;
  readonly actions: IPartActions;
  /** Составы есть: у участка без состава это стоит сказать. */
  readonly hasTemplates: boolean;
  readonly onShow: (part: Part) => void;
}

const heightText = (part: Part): string[] => {
  const { height_min_m: low, height_max_m: high } = part;
  if (low === null || high === null) return [];
  return low === high
    ? [`высота ${formatLength(low)}`]
    : [`высота от ${formatNumber(low, 2)} до ${formatLength(high)}`];
};

/** Из чего сложилась площадь: только то, что сервер посчитал. */
const detailText = (part: Part): string => {
  if (isAbsent(part)) {
    return [
      `По проекту нет · длина ${part.length_m === null ? 'не определена' : formatLength(part.length_m)}`,
      ...(part.cut_m ? [`за стыком листов ${formatLength(part.cut_m)}`] : []),
    ].join(' · ');
  }
  return [
    ...(part.params.kind === 'wall' ? [LOCATION_LABELS[part.params.location]] : []),
    ...(part.params.kind === 'slope' && part.rows_m2.length > 0
      ? [`типоразмеров: ${part.rows_m2.length}`]
      : []),
    ...(part.length_m === null ? [] : [`длина ${formatLength(part.length_m)}`]),
    ...heightText(part),
    ...(part.ground_gap_m ? [`до отметки земли не дальше ${formatLength(part.ground_gap_m)}`] : []),
    ...(part.raise_m2 ? [`выше земли ${formatArea(part.raise_m2)}`] : []),
    ...(part.doors_m2 ? [`двери −${formatArea(part.doors_m2)}`] : []),
    ...(part.cut_m2 ? [`за стыком листов ${formatArea(part.cut_m2)}`] : []),
    ...(part.cut_m ? [`за стыком листов ${formatLength(part.cut_m)}`] : []),
  ].join(' · ');
};

const decisionText = (part: Part): readonly [string, string] => {
  if (part.decision === 'excluded') return ['не считаем', 'text-muted'];
  if (part.decision === null) return ['не проверено', 'text-warning'];
  // Площади у такого места нет, и в итог оно не входит по смыслу, а не из-за ошибки.
  if (isAbsent(part)) {
    return part.reasons.length === 0
      ? ['принято', 'text-success']
      : ['принято, но есть замечание', 'text-danger'];
  }
  return part.counted
    ? ['принято', 'text-success']
    : ['принято, но в итог не вошло', 'text-danger'];
};

/** Виды, которые делят один раздел: в остальных вид ясен из заголовка. */
const MIXED_KINDS: ReadonlySet<Part['kind']> = new Set(
  SECTIONS.flatMap(({ kinds }) => (kinds.length > 1 ? kinds : [])),
);

const SCALE_REASONS: readonly string[] = ['calibration_missing', 'calibration_changed'];

/** Участок: площадь, источник, что не так и решение. */
export const UndergroundPartCard: FC<IPartCardProps> = ({
  projectId,
  part,
  parts,
  active,
  actions,
  hasTemplates,
  onShow,
}) => {
  const card = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (active) void card.current?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  const { canWrite, pending, locked } = actions;
  const [status, statusClass] = decisionText(part);
  const absent = isAbsent(part);
  const details = detailText(part);
  const acceptable = canAccept(part);
  const outdated = part.reasons.includes('calibration_changed');
  const decide = (decision: Part['decision']) => actions.onDecide([part.id], decision);
  const button = 'max-md:h-[44px]';

  return (
    <li
      ref={card}
      aria-label={part.name}
      aria-current={active || undefined}
      className={cx(
        'flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border p-[var(--s-4)] text-xs [overflow-wrap:anywhere]',
        active ? 'border-accent bg-accent-soft' : 'border-border',
      )}
    >
      <div className="flex min-w-0 items-baseline justify-between gap-[var(--s-3)]">
        <span className="min-w-0 text-sm font-medium">{part.name}</span>
        {!absent && (
          <strong
            className={cx(
              'shrink-0 text-sm',
              part.area_m2 === null && 'font-medium text-warning',
              part.decision === 'excluded' && 'font-normal text-muted line-through',
            )}
          >
            {formatArea(part.area_m2)}
          </strong>
        )}
      </div>
      <p className="flex flex-wrap gap-x-[var(--s-3)]">
        <span className={cx('font-medium', statusClass)}>{status}</span>
        {part.assumed && (
          <span className="font-medium text-warning">
            {part.assumption ? 'допущение' : 'допущение в составе'}
          </span>
        )}
        {MIXED_KINDS.has(part.kind) && (
          <span className="text-muted">{KIND_LABELS[part.kind].toLowerCase()}</span>
        )}
      </p>
      {details !== '' && <p>{details}</p>}
      {part.reasons.map((reason) => (
        <p key={reason} className="text-warning">
          {reasonText(reason, part, parts)}{' '}
          {canWrite && part.sheet !== null && SCALE_REASONS.includes(reason) && (
            <ScaleLink projectId={projectId} sheet={part.sheet} />
          )}
        </p>
      ))}
      <p className="text-muted">
        {part.source_note === '' ? 'Источник не указан' : `Источник: ${part.source_note}`}
        {part.sheet !== null && (
          <>
            {' · обведено: '}
            <SheetNameText projectId={projectId} sheet={part.sheet} />
          </>
        )}
      </p>
      {!absent && (part.template_name !== null || hasTemplates) && (
        <p className={cx(part.template_name === null ? 'text-warning' : 'text-muted')}>
          {part.template_name === null ? 'Состав не выбран' : `Состав: ${part.template_name}`}
        </p>
      )}
      <div className="flex min-w-0 flex-wrap items-center gap-[var(--s-2)]">
        {canWrite && part.decision !== 'accepted' && (
          <Button
            compact
            variant="primary"
            className={button}
            aria-label={`Принять: ${part.name}`}
            disabled={pending || !acceptable}
            onClick={() => decide('accepted')}
          >
            Принять
          </Button>
        )}
        {canWrite && part.decision === 'accepted' && outdated && (
          <Button
            compact
            variant="primary"
            className={button}
            aria-label={`Подтвердить: ${part.name}`}
            disabled={pending || !acceptable}
            onClick={() => decide('accepted')}
          >
            Подтвердить
          </Button>
        )}
        {canWrite && part.decision !== 'excluded' && (
          <Button
            compact
            className={button}
            aria-label={`Не считать: ${part.name}`}
            disabled={pending}
            onClick={() => decide('excluded')}
          >
            Не считать
          </Button>
        )}
        {canWrite && part.decision !== null && (
          <Button
            compact
            variant="ghost"
            className={button}
            aria-label={`Вернуть на проверку: ${part.name}`}
            disabled={pending}
            onClick={() => decide(null)}
          >
            Вернуть на проверку
          </Button>
        )}
        {part.sheet !== null && (
          <Button
            compact
            variant="ghost"
            className={button}
            aria-label={`Показать на листе: ${part.name}`}
            onClick={() => onShow(part)}
          >
            Показать
          </Button>
        )}
        {canWrite && (
          <>
            <Button
              compact
              variant="ghost"
              className={button}
              aria-label={`Изменить: ${part.name}`}
              disabled={pending || locked}
              onClick={() => actions.onEdit(part)}
            >
              Изменить
            </Button>
            <WetConfirm
              action="Удалить"
              label={`Удалить: ${part.name}`}
              question="Удалить участок? Вернуть его нельзя."
              disabled={pending || locked}
              onConfirm={() => actions.onDelete(part)}
            />
          </>
        )}
      </div>
    </li>
  );
};
