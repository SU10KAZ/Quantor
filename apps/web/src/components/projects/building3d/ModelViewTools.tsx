import { Button, cx } from '@/components/ui';
import { IconChevronLeft, IconEye, IconEyeOff, IconLayers } from '@/components/ui/icons';

export const modelSelect =
  'h-11 min-w-0 rounded-[var(--radius-md)] border border-border-control bg-surface px-2 text-sm text-text md:h-[var(--h-ctl)]';

interface IModelViewToolsProps {
  exploded: boolean;
  onExplode?: () => void;
  wallsHidden?: boolean;
  onToggleWalls?: (() => void) | undefined;
  /** «Показать внутри»: оболочки изделий расчётов полупрозрачны. */
  inside?: boolean;
  onToggleInside?: (() => void) | undefined;
  onFit: () => void;
  onBack?: () => void;
  labels?: boolean;
  onLabels?: () => void;
  inline?: boolean;
  disabled?: boolean;
}

export const ModelViewTools = ({
  exploded,
  onExplode,
  wallsHidden = false,
  onToggleWalls,
  inside = false,
  onToggleInside,
  onFit,
  onBack,
  labels,
  onLabels,
  inline,
  disabled,
}: IModelViewToolsProps) => (
  <div
    role="group"
    aria-label="Управление видом"
    className={cx(
      'flex items-center gap-1',
      inline && 'flex-wrap max-sm:justify-center',
      !inline &&
        'absolute bottom-3 left-1/2 z-10 -translate-x-1/2 rounded-[var(--radius-lg)] border border-border bg-surface/95 p-1 shadow-[var(--shadow-1)]',
    )}
  >
    {onBack && (
      <Button variant="ghost" icon={<IconChevronLeft />} onClick={onBack}>
        Назад к сборке
      </Button>
    )}
    {onExplode && (
      <Button
        variant="ghost"
        className="aria-pressed:bg-accent-soft aria-pressed:text-accent"
        icon={<IconLayers />}
        aria-pressed={exploded}
        disabled={disabled}
        onClick={onExplode}
      >
        {exploded ? 'Собрать этажи' : 'Разнести этажи'}
      </Button>
    )}
    {onToggleWalls && (
      <Button
        variant="ghost"
        className="aria-pressed:bg-accent-soft aria-pressed:text-accent"
        icon={wallsHidden ? <IconEye /> : <IconEyeOff />}
        aria-pressed={wallsHidden}
        disabled={disabled}
        onClick={onToggleWalls}
      >
        {wallsHidden ? 'Показать стены' : 'Скрыть стены'}
      </Button>
    )}
    {onToggleInside && (
      <Button
        variant="ghost"
        className="aria-pressed:bg-accent-soft aria-pressed:text-accent"
        icon={inside ? <IconEye /> : <IconEyeOff />}
        aria-pressed={inside}
        disabled={disabled}
        onClick={onToggleInside}
      >
        Показать внутри
      </Button>
    )}
    {onLabels && (
      <Button
        variant="ghost"
        iconOnly
        icon={labels ? <IconEye /> : <IconEyeOff />}
        aria-pressed={labels}
        aria-label={labels ? 'Скрыть подписи' : 'Показать подписи'}
        title={labels ? 'Скрыть подписи' : 'Показать подписи'}
        onClick={onLabels}
      />
    )}
    {(onExplode || onToggleWalls || onToggleInside || onBack) && (
      <span className="h-5 w-px bg-border" />
    )}
    <Button
      variant="ghost"
      onClick={onFit}
      disabled={disabled}
      icon={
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
          <path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5" />
        </svg>
      }
    >
      Вписать
    </Button>
  </div>
);
