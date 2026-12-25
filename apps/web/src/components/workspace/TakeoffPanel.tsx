'use client';

import { useRef, useState, type FC } from 'react';

import { Button, EmptyState, SegmentedControl, cx } from '@/components/ui';
import type { TakeoffItemQuantityRead, TakeoffItemRead } from '@quantor/api-client';

/** Типы, которые пользователь выбирает при создании строки. */
const GEOMETRY_CHOICES = [
  { value: 'count', label: 'Количество', unit: 'шт' },
  { value: 'line', label: 'Линия', unit: 'м' },
  { value: 'polyline', label: 'Ломаная', unit: 'м' },
  { value: 'polygon', label: 'Площадь', unit: 'м²' },
] as const;

export type TakeoffGeometry = (typeof GEOMETRY_CHOICES)[number]['value'];

/** Как показывается единица строки. Отдельно от API: там она хранится как `pcs`/`m`/`m2`. */
export const UNIT_LABELS: Record<string, string> = { pcs: 'шт', m: 'м', m2: 'м²' };

/**
 * Итог по строке на открытом листе.
 *
 * Раньше здесь показывалось число измерений с единицей строки — «3 м» означало три линии,
 * а читалось как три метра. Теперь показывается величина, а число измерений ушло в
 * подпись: это разные величины, и путать их в смете нельзя.
 *
 * Недоступные измерения считаются отдельно, а не нулями: итог, в котором половина строк
 * «стоила ноль», невозможно ни заметить, ни объяснить.
 */
const ItemTotal: FC<{
  total: TakeoffItemQuantityRead | null;
  measurements: number;
  unit: string;
}> = ({ total, measurements, unit }) => {
  if (measurements === 0) return <span className="tabular text-micro text-muted">—</span>;
  if (!total) return <span className="tabular text-micro text-muted">…</span>;

  const value = Number(total.value).toLocaleString('ru-RU', { maximumFractionDigits: 2 });

  return (
    <span className="tabular text-micro text-muted" title={`Измерений: ${measurements}`}>
      {total.measurement_count === 0 ? '—' : `${value} ${unit}`}
      {total.unavailable_count > 0 && (
        <span className="text-danger"> +{total.unavailable_count} без масштаба</span>
      )}
    </span>
  );
};

interface ITakeoffPanelProps {
  readonly items: readonly TakeoffItemRead[];
  readonly activeItemId: string | null;
  readonly counts: Readonly<Record<string, number>>;
  /** Итоги по строкам на открытом листе. Считает сервер. */
  readonly totals: Readonly<Record<string, TakeoffItemQuantityRead>>;
  readonly canEdit: boolean;
  readonly pending: boolean;
  readonly onSelect: (itemId: string) => void;
  readonly onCreate: (name: string, geometryType: TakeoffGeometry) => void;
  /**
   * Переименование строки. Нужно потому, что строку заводит и инструмент на чертеже:
   * «Линия 1» — это метка «переименуйте меня», и она уходит в выгрузку как есть.
   */
  readonly onRename: (itemId: string, name: string) => void;
  readonly onArchive: (itemId: string) => void;
  /**
   * Ссылка на выгрузку открытого листа. `null`, когда выгружать нечего.
   *
   * Обычная ссылка, а не запрос из кода: файл отдаёт сервер вместе с заголовком вложения,
   * и посредник в браузере тут ничего не добавляет, кроме places, где можно ошибиться.
   */
  readonly exportHref: string | null;
}

/**
 * Список строк обмера.
 *
 * Строки заводит пользователь и называет их сам: строительные категории портал не
 * придумывает. «Двери», «Перегородка ПГ-1», «Пол в осях 1–5» — это его язык, а не наш
 * классификатор (ADR-0019).
 */
