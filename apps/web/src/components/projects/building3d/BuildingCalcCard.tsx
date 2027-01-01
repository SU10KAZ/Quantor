'use client';

import { useEffect, useRef, type FC } from 'react';

import { MepInfoBody } from '@/components/workspace/cad/floor3d/MepInfoBody';
import type { IMepInfo } from '@/lib/cad/floor3d-mep-info';

interface IBuildingCalcCardProps {
  readonly info: IMepInfo;
  readonly onClose: () => void;
  /** Другие линии под тем же щелчком и кабели лотка. */
  readonly nearby?: readonly { readonly label: string; readonly onSelect: () => void }[];
}

/**
 * Карточка объекта расчёта в 3D здания: слева внизу (на телефоне - снизу), прокрутка внутри. Высота
 * не даёт ей уйти под пометки и «Ещё» над моделью; плавающая панель «Конструкции» остаётся под ней. Esc обрабатывает просмотрщик:
 * сначала снимается объект, потом этаж. Ставить с `key` по объекту: фокус уходит на «Закрыть», при
 * закрытии возвращается туда, откуда карточку открыли.
 */
export const BuildingCalcCard: FC<IBuildingCalcCardProps> = ({ info, onClose, nearby = [] }) => {
  const close = useRef<HTMLButtonElement>(null);
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const opener = document.activeElement;
    const dialog = card.current;
    close.current?.focus({ preventScroll: true });
    return () => {
      const active = document.activeElement;
      // Фокус уже перенесён человеком на другой элемент - не забираем.
      const lost = active === null || active === document.body || dialog?.contains(active);
      if (lost && opener instanceof HTMLElement && opener.isConnected) {
        opener.focus({ preventScroll: true });
      }
    };
  }, []);

  return (
    <div
      ref={card}
      role="dialog"
      aria-label={`Объект расчёта: ${info.title}`}
      data-testid="building-calc-card"
      className="scroll-area absolute right-[var(--s-3)] bottom-[var(--s-3)] left-[var(--s-3)] z-30 flex max-h-[calc(40%-24px)] flex-col gap-[var(--s-4)] overflow-y-auto overscroll-contain rounded-[var(--radius-md)] border border-border-strong bg-surface-raised p-[var(--s-4)] shadow-[var(--shadow-2)] sm:right-auto sm:max-h-[calc(100%-72px)] sm:w-[min(320px,calc(50%-18px))]"
    >
      <div className="flex items-start justify-between gap-[var(--s-3)]">
        <h3 className="m-0 min-w-0 text-sm font-semibold [overflow-wrap:anywhere]">{info.title}</h3>
        <button
          ref={close}
          type="button"
          aria-label="Закрыть карточку"
          onClick={onClose}
          className="press -mt-[var(--s-2)] -mr-[var(--s-2)] grid h-[44px] w-[44px] flex-none place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text md:h-[28px] md:w-[28px]"
        >
          <span aria-hidden="true">×</span>
        </button>
      </div>
      {nearby.length > 0 && (
        <div
          role="group"
          aria-label="Рядом"
          className="flex flex-wrap items-center gap-x-[var(--s-3)]"
        >
          <span className="text-xs text-muted">Рядом:</span>
          {nearby.map((item, index) => (
            <button
              key={`${index}:${item.label}`}
              type="button"
              onClick={item.onSelect}
              className="press min-h-[44px] cursor-pointer text-xs text-accent underline [overflow-wrap:anywhere] md:min-h-[28px]"
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
      <MepInfoBody info={info} />
    </div>
  );
};
