'use client';

import { useRef, type FC, type ReactNode } from 'react';

import { cx } from '@/components/ui';
import { labelForClass } from '@/components/workspace/cad/CadMonolithSheetSpec';
import { CAD_EDIT_PERMISSION } from '@/components/workspace/cad/useCadEditMode';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { constructionTitle } from '@/lib/cad/construction-labels';
import { amountsCaption } from '@/lib/cad/sheet-brief';
import type { SectionId } from '@/lib/documentSections';
import { useHasPermission } from '@/lib/session';
import { SHEET_STATUS, type ISheetStatus } from '@/lib/sheet-status';
import { useCompact } from '@/lib/use-compact';

import { planBusy } from './plan-busy';
import { sheetBriefOf } from './sheet-brief-model';
import { SheetBriefCard } from './SheetBriefCard';
import { SheetConstructionCard } from './SheetConstructionCard';
import { SheetMaskCard } from './SheetMaskCard';

export interface ISheetCardsProps {
  readonly cad: IWorkspaceCad;
  /** `float` - над чертежом справа внизу; `below3d` - под 3D в «Рядом»; `sheet` - снизу на телефоне. */
  readonly placement: 'float' | 'below3d' | 'sheet';
  readonly status: ISheetStatus | null;
  /** Открыт прежний расчёт: состояние листа относится не к этим числам. */
  readonly oldRun: boolean;
  readonly section: SectionId | null;
  readonly canRemark: boolean;
  /** Открыть правку, при `panelId` - сразу на этом разделе панели. */
  readonly onFix: (panelId?: string) => void;
  readonly onRemark: () => void;
}

const FRAME: Readonly<Record<ISheetCardsProps['placement'], string>> = {
  float:
    'w-[300px] max-w-full max-h-[min(420px,60dvh)] rounded-[var(--radius-lg)] border border-border bg-surface-raised p-[var(--s-3)] shadow-[var(--shadow-2)]',
  below3d: 'w-full max-h-[min(320px,45dvh)] border-t border-border bg-surface p-[var(--s-4)]',
  sheet: 'w-full max-h-[45dvh] border-t border-border bg-surface-raised p-[var(--s-4)]',
};

/**
 * Карточка листа: «На этом листе», а при выборе на плане или в 3D на её месте - выбранная
 * конструкция. Выбор и видимость слоёв свои не хранит: они общие с панелью, планом и 3D.
 */
export const SheetCards: FC<ISheetCardsProps> = ({
  cad,
  placement,
  status,
  oldRun,
  section,
  canRemark,
  onFix,
  onRemark,
}) => {
  const frame = useRef<HTMLDivElement>(null);
  const compact = useCompact();
  // Правка контуров - работа для широкого экрана: на телефоне и планшете только проверка.
  const canFix = useHasPermission(CAD_EDIT_PERMISSION) && !compact;
  // Карточка закрывала бы место работы.
  if (placement !== 'below3d' && planBusy(cad)) return null;

  const { side } = cad;
  const { monolith = null, constructions = null, constructionCard = null } = side;
  const caption = amountsCaption(status, oldRun);
  const onClosed = () => frame.current?.focus();

  const construction =
    constructionCard && constructionCard.suspended !== true ? (
      <SheetConstructionCard
        key={constructionCard.construction.id}
        card={constructionCard}
        openings={constructions?.data?.openings ?? []}
        placement={placement}
        caption={caption}
        byKr={section === 'ar'}
        remarks={canRemark ? (side.view?.remarks ?? null) : null}
        onRemark={onRemark}
        onFix={canFix ? () => onFix('constructions') : null}
        onClosed={onClosed}
      />
    ) : null;
  const element = monolith?.focusId
    ? monolith.masks?.elements.find((item) => item.id === monolith.focusId)
    : undefined;
  const mask =
    monolith && element ? (
      <SheetMaskCard
        key={element.id}
        monolith={monolith}
        element={element}
        placement={placement}
        caption={caption}
        onRemark={canRemark ? onRemark : null}
        onFix={canFix ? () => onFix('review') : null}
        onClosed={onClosed}
      />
    ) : null;
  // В 3D этажа выбирают конструкции DXF, на плане КР - контуры.
  const selected = cad.floor3d !== null ? (construction ?? mask) : (mask ?? construction);

  const selectedName =
    selected === construction && constructionCard
      ? constructionTitle(constructionCard.construction)
      : element
        ? labelForClass(element.element_class)
        : '';
  let content: ReactNode = selected;
  if (selected === null) {
    const brief = sheetBriefOf(cad, section, status?.label === SHEET_STATUS.failed.label);
    if (brief === null) return null;
    content = <SheetBriefCard brief={brief} caption={caption} placement={placement} />;
  }
  return (
    <div
      ref={frame}
      tabIndex={-1}
      data-testid="sheet-cards"
      className={cx('pointer-events-auto flex min-h-0 flex-col outline-none', FRAME[placement])}
    >
      <p aria-live="polite" className="sr-only">
        {selected === null ? '' : `Выбрано: ${selectedName}`}
      </p>
      {content}
    </div>
  );
};