export const TakeoffPanel: FC<ITakeoffPanelProps> = ({
  items,
  activeItemId,
  counts,
  totals,
  canEdit,
  pending,
  onSelect,
  onCreate,
  onRename,
  onArchive,
  exportHref,
}) => {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [geometry, setGeometry] = useState<TakeoffGeometry>('count');
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState('');

  // Сторож поверх состояния: Enter и потеря фокуса приходят парой. Без него одно
  // переименование ушло бы на сервер дважды, а Esc превратился бы в сохранение —
  // состояние React к этому моменту ещё прежнее.
  const openRename = useRef<string | null>(null);

  const startRename = (item: TakeoffItemRead) => {
    if (!canEdit) return;
    openRename.current = item.id;
    setRenamingId(item.id);
    setRenameDraft(item.name);
  };

  const closeRename = () => {
    openRename.current = null;
    setRenamingId(null);
  };

  const commitRename = (item: TakeoffItemRead) => {
    if (openRename.current !== item.id) return;
    closeRename();

    const cleaned = renameDraft.trim();
    if (!cleaned || cleaned === item.name) return;
    onRename(item.id, cleaned);
  };

  const submit = () => {
    const cleaned = name.trim();
    if (!cleaned || pending) return;
    onCreate(cleaned, geometry);
    setName('');
    setCreating(false);
  };

  return (
    <div className="flex h-full flex-col">
      <div className="scroll-area flex-1">
        {items.length === 0 && !creating ? (
          <EmptyState
            title="Строк обмера нет"
            description={
              canEdit
                ? 'Выберите инструмент на панели сверху — строка заведётся сама. Или заведите её здесь и назовите сразу.'
                : 'По этому проекту обмер ещё не вели.'
            }
          />
        ) : (
          <ul className="flex flex-col">
            {items.map((item) => {
              const active = item.id === activeItemId;

              // Поле ввода не может жить внутри кнопки, поэтому переименование заменяет
              // строку целиком, а не вставляется в неё.
              if (item.id === renamingId) {
                return (
                  <li key={item.id}>
                    <div
                      className={cx(
                        'flex h-[var(--h-row-tree)] w-full items-center gap-[var(--s-3)]',
                        'bg-accent-soft px-[var(--s-4)]',
                      )}
                    >
                      <span
                        aria-hidden
                        className="size-[10px] shrink-0 rounded-[2px] bg-accent"
                        data-color-key={item.color_key}
                      />
                      <input
                        autoFocus
                        value={renameDraft}
                        onChange={(event) => setRenameDraft(event.target.value)}
                        onBlur={() => commitRename(item)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter') commitRename(item);
                          if (event.key === 'Escape') closeRename();
                        }}
                        aria-label={`Название строки «${item.name}»`}
                        className="h-[var(--h-ctl-ws)] min-w-0 flex-1 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-2)] text-xs text-text"
                      />
                    </div>
                  </li>
                );
              }

              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(item.id)}
                    onDoubleClick={() => startRename(item)}
                    aria-pressed={active}
                    className={cx(
                      'flex h-[var(--h-row-tree)] w-full items-center gap-[var(--s-3)]',
                      'px-[var(--s-4)] text-left text-xs',
                      active ? 'bg-accent-soft text-accent' : 'hover:bg-surface-muted',
                    )}
                  >
                    <span
                      aria-hidden
                      className="size-[10px] shrink-0 rounded-[2px] bg-accent"
                      data-color-key={item.color_key}
                    />
                    <span
                      className="min-w-0 flex-1 truncate"
                      title={canEdit ? 'Двойной щелчок — переименовать' : undefined}
                    >
                      {item.name}
                    </span>
                    <ItemTotal
                      total={totals[item.id] ?? null}
                      measurements={counts[item.id] ?? 0}
                      unit={UNIT_LABELS[item.display_unit] ?? ''}
                    />
                    {canEdit && (
                      <span
                        role="button"
                        tabIndex={0}
                        aria-label={`Архивировать «${item.name}»`}
                        onClick={(event) => {
                          event.stopPropagation();
                          onArchive(item.id);
                        }}
                        onKeyDown={(event) => {
                          if (event.key !== 'Enter' && event.key !== ' ') return;
                          event.stopPropagation();
                          onArchive(item.id);
                        }}
                        className="text-micro text-muted hover:text-danger"
                      >
                        в архив
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {exportHref && (
        <div className="border-t border-border px-[var(--s-4)] py-[var(--s-3)]">
          <a
            href={exportHref}
            className="text-micro text-muted underline-offset-2 hover:text-text hover:underline"
          >
            Выгрузить CSV по листу
          </a>
        </div>
      )}

      {canEdit && (
        <div className="border-t border-border p-[var(--s-4)]">
          {creating ? (
            <div className="flex flex-col gap-[var(--s-3)]">
              <input
                autoFocus
                value={name}
                onChange={(event) => setName(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') submit();
                  if (event.key === 'Escape') setCreating(false);
                }}
                aria-label="Название строки"
                placeholder="Например, Двери"
                // `canvas` здесь был бы цветом бумаги чертежа — светлым и в тёмной теме.
                className="h-[var(--h-ctl)] rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-3)] text-sm text-text placeholder:text-muted"
              />
              <SegmentedControl
                label="Что считает строка"
                layout="grid"
                compact
                value={geometry}
                onChange={setGeometry}
                options={GEOMETRY_CHOICES.map((choice) => ({
                  value: choice.value,
                  label: (
                    <>
                      {choice.label}
                      {/* Единица не выбирается: она следует из типа (ADR-0019). */}
                      <span className="ml-[var(--s-2)] text-muted">{choice.unit}</span>
                    </>
                  ),
                }))}
              />
              <div className="flex justify-end gap-[var(--s-2)]">
                <Button variant="ghost" compact onClick={() => setCreating(false)}>
                  Отмена
                </Button>
                <Button variant="primary" compact onClick={submit} disabled={!name.trim()}>
                  Создать
                </Button>
              </div>
            </div>
          ) : (
            <Button compact onClick={() => setCreating(true)}>
              Новая строка
            </Button>
          )}
        </div>
      )}
    </div>
  );
};
