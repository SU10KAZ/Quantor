'use client';

import { useEffect, useRef, type ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconChevronLeft, IconChevronRight } from '@/components/ui/icons';
import { Splitter } from '@/components/workspace/Splitter';
import { useCompact } from '@/lib/use-compact';
import { PANE_LIMITS, useWorkspaceStore } from '@/store/workspace';

/**
 * Каркас рабочей области: шапка, строка листа и чертёж со списком слева.
 *
 * ```text
 * ┌──────────────────────────────────────────────┐ шапка проекта и вкладки листов
 * ├──────────────────────────────────────────────┤ открытый лист: что это, как показать, решение
 * │ список │ чертёж                              │ справа - панель, только когда она нужна
 * └──────────────────────────────────────────────┘
 * ```
 *
 * На телефоне и планшете (`useCompact`) список листов открывается поверх чертежа, панель - рядом с
 * ним: на телефоне под чертежом, шире - справа. Дерево компонентов то же, поэтому поворот экрана не
 * сбрасывает ни вид, ни черновики.
 *
 * Ширины панелей во время перетаскивания идут в CSS-переменные контейнера мимо состояния React -
 * иначе каждое движение мыши перерисовывает обе панели.
 */

interface IWorkspaceShellProps {
  /** Шапка, вкладки листов, строка листа и пояснения к ней. */
  header: ReactNode;
  guided?: boolean;
  guideHeader?: ReactNode;
  /** Подпись над левой панелью: сколько листов или разделы панели. */
  leftTitle: ReactNode;
  left: ReactNode;
  center: ReactNode;
  rightTitle: ReactNode;
  right: ReactNode;
  /** Закрыть правую панель: страница сначала спрашивает о несохранённом. */
  onCloseRight: () => void;
  /** Низ телефона: карточка листа, главная кнопка и переходы; `null` - ряда нет. */
  footer?: ReactNode;
}

/** Ширина списка по умолчанию; та же, что в `--w-pane-left` контейнера. */
const LEFT_WIDTH = 240;

/** Ширина свёрнутого списка: остаётся полоса с кнопкой разворачивания. */
const COLLAPSED_WIDTH = 30;

export const WorkspaceShell = ({
  header,
  guided,
  guideHeader,
  leftTitle,
  left,
  center,
  rightTitle,
  right,
  onCloseRight,
  footer = null,
}: IWorkspaceShellProps) => {
  const container = useRef<HTMLDivElement>(null);

  const leftWidth = useWorkspaceStore((state) => state.leftWidth);
  const rightWidth = useWorkspaceStore((state) => state.rightWidth);
  const leftCollapsed = useWorkspaceStore((state) => state.leftCollapsed);
  const rightCollapsed = useWorkspaceStore((state) => state.rightCollapsed);
  const setLeftWidth = useWorkspaceStore((state) => state.setLeftWidth);
  const setRightWidth = useWorkspaceStore((state) => state.setRightWidth);
  const toggleLeft = useWorkspaceStore((state) => state.toggleLeft);
  const compact = useCompact();
  const compactPane = useWorkspaceStore((state) => state.compactPane);
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);
  // Список закрыли - фокус возвращается кнопке, которая его открыла.
  const closeList = () => {
    container.current?.querySelector<HTMLElement>('[data-pane="left"]')?.focus();
    setCompactPane(null);
  };

  const style: Record<string, string> = {};
  if (leftWidth !== null) style['--pane-left'] = `${leftWidth}px`;
  if (rightWidth !== null) style['--pane-right'] = `${rightWidth}px`;

  return (
    <div
      ref={container}
      className={cx(
        'flex min-h-0 min-w-0 flex-1 flex-col bg-surface-sunken text-text [--w-pane-left:15rem]',
        compact && 'touch-scope safe-top pr-[var(--safe-r)] pl-[var(--safe-l)]',
      )}
      style={style}
    >
      {guideHeader}
      {!guided && <div className="relative z-30 flex min-w-0 flex-none flex-col">{header}</div>}

      <div className={cx('flex min-h-0 min-w-0 flex-1', compact && 'relative max-md:flex-col')}>
        {!guided && (
          <Pane
            side="left"
            collapsed={leftCollapsed}
            onToggle={compact ? closeList : toggleLeft}
            compact={compact ? (compactPane === 'left' ? 'open' : 'closed') : null}
            label="Список листов"
            title={leftTitle}
            width={leftWidth ?? undefined}
            variable="--pane-left"
            fallback="var(--w-pane-left)"
          >
            {left}
          </Pane>
        )}

        {!guided && !compact && !leftCollapsed && (
          <Splitter
            side="left"
            label="Ширина списка листов"
            width={leftWidth ?? LEFT_WIDTH}
            min={PANE_LIMITS.MIN_LEFT}
            max={PANE_LIMITS.MAX_LEFT}
            previewTarget={container}
            previewVariable="--pane-left"
            onResize={setLeftWidth}
          />
        )}

        <main className="relative min-h-0 min-w-0 flex-1 bg-canvas-well">{center}</main>

        {!guided && !compact && !rightCollapsed && (
          <Splitter
            side="right"
            label="Ширина панели"
            width={rightWidth ?? PANE_LIMITS.MIN_RIGHT + 60}
            min={PANE_LIMITS.MIN_RIGHT}
            max={PANE_LIMITS.MAX_RIGHT}
            previewTarget={container}
            previewVariable="--pane-right"
            onResize={setRightWidth}
          />
        )}

        {!guided && (
          <Pane
            side="right"
            collapsed={rightCollapsed}
            onToggle={onCloseRight}
            compact={compact ? (compactPane === 'right' ? 'open' : 'closed') : null}
            label="Панель листа"
            title={rightTitle}
            width={rightWidth ?? undefined}
            variable="--pane-right"
            fallback="var(--w-pane-right)"
          >
            {right}
          </Pane>
        )}
      </div>

      {footer !== null && (
        <div className="safe-bottom relative z-10 flex min-w-0 flex-none flex-col border-t border-border-strong bg-surface">
          {footer}
        </div>
      )}
    </div>
  );
};

