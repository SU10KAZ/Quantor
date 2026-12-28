'use client';

import {
  useEffect,
  useId,
  useRef,
  useState,
  type FC,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react';

import { cx } from '@/components/ui';

/** Вид пункта меню; `tabIndex={-1}` ставит сам пункт: по меню ходят стрелками, а не Tab. */
export const MENU_ITEM =
  'press flex w-full items-center justify-between gap-[var(--s-4)] rounded-[var(--radius-sm)] px-[var(--s-4)] py-[7px] text-left text-md hover:bg-surface-muted focus-visible:-outline-offset-2 disabled:opacity-45 max-lg:min-h-[44px]';

const ITEMS = '[role^="menuitem"]:not(:disabled)';

/** Куда переходит фокус: шаг по кругу или край списка. */
const STEPS: Readonly<Record<string, 1 | -1>> = {
  ArrowDown: 1,
  ArrowRight: 1,
  ArrowUp: -1,
  ArrowLeft: -1,
};

interface IHeaderMenuProps {
  /** Доступное имя кнопки и меню. */
  readonly label: string;
  /** Имя самого меню, когда у кнопки оно длиннее. */
  readonly menuLabel?: string;
  readonly title?: string;
  readonly trigger: ReactNode;
  readonly triggerClassName?: string;
  /** Неинтерактивное над пунктами: кто вошёл. */
  readonly header?: ReactNode;
  readonly footer?: ReactNode;
  /** Пункты с ролью `menuitem` (нажатие закрывает меню) или `menuitemradio` (меню остаётся). */
  readonly children: ReactNode;
}

/** Кнопка шапки с выпадающим меню: стрелки, Home/End, Esc с возвратом фокуса, нажатие мимо. */
export const HeaderMenu: FC<IHeaderMenuProps> = ({
  label,
  menuLabel = label,
  title,
  trigger,
  triggerClassName,
  header,
  footer,
  children,
}) => {
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return undefined;
    menu.current?.querySelector<HTMLElement>(ITEMS)?.focus();
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !container.current?.contains(event.target)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!open) {
      if (event.key !== 'ArrowDown') return;
      event.preventDefault();
      setOpen(true);
      return;
    }
    if (event.key === 'Escape') {
      // Нажатие истрачено на меню: черновик и выбор на листе под ним остаются.
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      button.current?.focus();
      return;
    }
    if (event.key === 'Tab') {
      setOpen(false);
      return;
    }
    const items = Array.from(menu.current?.querySelectorAll<HTMLElement>(ITEMS) ?? []);
    const step = STEPS[event.key];
    const now = items.findIndex((item) => item === document.activeElement);
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? items.length - 1
          : step === undefined
            ? null
            : now === -1
              ? step === 1
                ? 0
                : items.length - 1
              : (now + step + items.length) % items.length;
    if (next === null) return;
    event.preventDefault();
    items[next]?.focus();
  };

  const onClick = (event: MouseEvent<HTMLDivElement>) => {
    const item = event.target instanceof Element ? event.target.closest('[role="menuitem"]') : null;
    if (item && !item.hasAttribute('data-keep-open')) setOpen(false);
  };

  return (
    <div ref={container} className="relative flex-none" onKeyDown={onKeyDown}>
      <button
        ref={button}
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={label}
        title={title ?? label}
        className={cx(
          'press relative grid size-10 touch-manipulation place-items-center rounded-full max-lg:size-11',
          triggerClassName,
        )}
      >
        {trigger}
      </button>

      {open && (
        <div
          tabIndex={-1}
          onClick={onClick}
          className="scroll-area animate-rise absolute top-[calc(100%+var(--s-2))] right-0 z-40 max-h-[calc(100dvh-var(--h-topbar)-var(--h-bottom-nav)-var(--safe-t)-var(--safe-b)-var(--s-6))] w-[272px] rounded-[var(--radius-lg)] border border-border-strong bg-surface-raised p-[var(--s-3)] shadow-[var(--shadow-2)] text-text outline-none"
        >
          {header}
          <div ref={menu} id={panelId} role="menu" aria-label={menuLabel}>
            {children}
          </div>
          {footer}
        </div>
      )}
    </div>
  );
};
