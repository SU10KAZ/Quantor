'use client';

import { useEffect, useRef, type ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconChevronLeft, IconChevronRight } from '@/components/ui/icons';
import { Splitter } from '@/components/workspace/Splitter';
import { useCompact } from '@/lib/use-compact';
import { PANE_LIMITS, useWorkspaceStore } from '@/store/workspace';

/**
 * Каркас рабочей области: три ряда хрома и три колонки под ними.
 *
 * ```text
 * ┌──────────────────────────────────────────────┐ вкладки листов и путь
 * ├──────────────────────────────────────────────┤ инструменты
 * │ панель │ чертёж              │ инспектор     │
 * ├──────────────────────────────────────────────┤ статусная строка
 * ```
 *
 * На телефоне и планшете (`useCompact`) сверху шапка, снизу кнопки, между ними чертёж. Список листов
 * открывается поверх чертежа, свойства - рядом с ним: на телефоне под чертежом, шире - справа. Дерево
 * компонентов то же, поэтому поворот экрана не сбрасывает ни вид, ни черновики.
 *
 * Центр принимает содержимое слотом: просмотрщик встанет сюда в промте 07, не трогая
 * раскладку. Ширины панелей во время перетаскивания идут в CSS-переменные контейнера
 * мимо состояния React — иначе каждое движение мыши перерисовывает обе панели.
 */

interface IWorkspaceShellProps {
  tabs: ReactNode;
  toolbar: ReactNode;
  /** Подпись над левой панелью — обычно название открытого документа. */
  leftTitle: ReactNode;
  left: ReactNode;
  /**
   * Ширина левой панели от содержимого, пока пользователь не тянул разделитель: `narrow` и
   * `wide` задают колонку на планшете и десктопе, на телефоне раскладка прежняя.
   */
  leftSize?: 'narrow' | 'wide' | null;
  center: ReactNode;
  rightTitle: ReactNode;
  right: ReactNode;
  status: ReactNode;
}

/** Ширина левой панели по содержимому (CSS-переменные контейнера, только от md). */
const LEFT_SIZE_CLASS = {
  narrow: 'md:[--w-pane-left:13.25rem]',
  wide: 'md:[--w-pane-left:19.5rem]',
} as const;
const LEFT_SIZE_PX = { narrow: 212, wide: 312 } as const;

/** Ширина свёрнутой панели: остаётся полоса с кнопкой разворачивания. */
const COLLAPSED_WIDTH = 30;

export const WorkspaceShell = ({
  tabs,
  toolbar,
  leftTitle,
  left,
  leftSize = null,
  center,
  rightTitle,
  right,
  status,
}: IWorkspaceShellProps) => {
  const container = useRef<HTMLDivElement>(null);

  const leftWidth = useWorkspaceStore((state) => state.leftWidth);
  const rightWidth = useWorkspaceStore((state) => state.rightWidth);
  const leftCollapsed = useWorkspaceStore((state) => state.leftCollapsed);
  const rightCollapsed = useWorkspaceStore((state) => state.rightCollapsed);
  const setLeftWidth = useWorkspaceStore((state) => state.setLeftWidth);
  const setRightWidth = useWorkspaceStore((state) => state.setRightWidth);
  const toggleLeft = useWorkspaceStore((state) => state.toggleLeft);
  const toggleRight = useWorkspaceStore((state) => state.toggleRight);
  const compact = useCompact();
  const compactPane = useWorkspaceStore((state) => state.compactPane);
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);
  // Панель закрыли - фокус возвращается кнопке, которая её открыла.
  const closePane = () => {
    container.current?.querySelector<HTMLElement>(`[data-pane="${compactPane}"]`)?.focus();
    setCompactPane(null);
  };

  const style: Record<string, string> = {};
  if (leftWidth !== null) style['--pane-left'] = `${leftWidth}px`;
  if (rightWidth !== null) style['--pane-right'] = `${rightWidth}px`;

  // Инструментов больше, чем помещается на узком ноутбуке: ряд прокручивается по горизонтали, а сами
  // кнопки сохраняют размер.
  const toolbarRow = (
    <div
      className={cx(
        'flex min-w-0 items-center bg-surface',
        compact
          ? 'safe-bottom border-t border-border-strong'
          : 'scroll-area gap-[var(--s-2)] overflow-y-hidden border-b border-border-strong px-[var(--s-4)]',
      )}
    >
      {toolbar}
    </div>
  );

  return (
    <div
      ref={container}
      className={cx(
        'grid min-h-0 flex-1 bg-surface-sunken text-text',
        compact
          ? 'touch-scope safe-top grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto] pr-[var(--safe-r)] max-md:pl-[var(--safe-l)]'
          : 'grid-rows-[var(--h-ws-tabs)_var(--h-ws-toolbar)_1fr_var(--h-ws-status)]',
        leftSize && LEFT_SIZE_CLASS[leftSize],
      )}
      style={style}
    >
      <div className="flex min-w-0 items-stretch border-b border-border-strong bg-surface">
        {tabs}
      </div>

      {/* Порядок в разметке - как на экране: на узком строка кнопок идёт после чертежа. */}
      {!compact && toolbarRow}

      <div className={cx('flex min-h-0 min-w-0', compact && 'relative max-sm:flex-col')}>
        <Pane
          side="left"
          collapsed={leftCollapsed}
          onToggle={compact ? closePane : toggleLeft}
          compact={compact ? (compactPane === 'left' ? 'open' : 'closed') : null}
          label="Панель документов и распознавания"
          title={leftTitle}
          width={leftWidth ?? undefined}
          variable="--pane-left"
          fallback="var(--w-pane-left)"
        >
          {left}
        </Pane>

        {!compact && !leftCollapsed && (
          <Splitter
            side="left"
            label="Ширина левой панели"
            width={leftWidth ?? (leftSize ? LEFT_SIZE_PX[leftSize] : PANE_LIMITS.MIN_LEFT + 64)}
            min={PANE_LIMITS.MIN_LEFT}
            max={PANE_LIMITS.MAX_LEFT}
            previewTarget={container}
            previewVariable="--pane-left"
            onResize={setLeftWidth}
          />
        )}

        <main className="relative min-h-0 min-w-0 flex-1 bg-canvas-well">{center}</main>

        {!compact && !rightCollapsed && (
          <Splitter
            side="right"
            label="Ширина панели свойств"
            width={rightWidth ?? PANE_LIMITS.MIN_RIGHT + 60}
            min={PANE_LIMITS.MIN_RIGHT}
            max={PANE_LIMITS.MAX_RIGHT}
            previewTarget={container}
            previewVariable="--pane-right"
            onResize={setRightWidth}
          />
        )}

        <Pane
          side="right"
          collapsed={rightCollapsed}
          onToggle={compact ? closePane : toggleRight}
          compact={compact ? (compactPane === 'right' ? 'open' : 'closed') : null}
          label="Панель свойств"
          title={rightTitle}
          width={rightWidth ?? undefined}
          variable="--pane-right"
          fallback="var(--w-pane-right)"
        >
          {right}
        </Pane>
      </div>

      {compact ? (
        toolbarRow
      ) : (
        <div className="flex items-center gap-[var(--s-6)] border-t border-border-strong bg-surface px-[var(--s-5)] text-micro text-muted">
          {status}
        </div>
      )}
    </div>
  );
};

