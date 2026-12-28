'use client';

import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconChevronLeft, IconChevronRight } from '@/components/ui/icons';
import type { CompactPane } from '@/store/workspace';

import type { ISheetHeading } from './sheet-heading';
import { SheetState, SheetTitle } from './SheetTitle';

interface ISheetPhoneHeaderProps {
  readonly projectId: string;
  readonly heading: ISheetHeading;
  readonly menu: ReactNode;
}

/** Телефон: одна строка вместо шапки портала и строки листа. */
export const SheetPhoneHeader: FC<ISheetPhoneHeaderProps> = ({ projectId, heading, menu }) => (
  <div
    data-testid="sheet-row"
    className="flex min-h-[52px] min-w-0 flex-1 items-center gap-[var(--s-2)] pr-[var(--s-2)]"
  >
    <Link
      href={`/projects/${projectId}`}
      aria-label="К проекту"
      transitionTypes={['nav-back']}
      className="press grid size-11 flex-none touch-manipulation place-items-center text-muted"
    >
      <IconChevronLeft width={20} height={20} />
    </Link>
    <div className="min-w-0 flex-1">
      <SheetTitle heading={heading} />
    </div>
    <SheetState heading={heading} />
    {menu}
  </div>
);

interface IPhoneButtonProps {
  readonly label: string;
  readonly disabled?: boolean;
  /** Кнопка панели или режима: нажата, пока он открыт. */
  readonly pressed?: boolean;
  readonly pane?: CompactPane;
  readonly onClick: () => void;
  readonly children: ReactNode;
}

const PhoneButton: FC<IPhoneButtonProps> = ({
  label,
  disabled = false,
  pressed,
  pane,
  onClick,
  children,
}) => (
  <button
    type="button"
    aria-label={label}
    aria-pressed={pressed}
    data-pane={pane}
    disabled={disabled}
    onClick={onClick}
    className={cx(
      'press flex min-h-11 min-w-11 touch-manipulation items-center justify-center px-[var(--s-4)] text-sm whitespace-nowrap',
      pressed ? 'text-accent' : 'text-text',
      disabled && 'opacity-45',
    )}
  >
    {children}
  </button>
);

interface ISheetPhoneBarProps {
  /** Номер листа с 1; `null` - листов нет. */
  readonly position: number | null;
  readonly total: number;
  readonly listOpen: boolean;
  readonly onList: () => void;
  readonly onPrevious: () => void;
  readonly onNext: () => void;
  /** Плоский чертёж или 3D; `null` - у листа 3D нет. */
  readonly scene: { readonly on: boolean; readonly onToggle: () => void } | null;
  /** Открыта панель или обмер; `null` - закрывать нечего. */
  readonly onDone: { readonly label: string; readonly onClick: () => void } | null;
}

/** Нижний ряд телефона: список, соседние листы и 3D. */
export const SheetPhoneBar: FC<ISheetPhoneBarProps> = ({
  position,
  total,
  listOpen,
  onList,
  onPrevious,
  onNext,
  scene,
  onDone,
}) => (
  <nav
    aria-label="Листы и вид"
    className="flex min-w-0 items-center justify-between px-[var(--s-2)]"
  >
    <PhoneButton label="Листы" pane="left" pressed={listOpen} onClick={onList}>
      Листы
    </PhoneButton>
    <div className="flex items-center">
      <PhoneButton
        label="Лист назад"
        disabled={position === null || position <= 1}
        onClick={onPrevious}
      >
        <IconChevronLeft width={20} height={20} />
      </PhoneButton>
      <span className="tabular text-xs whitespace-nowrap text-muted">
        {position ?? '—'} / {total || '—'}
      </span>
      <PhoneButton
        label="Лист вперёд"
        disabled={position === null || position >= total}
        onClick={onNext}
      >
        <IconChevronRight width={20} height={20} />
      </PhoneButton>
    </div>
    {onDone ? (
      <PhoneButton label={onDone.label} onClick={onDone.onClick}>
        {onDone.label}
      </PhoneButton>
    ) : scene ? (
      <PhoneButton label={scene.on ? 'Показать план' : 'Показать 3D'} onClick={scene.onToggle}>
        {scene.on ? 'План' : '3D'}
      </PhoneButton>
    ) : (
      <span aria-hidden="true" className="min-w-11" />
    )}
  </nav>
);
