'use client';

import type { FC } from 'react';

import { cx } from '@/components/ui';
import { IconEye, IconEyeOff } from '@/components/ui/icons';
import type { IBriefRow } from '@/lib/cad/sheet-brief';

interface ISheetBriefRowProps {
  readonly row: IBriefRow;
}

const ROW =
  'flex w-full min-w-0 flex-col justify-center rounded-[var(--radius-xs)] px-[var(--s-3)] py-[6px] text-left text-sm';

/** Состояние слоя словами: `aria-pressed` у кнопки-глаза означает «скрыто». */
const PRESSED = { shown: false, hidden: true, mixed: 'mixed' } as const;

/**
 * Строка карточки листа. Вся строка - кнопка: нажатие скрывает слой на плане и в 3D, повтор
 * возвращает. Скрыта часть слоёв - нажатие показывает всё, а «Контуры» скрывают остальное.
 */
export const SheetBriefRow: FC<ISheetBriefRowProps> = ({ row }) => {
  const { color, label, name, value, lines, toggle } = row;
  const off = toggle?.visibility === 'hidden';
  const Eye = off ? IconEyeOff : IconEye;
  const content = (
    <>
      <span className="flex w-full min-w-0 items-center gap-[var(--s-4)]">
        {color !== null && (
          <span
            aria-hidden="true"
            className={cx('h-3 w-3 flex-none rounded-[3px]', off && 'opacity-35')}
            style={{ backgroundColor: color }}
          />
        )}
        <span className={cx('min-w-0 flex-1 [overflow-wrap:anywhere]', off && 'text-muted')}>
          {label}
        </span>
        {value !== null && (
          <span
            className={cx(
              'tabular flex-none whitespace-nowrap',
              // Число - главное в строке; «по КР» и «нет объёма» - пояснение на его месте.
              /^\d/.test(value) && !off ? 'font-semibold' : 'text-muted',
            )}
          >
            {value}
          </span>
        )}
        {toggle === null ? (
          // Место глаза занято и без него: числа остаются в одном столбце.
          <span aria-hidden="true" className="h-4 w-4 flex-none" />
        ) : (
          <Eye
            aria-hidden="true"
            className={cx(
              'h-4 w-4 flex-none text-muted',
              (toggle.visibility === 'mixed' || toggle.disabled) && 'opacity-50',
            )}
          />
        )}
      </span>
      {lines.map((line) => (
        <span
          key={line.key}
          className={cx(
            'flex w-full min-w-0 justify-between gap-[var(--s-4)] pt-[2px] pr-7 text-xs text-muted',
            color !== null && 'pl-6',
          )}
        >
          <span className="min-w-0 [overflow-wrap:anywhere]">{line.label}</span>
          <span className="tabular flex-none whitespace-nowrap">{line.value}</span>
        </span>
      ))}
    </>
  );

  if (toggle === null) return <div className={cx(ROW, 'max-lg:min-h-[44px]')}>{content}</div>;
  const amounts = [value, ...lines.map((line) => `${line.label} ${line.value}`)]
    .filter((part) => part !== null)
    .join(', ');
  return (
    <button
      type="button"
      aria-pressed={PRESSED[toggle.visibility]}
      aria-label={`Скрыть: ${name}${amounts ? `, ${amounts}` : ''}`}
      disabled={toggle.disabled}
      onClick={() => toggle.onChange(toggle.visibility !== 'shown')}
      className={cx(
        ROW,
        'press touch-manipulation hover:bg-surface-muted focus-visible:-outline-offset-2 disabled:cursor-not-allowed disabled:hover:bg-transparent max-lg:min-h-[44px]',
      )}
    >
      {content}
    </button>
  );
};
