'use client';

import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconHand } from '@/components/ui/icons';
import {
  EditModeToggle,
  type IEditModeToggleProps,
} from '@/components/workspace/cad/EditModeToggle';

import { IconFit, IconMinus, IconPlus, IconRuler } from './icons';

export interface ISheetScale {
  /** «1:100»; масштаб не задан - `null`. */
  readonly text: string | null;
  /** Откуда масштаб: «указан вручную», «по размерам». */
  readonly source: string | null;
}

export interface ISheetMeasuring {
  readonly on: boolean;
  /** Почему обмер закрыт; `null` - открыт. */
  readonly blocked: string | null;
  /** «Измерить» у того, кто измеряет, «Обмеры» у того, кто их только смотрит. */
  readonly label: string;
  readonly onStart: () => void;
  readonly onDone: () => void;
  /** Инструменты: выбор, счёт, линия, ломаная, площадь. */
  readonly tools: ReactNode;
}

export interface ISheetCalibrating {
  readonly on: boolean;
  /** Почему откалибровать нельзя; `null` - можно. */
  readonly blocked: string | null;
  readonly onToggle: () => void;
}

interface ISheetStripProps {
  /** Телефон: остаётся одна кнопка «Весь лист», остальное - жестами и в меню. */
  readonly phone?: boolean;
  readonly zoomPercent: number;
  readonly onZoomOut: () => void;
  readonly onZoomIn: () => void;
  readonly onFit: () => void;
  /** Включена «рука»; `null` - выключена. */
  readonly onPanEnd: (() => void) | null;
  /** План закрыт 3D: масштаб вида и обмер к нему не относятся. */
  readonly planHidden: boolean;
  /** `null` - обмер на этом экране недоступен. */
  readonly measuring: ISheetMeasuring | null;
  /** «Исправить» / «Готово»; `null` - править нечего или нельзя. */
  readonly edit: IEditModeToggleProps | null;
  /** Идёт правка, а панель закрыта; `null` - панель на месте. */
  readonly onShowPanel: (() => void) | null;
  readonly scale: ISheetScale;
  /** Калибровка масштаба; `null` - нет права или узкий экран. */
  readonly calibrating: ISheetCalibrating | null;
}

const ITEM =
  'press inline-flex h-9 flex-none touch-manipulation items-center gap-[var(--s-3)] rounded-[var(--radius-sm)] px-[var(--s-4)] text-sm whitespace-nowrap hover:bg-surface-muted focus-visible:-outline-offset-2 disabled:cursor-not-allowed disabled:opacity-45 max-lg:h-11 max-lg:min-w-11 max-lg:justify-center';
const ICON_ITEM = cx(ITEM, 'w-9 justify-center px-0 max-lg:w-11');

const Divider = () => (
  <span aria-hidden="true" className="mx-[var(--s-2)] h-5 w-px flex-none bg-border" />
);

const scaleLabel = ({ text, source }: ISheetScale): string =>
  text === null
    ? 'Масштаб чертежа не задан'
    : `Масштаб чертежа ${text}${source ? `, ${source}` : ''}`;

