'use client';
import { HeaderMenu, MENU_ITEM } from '@/components/shell/HeaderMenu';
import { Button } from '@/components/ui';
import { IconMore } from '@/components/ui/icons';

interface Props {
  compact: boolean;
  busy: boolean;
  onExit: () => void;
  next: { label: string; onClick: () => void } | undefined;
  pdf:
    | { target: boolean; available: boolean; fit: () => void; visible: boolean; toggle: () => void }
    | undefined;
}

// На телефоне оставляем на виду переходы по вопросам и масштаб. Действия с листом
// открываются привычной кнопкой шапки, не требуют горизонтальной прокрутки.
export function GuideActions({ compact, busy, next, pdf, onExit }: Props) {
  if (!compact)
    return (
      <>
        {next && (
          <Button
            compact
            disabled={busy}
            className="min-h-11 max-w-[28vw] whitespace-nowrap"
            onClick={next.onClick}
          >
            <span className="truncate" title={next.label}>
              {next.label}
            </span>
          </Button>
        )}
        <Button compact disabled={busy} className="min-h-11 whitespace-nowrap" onClick={onExit}>
          К листу
        </Button>
      </>
    );
  const item = {
    type: 'button',
    role: 'menuitem',
    tabIndex: -1,
    className: MENU_ITEM,
    disabled: busy,
  } as const;
  return (
    <HeaderMenu label="Действия с листом" trigger={<IconMore />}>
      {pdf && (
        <>
          <button {...item} disabled={busy || !pdf.available} onClick={pdf.fit}>
            {pdf.target ? 'К месту' : 'Весь лист'}
          </button>
          <button {...item} onClick={pdf.toggle}>
            {pdf.visible ? 'Скрыть контуры' : 'Показать контуры'}
          </button>
        </>
      )}
      {next && (
        <button {...item} onClick={next.onClick}>
          {next.label}
        </button>
      )}
      <button {...item} onClick={onExit}>
        К листу
      </button>
    </HeaderMenu>
  );
}
