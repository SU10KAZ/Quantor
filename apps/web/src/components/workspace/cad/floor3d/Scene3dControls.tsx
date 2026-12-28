'use client';

import { useEffect, useId, useRef, type FC, type ReactNode } from 'react';

import { buttonClassName } from '@/components/ui';

import { ESC_OWNERS } from '../ConstructionCard';

/** Корень 3D-вида на узком экране: от его высоты считается высота раскрытой панели. */
export const SCENE_3D_ROOT = '[container-type:size]';

interface IScene3dControlsProps {
  /** Узкий экран: одна строка с кнопкой «Вид 3D», остальное - в панели под ней. */
  readonly compact: boolean;
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  /** Сколько предупреждений спрятано в панели. */
  readonly attention?: number;
  /** Строка управления широкого экрана: на узком не действует. */
  readonly wideClassName: string;
  /** Видно всегда: название вида, на узком - ещё ход измерения. */
  readonly lead: ReactNode;
  readonly children: ReactNode;
}

/**
 * Управление над 3D. На широком экране - обычная строка. На узком она одна, 53 px, а управление
 * раскрывается поверх сцены не выше её половины: холст размера не меняет. Дерево в обоих случаях
 * одно, закрытая панель остаётся смонтированной: правка высот и ход выгрузки не теряются.
 */
export const Scene3dControls: FC<IScene3dControlsProps> = ({
  compact,
  open,
  onOpenChange,
  attention = 0,
  wideClassName,
  lead,
  children,
}) => {
  const row = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const shown = compact && open;

  const change = useRef(onOpenChange);
  useEffect(() => {
    change.current = onOpenChange;
  });
  useEffect(() => {
    if (!shown) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      const target = event.target instanceof Element ? event.target : null;
      // Esc в чужом поле или окне относится к ним, а не к панели.
      if (target?.closest(ESC_OWNERS) && !row.current?.contains(target)) return;
      // Нажатие истрачено на панель: выбор и черновики под ней остаются.
      event.preventDefault();
      event.stopPropagation();
      if (target && row.current?.contains(target)) button.current?.focus();
      change.current(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [shown]);

  return (
    <div
      ref={row}
      data-testid="scene3d-controls"
      className={
        compact
          ? 'touch-scope relative z-30 flex flex-none items-center gap-[var(--s-3)] border-b border-border bg-surface px-[var(--s-4)] py-[4px]'
          : wideClassName
      }
    >
      {lead}
      {compact && (
        <button
          ref={button}
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => onOpenChange(!open)}
          className={buttonClassName({ className: 'ml-auto h-[44px] flex-none' })}
        >
          Вид 3D
          {attention > 0 && (
            <>
              <span className="sr-only">, предупреждений: {attention}</span>
              <span
                aria-hidden="true"
                className="tabular rounded-full bg-warning-soft px-[var(--s-3)] text-xs text-warning"
              >
                {attention}
              </span>
            </>
          )}
          <span aria-hidden="true">{open ? '▴' : '▾'}</span>
        </button>
      )}
      <div
        id={panelId}
        data-testid="scene3d-panel"
        hidden={compact && !open}
        className={
          compact
            ? 'scroll-area absolute inset-x-0 top-full flex max-h-[calc((100cqh-53px)/2)] flex-col gap-[var(--s-4)] overflow-auto overscroll-contain border-b border-border-strong bg-surface px-[var(--s-4)] py-[var(--s-3)] text-xs shadow-[var(--shadow-2)]'
            : 'contents'
        }
      >
        {children}
      </div>
    </div>
  );
};
