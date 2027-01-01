import type { VorFillRead, VorReadinessRead } from '@quantor/api-client';
import { useId, type FC, type ReactNode } from 'react';

import { Button, cx, SegmentedControl } from '@/components/ui';
import {
  hasVorFilters,
  NO_VOR_FILTERS,
  unmarkedVorRisks,
  type IVorFilters,
  type IVorShown,
  type VorContour,
  type VorDomain,
  type VorStatus,
} from '@/lib/cad/vor-trace-queries';

interface IVorReadinessBarProps {
  /** `null` - счётчики ещё не пришли или не посчитаны: фильтры и выгрузка от них не зависят. */
  readonly readiness: VorReadinessRead | null;
  readonly failed: boolean;
  readonly fill: VorFillRead;
  readonly shown: IVorShown;
  readonly filters: IVorFilters;
  readonly canExport: boolean;
  readonly exporting: boolean;
  readonly onFilters: (filters: IVorFilters) => void;
  readonly onExport: () => void;
}

interface IOption<T extends string> {
  readonly value: T;
  readonly label: string;
}

const COUNTERS: readonly (IOption<VorStatus> & { readonly tone: string })[] = [
  { value: 'verified', label: 'Подтверждено', tone: 'text-success' },
  { value: 'assumed', label: 'С допущением', tone: 'text-accent' },
  { value: 'review_pending', label: 'На проверке', tone: 'text-text' },
  { value: 'incomplete', label: 'Неполно', tone: 'text-warning' },
  { value: 'clash_open', label: 'Коллизии', tone: 'text-danger' },
  { value: 'hold_do_not_guess', label: 'HOLD', tone: 'text-danger' },
];

const CONTOURS: readonly IOption<VorContour>[] = [
  { value: 'all', label: 'Всё' },
  { value: 'KR', label: 'КР' },
  { value: 'AR', label: 'АР' },
];

const STATUSES: readonly IOption<VorStatus | 'all'>[] = [
  { value: 'all', label: 'Все' },
  { value: 'verified', label: 'Подтверждено' },
  { value: 'assumed', label: 'Допущения' },
  { value: 'review_pending', label: 'На проверке' },
  { value: 'incomplete', label: 'Неполно' },
  { value: 'clash_open', label: 'Коллизии' },
  { value: 'hold_do_not_guess', label: 'HOLD' },
];

const DOMAINS: readonly IOption<VorDomain | 'all'>[] = [
  { value: 'all', label: 'Все' },
  { value: 'monolith', label: 'Монолит' },
  { value: 'masonry', label: 'Кладка' },
  { value: 'door', label: 'Двери' },
  { value: 'lift', label: 'Лифты' },
  { value: 'stair', label: 'Лестницы' },
  { value: 'finish', label: 'Отделка' },
  { value: 'roof', label: 'Кровля' },
  { value: 'waterproofing', label: 'Гидроизоляция' },
  { value: 'facade', label: 'Фасады' },
];

const SELECT =
  'h-[44px] rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-base text-text disabled:opacity-45 md:h-[var(--h-ctl)] md:text-sm';

interface ISelectProps<T extends string> {
  readonly label: string;
  readonly value: T;
  readonly options: readonly IOption<T>[];
  readonly disabled?: boolean;
  readonly onChange: (value: T) => void;
}

const FilterSelect = <T extends string>({
  label,
  value,
  options,
  disabled = false,
  onChange,
}: ISelectProps<T>): ReactNode => (
  <label className="flex items-center gap-[var(--s-3)] text-sm text-muted">
    {label}
    <select
      value={value}
      disabled={disabled}
      onChange={(event) => {
        const next = options.find((option) => option.value === event.target.value);
        if (next !== undefined) onChange(next.value);
      }}
      className={SELECT}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  </label>
);

/** Что не закрыто перед выгрузкой. Нулевые строки не показываются. */
const blockersOf = (readiness: VorReadinessRead): readonly string[] => {
  const count = (status: VorStatus): number => readiness.by_status?.[status] ?? 0;
  const lines: readonly (readonly [string, number])[] = [
    ['Заблокировано, источник не доказан (HOLD)', count('hold_do_not_guess')],
    ['Спорно, открыты коллизии', count('clash_open')],
    ['Неполно, не хватает величин', count('incomplete')],
    ['Ждут приёмки', count('review_pending')],
    ['Посчитано с допущением', count('assumed')],
    ['КР и АР противоречат друг другу', readiness.kr_ar_conflicts],
    ['Риск двойного учёта', readiness.double_allocation_count],
    ['Не связано со строками ВОР', readiness.unlinked_objects],
  ];
  return lines.filter(([, value]) => value > 0).map(([label, value]) => `${label}: ${value}`);
};

