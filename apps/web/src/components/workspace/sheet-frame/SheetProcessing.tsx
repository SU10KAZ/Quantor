'use client';

import { useEffect, useId, useLayoutEffect, useRef, type FC } from 'react';
import { createPortal } from 'react-dom';

import type { IWorkspaceCadConvert } from '@/components/workspace/cad/types';
import type { IWorkspaceCadPipeline } from '@/components/workspace/cad/useWorkspaceCadPipeline';
import { WorkspaceCadPipeline } from '@/components/workspace/cad/WorkspaceCadPipeline';
import { VOLUME_ONLY_HINT } from '@/lib/cad/sheet-state';
import { useWorkspaceStore } from '@/store/workspace';

/** Зазор между кнопкой и окном, px. */
const GAP_PX = 8;
/** Меньше этого места под кнопкой - окно встаёт над ней, px. */
const MIN_HEIGHT_PX = 240;

/** Есть ли открытое окно, кроме самого всплывающего (подтверждение «Преобразовать заново»). */
const otherDialogOpen = (own: HTMLElement | null): boolean =>
  Array.from(document.querySelectorAll('[role="dialog"]')).some((node) => node !== own);

export interface ISheetProcessingProps {
  readonly pipeline: IWorkspaceCadPipeline;
  readonly convert: IWorkspaceCadConvert | null;
  readonly openablePanels: readonly string[];
  /** Кнопка, у которой стоит окно: на неё же возвращается фокус. */
  readonly anchor: HTMLElement;
  /** Что идёт, что упало или что нужно от человека; `null` - добавить к состоянию нечего. */
  readonly detail: string | null;
  /** Лист строит задание тома КР: вместо шагов - где его запускают. */
  readonly volumeOnly: boolean;
  readonly onClose: () => void;
  readonly onOpenPanel: (id: string) => void;
  readonly canEdit: boolean;
}

/**
 * Окно «Обработка листа»: шаги расчёта, причина отказа и действия. Открывается из меню листа и по
 * «Что случилось». Выведено порталом в `body` и поставлено `fixed`: строка листа его не обрежет.
 * Положение - по кнопке, ставится прямо на узел. Ниже `md` окно растянуто с полями 16px по бокам.
 */
export const SheetProcessing: FC<ISheetProcessingProps> = ({
  pipeline,
  convert,
  openablePanels,
  anchor,
  detail,
  volumeOnly,
  onClose,
  onOpenPanel,
  canEdit,
}) => {
  const scaleTool = useWorkspaceStore((state) => state.tool === 'scale');
  const wasScale = useRef(scaleTool);
  const titleId = useId();
  const element = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const node = element.current;
    if (!node) return undefined;
    const apply = () => {
      const box = anchor.getBoundingClientRect();
      const below = box.bottom + GAP_PX;
      // На телефоне главная кнопка стоит внизу: окно открывается над ней.
      const above = window.innerHeight - below < MIN_HEIGHT_PX;
      node.style.setProperty('--pop-top', above ? 'auto' : `${below}px`);
      node.style.setProperty(
        '--pop-bottom',
        above ? `${window.innerHeight - box.top + GAP_PX}px` : 'auto',
      );
      node.style.setProperty('--pop-right', `${Math.max(16, window.innerWidth - box.right)}px`);
    };
    apply();
    window.addEventListener('resize', apply);
    return () => window.removeEventListener('resize', apply);
  }, [anchor]);

  // Фокус - в окно при открытии.
  useEffect(() => {
    element.current?.focus();
  }, []);

  // «Откалибровать» включает инструмент «Масштаб»: окно закрывается, чтобы щёлкать по чертежу.
  useEffect(() => {
    if (scaleTool && !wasScale.current) onClose();
    wasScale.current = scaleTool;
  }, [scaleTool, onClose]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      // Esc внутри подтверждения закрывает только его: окно обработки остаётся.
      if (event.key !== 'Escape' || otherDialogOpen(element.current)) return;
      onClose();
      anchor.focus();
    };
    const onPointerDown = (event: PointerEvent) => {
      if (otherDialogOpen(element.current)) return;
      const target = event.target;
      if (!(target instanceof Node)) return;
      // Кнопка переключает окно сама: иначе нажатие закрыло бы его, а щелчок открыл заново.
      if (element.current?.contains(target) || anchor.contains(target)) return;
      onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('pointerdown', onPointerDown, true);
    };
  }, [onClose, anchor]);

  // Окно монтируется только по нажатию, то есть в браузере: document есть.
  return createPortal(
    <div
      ref={element}
      role="dialog"
      aria-labelledby={titleId}
      tabIndex={-1}
      data-testid="pipeline-popover"
      className="scroll-area animate-rise fixed top-[var(--pop-top)] bottom-[var(--pop-bottom)] right-[max(16px,var(--safe-r))] left-[max(16px,var(--safe-l))] z-50 flex max-h-[70dvh] flex-col gap-[var(--s-4)] overflow-y-auto overscroll-contain rounded-[var(--radius-md)] border border-border-strong bg-surface-raised p-[var(--s-5)] shadow-[var(--shadow-2)] outline-none md:right-[var(--pop-right)] md:left-auto md:w-[min(360px,calc(100vw-32px))]"
    >
      <header className="flex min-w-0 items-center justify-between gap-[var(--s-3)]">
        <h3 id={titleId} className="m-0 text-sm font-medium">
          Обработка листа
        </h3>
        <button
          type="button"
          aria-label="Закрыть"
          onClick={() => {
            onClose();
            anchor.focus();
          }}
          className="press grid h-[44px] w-[44px] shrink-0 touch-manipulation place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text md:h-8 md:w-8"
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            className="h-[14px] w-[14px]"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>
      {detail && (
        <p data-testid="pipeline-detail" className="m-0 text-sm [overflow-wrap:anywhere]">
          {detail}
        </p>
      )}
      {volumeOnly ? (
        <p className="m-0 text-sm text-muted">{VOLUME_ONLY_HINT}</p>
      ) : (
        <WorkspaceCadPipeline
          pipeline={pipeline}
          convert={convert}
          openablePanels={openablePanels}
          onOpenPanel={onOpenPanel}
          canEdit={canEdit}
        />
      )}
    </div>,
    document.body,
  );
};