/** Плавающая полоса под чертежом: вид, обмер и правка; рядом мелко масштаб чертежа. */
export const SheetStrip: FC<ISheetStripProps> = ({
  phone = false,
  zoomPercent,
  onZoomOut,
  onZoomIn,
  onFit,
  onPanEnd,
  planHidden,
  measuring,
  edit,
  onShowPanel,
  scale,
  calibrating,
}) => {
  const editing = edit?.editing === true;
  const measure = planHidden || editing ? null : measuring;
  if (planHidden && !edit && !onShowPanel) return null;
  if (phone && !edit?.editing) {
    return planHidden ? null : (
      <button
        type="button"
        aria-label="Весь лист"
        onClick={onFit}
        className="press pointer-events-auto grid size-11 touch-manipulation place-items-center rounded-[var(--radius-lg)] border border-border bg-surface-raised shadow-[var(--shadow-1)]"
      >
        <IconFit />
      </button>
    );
  }
  const caption = scale.text ?? 'масштаб не задан';
  const label = scaleLabel(scale);
  return (
    <div className="pointer-events-auto flex max-w-full min-w-0 flex-wrap items-center gap-[var(--s-3)]">
      <div
        role="group"
        aria-label="Вид чертежа"
        className="relative flex max-w-full min-w-0 flex-wrap items-center rounded-[var(--radius-lg)] border border-border bg-surface-raised p-[var(--s-2)] shadow-[var(--shadow-2)] [--h-ctl-ws:36px]"
      >
        {!planHidden && (
          <>
            <button
              type="button"
              aria-label="Уменьшить"
              title="Уменьшить"
              onClick={onZoomOut}
              className={ICON_ITEM}
            >
              <IconMinus />
            </button>
            <span
              aria-label="Масштаб вида"
              className="tabular min-w-[44px] flex-none text-center text-sm"
            >
              {zoomPercent} %
            </span>
            <button
              type="button"
              aria-label="Увеличить"
              title="Увеличить"
              onClick={onZoomIn}
              className={ICON_ITEM}
            >
              <IconPlus />
            </button>
            <button
              type="button"
              title="Вписать весь лист в экран"
              onClick={onFit}
              className={ITEM}
            >
              <IconFit />
              Весь лист
            </button>
            {onPanEnd && (
              <button
                type="button"
                aria-pressed="true"
                aria-label="Панорама"
                title="Панорама включена. Нажмите, чтобы вернуть выбор"
                onClick={onPanEnd}
                className={cx(ICON_ITEM, 'bg-accent-soft text-accent')}
              >
                <IconHand width={16} height={16} />
              </button>
            )}
          </>
        )}
        {measure && (
          <>
            <Divider />
            {measure.on ? (
              <>
                {measure.tools}
                <button
                  type="button"
                  onClick={measure.onDone}
                  className={cx(
                    ITEM,
                    'ml-[var(--s-2)] bg-accent font-medium text-accent-contrast hover:bg-accent-hover',
                  )}
                >
                  Готово
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={measure.blocked !== null}
                title={measure.blocked ?? 'Счёт, длина и площадь по чертежу'}
                onClick={measure.onStart}
                className={ITEM}
              >
                <IconRuler />
                {measure.label}
              </button>
            )}
          </>
        )}
        {edit && !measure?.on && (
          <>
            {!planHidden && !measure && <Divider />}
            <EditModeToggle {...edit} className={cx(ITEM, 'text-text!')} />
          </>
        )}
        {onShowPanel && (
          <button type="button" onClick={onShowPanel} className={ITEM}>
            Показать панель
          </button>
        )}
      </div>
      {!planHidden &&
        (calibrating?.on ? (
          <span
            role="status"
            className="flex items-center gap-[var(--s-3)] rounded-[var(--radius-sm)] bg-surface-raised py-[var(--s-2)] pr-[var(--s-2)] pl-[var(--s-4)] text-xs shadow-[var(--shadow-1)]"
          >
            Щёлкните две точки с известным расстоянием
            <button
              type="button"
              onClick={calibrating.onToggle}
              className={cx(ITEM, 'text-accent')}
            >
              Отмена
            </button>
          </span>
        ) : calibrating ? (
          <button
            type="button"
            data-testid="drawing-scale"
            aria-label={`Масштаб. ${label}`}
            title={
              calibrating.blocked ??
              `${label}. Нажмите, чтобы задать масштаб двумя точками по известному размеру`
            }
            disabled={calibrating.blocked !== null}
            onClick={calibrating.onToggle}
            className="press tabular h-7 flex-none rounded-[var(--radius-sm)] bg-surface-raised px-[var(--s-4)] text-xs text-muted shadow-[var(--shadow-1)] hover:text-text"
          >
            {caption}
          </button>
        ) : (
          <span
            data-testid="drawing-scale"
            title={label}
            className="tabular flex-none rounded-[var(--radius-sm)] bg-surface-raised px-[var(--s-4)] py-[var(--s-2)] text-xs text-muted shadow-[var(--shadow-1)]"
          >
            {caption}
          </span>
        ))}
    </div>
  );
};
