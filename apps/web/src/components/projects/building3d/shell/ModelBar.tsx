import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';
import { IconHome, IconLayers } from '@/components/ui/icons';

interface IGlyphProps {
  readonly d: string;
}

const Glyph: FC<IGlyphProps> = ({ d }) => (
  <svg
    aria-hidden="true"
    width="18"
    height="18"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.6"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    <path d={d} />
  </svg>
);

const RULER = 'M3 16 16 3l5 5L8 21zM7 12l2 2m1-5 2 2m1-5 2 2';
const DOWNLOAD = 'M12 4v11m0 0 4.5-4.5M12 15l-4.5-4.5M5 20h14';

export type BarPanel = 'layers' | 'download';

interface IModelBarProps {
  /** Ничего не выбрано: показано всё здание. */
  readonly whole: boolean;
  readonly onWhole: () => void;
  /** Замера нет (холст не запустился) - `undefined`. */
  readonly measuring?: boolean;
  readonly onMeasure?: () => void;
  readonly panels: Readonly<Record<BarPanel, boolean>>;
  readonly layersLabel: string;
  readonly open: string | null;
  readonly onPanel: (panel: BarPanel) => void;
}

interface IBarButtonProps {
  readonly icon: ReactNode;
  readonly label: string;
  /** Короткая подпись под значком на телефоне. */
  readonly short?: string;
  readonly pressed?: boolean;
  readonly expanded?: boolean;
  readonly onClick: () => void;
}

const BarButton: FC<IBarButtonProps> = ({ icon, label, short, pressed, expanded, onClick }) => (
  <button
    type="button"
    aria-label={label}
    aria-pressed={pressed}
    aria-expanded={expanded}
    onClick={onClick}
    className={cx(
      'press flex min-h-[44px] touch-manipulation items-center justify-center gap-[var(--s-2)] rounded-[var(--radius-md)] text-sm whitespace-nowrap hover:bg-surface-muted lg:min-h-[36px]',
      'max-md:min-w-0 max-md:flex-1 max-md:flex-col max-md:gap-0 max-md:text-micro md:px-[var(--s-4)] lg:max-xl:px-[var(--s-3)]',
      (pressed || expanded) && 'bg-accent-soft text-accent',
    )}
  >
    {/* На 1024 модель уже всего: рядом список и карточка, поэтому там одни подписи. */}
    <span className="lg:max-xl:hidden">{icon}</span>
    <span className="md:hidden">{short ?? label}</span>
    <span className="max-md:hidden">{label}</span>
  </button>
);

/** Плавающая панель под моделью: всё здание, слои, замер, файлы. */
export const ModelBar: FC<IModelBarProps> = ({
  whole,
  onWhole,
  measuring,
  onMeasure,
  panels,
  layersLabel,
  open,
  onPanel,
}) => (
  <div
    role="toolbar"
    aria-label="Модель"
    className="absolute bottom-[var(--s-4)] left-1/2 z-20 flex -translate-x-1/2 items-center gap-[var(--s-1)] rounded-[var(--radius-lg)] border border-border-strong bg-surface-raised p-[var(--s-1)] shadow-[var(--shadow-2)] max-md:w-[calc(100%-24px)]"
  >
    <BarButton icon={<IconHome />} label="Всё здание" pressed={whole} onClick={onWhole} />
    {panels.layers && (
      <BarButton
        icon={<IconLayers />}
        label={layersLabel}
        expanded={open === 'layers'}
        onClick={() => onPanel('layers')}
      />
    )}
    {onMeasure && (
      <BarButton
        icon={<Glyph d={RULER} />}
        label="Измерить"
        pressed={measuring ?? false}
        onClick={onMeasure}
      />
    )}
    {panels.download && (
      <>
        <span aria-hidden="true" className="h-5 w-px flex-none bg-border max-md:hidden" />
        <BarButton
          icon={<Glyph d={DOWNLOAD} />}
          label="Скачать модель"
          short="Скачать"
          expanded={open === 'download'}
          onClick={() => onPanel('download')}
        />
      </>
    )}
  </div>
);