interface IPaneProps {
  side: 'left' | 'right';
  collapsed: boolean;
  onToggle: () => void;
  /** Узкий экран: панель открыта или закрыта кнопкой снизу; `null` - десктоп. */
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
  const Chevron = side === 'left' ? IconChevronLeft : IconChevronRight;
  const pane = useRef<HTMLElement>(null);
  // Список листов закрывает чертёж: фокус переходит в него, Esc закрывает.
  const overlay = side === 'left' && compact === 'open';
  useEffect(() => {
    if (overlay) pane.current?.focus();
  }, [overlay]);

  if (collapsed && compact === null) {
    return (
      <aside
        aria-label={`${label} (свёрнута)`}
        className={cx(
          'flex flex-none flex-col items-center bg-surface py-[var(--s-4)]',
          side === 'left' ? 'border-r border-border-strong' : 'border-l border-border-strong',
        )}
        style={{ width: COLLAPSED_WIDTH }}
      >
        <button
          type="button"
          onClick={onToggle}
          aria-expanded="false"
          title={`Развернуть: ${label}`}
          className="grid h-[22px] w-[22px] place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text"
        >
          <Chevron
            width={14}
            height={14}
            className={side === 'left' ? 'rotate-180' : '-rotate-180'}
          />
        </button>
      </aside>
    );
  }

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
        // Закрытая панель остаётся в дереве: черновик замечания в ней не теряется.
        compact === 'closed' ? 'hidden' : 'flex',
        // До гидрации размер экрана неизвестен: на телефоне десктопные панели не мелькают.
        compact === null && 'max-[1024px]:hidden',
        side === 'left'
          ? 'border-r'
          : compact === null
            ? 'border-l'
            : 'max-sm:border-t sm:border-l',
        compact !== null &&
          (side === 'left'
            ? 'absolute inset-y-0 left-0 z-20 w-full sm:w-[360px]'
            : 'max-sm:h-1/2 sm:w-[320px]'),
      )}
      style={
        compact === null
          ? { width: width !== undefined ? `var(${variable}, ${fallback})` : fallback }
          : undefined
      }
    >
      <div className="flex flex-none items-center gap-[var(--s-3)] border-b border-border px-[var(--s-4)] py-[var(--s-3)]">
        <span className="min-w-0 flex-1 truncate text-xs text-muted">{title}</span>
        <button
          type="button"
          onClick={onToggle}
          aria-expanded="true"
          aria-label={compact === null ? undefined : `Закрыть: ${label}`}
          title={`Свернуть: ${label}`}
          className="grid h-[20px] w-[20px] flex-none place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text max-lg:size-11"
        >
          {compact === null ? (
            <Chevron width={14} height={14} />
          ) : (
            <span aria-hidden="true" className="text-lg leading-none">
              ×
            </span>
          )}
        </button>
      </div>
      {children}
    </aside>
  );
};
