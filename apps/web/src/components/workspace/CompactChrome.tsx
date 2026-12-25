'use client';

import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconChevronLeft, IconChevronRight } from '@/components/ui/icons';
import type { CompactPane } from '@/store/workspace';

/**
 * Шапка и нижняя строка рабочей области на телефоне и планшете. Обмера и правки здесь нет: на узком
 * экране лист смотрят, проверяют и оставляют замечания.
 */

interface ICompactHeaderProps {
  readonly projectId: string;
  /** Лист: этаж плана, а без него - номер листа. */
  readonly title: string;
  /** Документ, которому принадлежит лист. */
  readonly documentTitle: string;
  /** Переключатель режима и обработка листа. */
  readonly children: ReactNode;
}

export const CompactHeader: FC<ICompactHeaderProps> = ({
  projectId,
  title,
  documentTitle,
  children,
}) => (
  <div className="flex min-w-0 flex-1 items-center gap-[var(--s-3)] pr-[var(--s-4)]">
    <Link
      href={`/projects/${projectId}`}
      aria-label="К проекту"
      className="press grid size-11 flex-none touch-manipulation place-items-center text-muted"
    >
      <IconChevronLeft width={20} height={20} />
    </Link>
    <div className="min-w-0 flex-1">
      <h1 className="truncate text-sm font-medium">{title}</h1>
      <p className="truncate text-micro text-muted">{documentTitle}</p>
    </div>
    <div className="flex flex-none items-center gap-[var(--s-3)]">{children}</div>
  </div>
);

interface IBarButtonProps {
  readonly label: string;
  readonly disabled?: boolean;
  /** Кнопка панели: нажата, пока панель открыта. */
  readonly pressed?: boolean;
  readonly pane?: CompactPane;
  readonly onClick: () => void;
  readonly children: ReactNode;
}

const BarButton: FC<IBarButtonProps> = ({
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
      'press flex min-h-12 min-w-11 touch-manipulation items-center justify-center px-[var(--s-2)] text-xs whitespace-nowrap sm:px-[var(--s-4)]',
      pressed ? 'text-accent shadow-[inset_0_2px_0_var(--accent)]' : 'text-text',
      disabled && 'opacity-45',
    )}
  >
    {children}
  </button>
);

interface ICompactBarProps {
  /** Номер листа с 1; `null` - листов нет. */
  readonly position: number | null;
  readonly total: number;
  readonly pane: CompactPane | null;
  readonly onPane: (pane: CompactPane | null) => void;
  /** Название правой панели: в CAD это проверка листа, в «Листах» - свойства. */
  readonly rightLabel: string;
  readonly onPrevious: () => void;
  readonly onNext: () => void;
  readonly onFit: () => void;
  /** Открыть 3D листа КР из режима «Листы»; `null` - у листа его нет. */
  readonly onOpen3d: (() => void) | null;
}

export const CompactBar: FC<ICompactBarProps> = ({
  position,
  total,
  pane,
  onPane,
  rightLabel,
  onPrevious,
  onNext,
  onFit,
  onOpen3d,
}) => {
  const toggle = (target: CompactPane) => onPane(pane === target ? null : target);
  return (
    <div className="flex min-w-0 flex-1 items-center justify-between px-[var(--s-3)]">
      <BarButton label="Листы" pane="left" pressed={pane === 'left'} onClick={() => toggle('left')}>
        Листы
      </BarButton>
      <div className="flex items-center">
        <BarButton
          label="Предыдущий лист"
          disabled={position === null || position <= 1}
          onClick={onPrevious}
        >
          <IconChevronLeft width={20} height={20} />
        </BarButton>
        <span className="tabular text-xs whitespace-nowrap text-muted">
          {position ?? '—'} / {total || '—'}
        </span>
        <BarButton
          label="Следующий лист"
          disabled={position === null || position >= total}
          onClick={onNext}
        >
          <IconChevronRight width={20} height={20} />
        </BarButton>
      </div>
      {onOpen3d && (
        <BarButton label="3D листа" onClick={onOpen3d}>
          3D
        </BarButton>
      )}
      <BarButton label="Целиком" onClick={onFit}>
        Целиком
      </BarButton>
      <BarButton
        label={rightLabel}
        pane="right"
        pressed={pane === 'right'}
        onClick={() => toggle('right')}
      >
        {rightLabel}
      </BarButton>
    </div>
  );
};

interface ICaptureHintProps {
  readonly onCancel: () => void;
}

/** Идёт отметка участка: панель с кнопками закрыта, поэтому подсказка и отмена - на плане. */
export const CaptureHint: FC<ICaptureHintProps> = ({ onCancel }) => (
  <div className="absolute inset-x-[var(--s-3)] top-[var(--s-3)] z-20 flex items-center gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border bg-surface pl-[var(--s-4)] shadow">
    <p role="status" className="min-w-0 flex-1 text-xs">
      Обведите участок пальцем
    </p>
    <button
      type="button"
      onClick={onCancel}
      className="press min-h-11 flex-none touch-manipulation px-[var(--s-4)] text-xs text-accent"
    >
      Отмена
    </button>
  </div>
);