const Counters: FC<{ readonly readiness: VorReadinessRead }> = ({ readiness }) => (
  <dl
    aria-label="Счётчики готовности"
    className="m-0 flex flex-wrap gap-x-[var(--s-6)] gap-y-[var(--s-3)]"
  >
    {COUNTERS.map(({ value, label, tone }) => (
      <div key={value} className="flex flex-col">
        <dt className="text-xs text-muted">{label}</dt>
        <dd className={cx('tabular m-0 text-md font-semibold', tone)}>
          {readiness.by_status?.[value] ?? '—'}
        </dd>
      </div>
    ))}
    <div className="flex flex-col">
      <dt className="text-xs text-muted">АР заменено КР</dt>
      <dd className="tabular m-0 text-md font-semibold text-text">
        {readiness.suppressed_ar_count}
      </dd>
    </div>
  </dl>
);

/**
 * Готовность ВОР к выгрузке: счётчики сервера по объектам Quantor, незакрытые вопросы и фильтры
 * таблицы. Вопросы выгрузку не запрещают: файл остаётся черновиком, решает человек.
 */
export const VorReadinessBar: FC<IVorReadinessBarProps> = ({
  readiness,
  failed,
  fill,
  shown,
  filters,
  canExport,
  exporting,
  onFilters,
  onExport,
}) => {
  const hintId = useId();
  const blockers = readiness === null ? [] : blockersOf(readiness);
  const unmarked = readiness === null ? 0 : unmarkedVorRisks(readiness, fill.objects);
  return (
    <section
      aria-label="Готовность к выгрузке"
      className="flex flex-col gap-[var(--s-5)] rounded-[var(--radius-md)] border border-border px-[var(--s-5)] py-[var(--s-5)]"
    >
      {readiness === null ? (
        <p className="m-0 text-sm text-muted">
          {failed
            ? 'Готовность к выгрузке не посчитана. Таблица и Excel доступны'
            : 'Считаем готовность к выгрузке…'}
        </p>
      ) : (
        <>
          <Counters readiness={readiness} />
          {blockers.length > 0 ? (
            <div className="text-sm text-warning">
              <p className="m-0 font-medium">
                Перед выгрузкой проверьте, всего объектов Quantor: {readiness.total_objects}
              </p>
              <ul className="m-0 mt-[var(--s-2)] flex flex-col gap-[var(--s-1)] pl-[var(--s-6)]">
                {blockers.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="m-0 text-sm text-muted">
              {readiness.total_objects > 0
                ? 'Незакрытых вопросов перед выгрузкой нет'
                : 'Объектов Quantor пока нет'}
            </p>
          )}
        </>
      )}

      <div className="flex flex-wrap items-center gap-x-[var(--s-6)] gap-y-[var(--s-4)]">
        <SegmentedControl<VorContour>
          label="Контур"
          value={filters.contour}
          options={CONTOURS}
          onChange={(contour) => onFilters({ ...filters, contour })}
          className="bg-surface-muted"
        />
        <FilterSelect
          label="Статус проверки"
          value={filters.verifiedOnly ? 'verified' : filters.status}
          options={STATUSES}
          disabled={filters.verifiedOnly}
          onChange={(status) => onFilters({ ...filters, status })}
        />
        <FilterSelect
          label="Домен"
          value={filters.domain}
          options={DOMAINS}
          onChange={(domain) => onFilters({ ...filters, domain })}
        />
        <label className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] text-sm md:min-h-[var(--h-ctl)]">
          <input
            type="checkbox"
            checked={filters.verifiedOnly}
            aria-describedby={hintId}
            // Прежний выбор статуса спорил бы с флажком и оставил бы таблицу пустой.
            onChange={(event) =>
              onFilters({ ...filters, status: 'all', verifiedOnly: event.target.checked })
            }
            className="h-[18px] w-[18px] accent-[var(--accent)]"
          />
          Только подтверждённые
        </label>
        {hasVorFilters(filters) && (
          <Button variant="ghost" onClick={() => onFilters(NO_VOR_FILTERS)}>
            Сбросить фильтры
          </Button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-[var(--s-6)] gap-y-[var(--s-4)]">
        <div className="min-w-0 flex-1 basis-[260px] text-xs text-muted">
          {hasVorFilters(filters) && (
            <p className="m-0 text-text">
              Показано позиций: {shown.items.length} из {fill.items.length}, «Нет в ВОР»:{' '}
              {shown.unlinked.length} из {fill.unlinked.length}
            </p>
          )}
          <p id={hintId} className="m-0">
            Фильтры меняют только таблицу: в Excel попадут все позиции
          </p>
          {unmarked > 0 && (
            <p className="m-0 text-warning">
              Коллизии и споры КР/АР считаются отдельно от таблицы. Фильтр статуса не видит
              объектов: {unmarked}. Откройте трассировку строки
            </p>
          )}
        </div>
        {canExport && (
          <Button loading={exporting} onClick={onExport} className="max-md:min-h-[44px]">
            Скачать черновик XLSX
          </Button>
        )}
      </div>
    </section>
  );
};