interface IPaneProps {
  side: 'left' | 'right';
  collapsed: boolean;
  onToggle: () => void;
  /** Узкий экран: панель открыта или закрыта; `null` - десктоп. */
  compact: 'open' | 'closed' | null;
  label: string;
  title: ReactNode;
  width: number | undefined;
  variable: string;
  fallback: string;
  children: ReactNode;
}

const Pane = ({
  side,
  collapsed,
  onToggle,
  compact,
  label,
  title,
  width,
  variable,
  fallback,
  children,
}: IPaneProps) => {
  const pane = useRef<HTMLElement>(null);
  // Список листов закрывает чертёж: фокус переходит в него, Esc закрывает.
  const overlay = side === 'left' && compact === 'open';
  useEffect(() => {
    if (overlay) pane.current?.focus();
  }, [overlay]);

  if (side === 'left' && collapsed && compact === null) {
    return (
      <aside
        aria-label={`${label} (свёрнут)`}
        className="flex flex-none flex-col items-center border-r border-border-strong bg-surface py-[var(--s-4)]"
        style={{ width: COLLAPSED_WIDTH }}
      >
        <button
          type="button"
          onClick={onToggle}
          aria-expanded="false"
          aria-label={`Развернуть: ${label}`}
          title={`Развернуть: ${label}`}
          className="press grid size-7 place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text"
        >
          <IconChevronRight width={16} height={16} />
        </button>
      </aside>
    );
  }

  // Закрытая панель остаётся в дереве: черновик замечания и несохранённые параметры не теряются.
  const hidden = compact === null ? side === 'right' && collapsed : compact === 'closed';
  const cross = side === 'right' || compact !== null;
  return (
    <aside
      ref={pane}
      aria-label={label}
      tabIndex={overlay ? -1 : undefined}
      onKeyDown={(event) => {
        if (!overlay || event.key !== 'Escape') return;
        // Нажатие истрачено на список: выбор и черновики под ним остаются.
        event.preventDefault();
        event.stopPropagation();
        onToggle();
      }}
      className={cx(
        'min-h-0 flex-none flex-col border-border-strong bg-surface outline-none',
        hidden ? 'hidden' : 'flex',
        // До гидрации размер экрана неизвестен: на телефоне десктопные панели не мелькают.
        compact === null && 'max-[1024px]:hidden',
        side === 'left'
          ? 'border-r'
          : compact === null
            ? 'border-l'
            : 'max-md:border-t md:border-l',
        compact !== null &&
          (side === 'left'
            ? 'absolute inset-y-0 left-0 z-40 w-full md:w-[320px]'
            : 'max-md:h-1/2 md:w-[320px]'),
      )}
      style={
        compact === null
          ? { width: width !== undefined ? `var(${variable}, ${fallback})` : fallback }
          : undefined
      }
    >
      <div className="flex flex-none items-center gap-[var(--s-3)] border-b border-border py-[var(--s-2)] pr-[var(--s-3)] pl-[calc(var(--s-3)+var(--s-4))]">
        <div className="min-w-0 flex-1 truncate text-sm text-muted">{title}</div>
        <button
          type="button"
          onClick={onToggle}
          aria-expanded="true"
          aria-label={`${cross ? 'Закрыть' : 'Свернуть'}: ${label}`}
          title={cross ? 'Закрыть' : 'Свернуть'}
          className="press grid size-7 flex-none place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text max-lg:size-11"
        >
          {cross ? (
            <span aria-hidden="true" className="text-lg leading-none">
              ×
            </span>
          ) : (
            <IconChevronLeft width={16} height={16} />
          )}
        </button>
      </div>
      {children}
    </aside>
  );
};
