'use client';

import type { FC, ReactNode } from 'react';

import { HeaderMenu, MENU_ITEM } from '@/components/shell/HeaderMenu';
import { cx } from '@/components/ui';
import { IconMore } from '@/components/ui/icons';
import type { IDrawingLook } from '@/components/viewer/DrawingViewport';

import type { ISheetViews } from './SheetRow';

/** Действие меню; `on` - переключатель с галочкой. */
export interface ISheetMenuItem {
  readonly label: string;
  /** Короткая подробность под названием. */
  readonly note?: string | null;
  readonly on?: boolean;
  readonly onClick: () => void;
}

export interface ISheetLookControl {
  readonly look: IDrawingLook;
  readonly onChange: (look: IDrawingLook) => void;
  /** На листе есть контуры КР: им доступен вид без заливки. */
  readonly masks: boolean;
  /** Показана сверка этажей: можно оставить одни различия. */
  readonly differences: boolean;
  /** Наложений на листе нет - выбирать вид нечему. */
  readonly overlays: boolean;
  /** Лупа ходит за курсором: на касании её нет. */
  readonly lens: boolean;
}

interface ISheetMenuProps {
  readonly items: readonly ISheetMenuItem[];
  /** Исходный файл; `null` - ссылка ещё не получена. */
  readonly pdfHref: string | null;
  readonly view: readonly ISheetMenuItem[];
  readonly look: ISheetLookControl;
  /** Телефон: в строке листа переключателю вида нет места; `null` - вид один. */
  readonly views?: ISheetViews | null;
  /** Файл, версия, сколько листов проверено. */
  readonly facts: readonly string[];
}

const GROUP = 'border-t border-border pt-[var(--s-2)] mt-[var(--s-2)]';
const HEADING = 'px-[var(--s-4)] pt-[var(--s-2)] text-xs text-muted';

const Tick: FC<{ readonly on: boolean }> = ({ on }) => (
  <span aria-hidden="true" className="w-4 flex-none text-center text-accent">
    {on ? '✓' : ''}
  </span>
);

const Item: FC<ISheetMenuItem> = ({ label, note = null, on, onClick }) => (
  <button
    type="button"
    role={on === undefined ? 'menuitem' : 'menuitemcheckbox'}
    aria-checked={on}
    tabIndex={-1}
    onClick={onClick}
    className={MENU_ITEM}
  >
    <span className="min-w-0 flex-1">
      {label}
      {note !== null && <span className="block text-xs text-muted">{note}</span>}
    </span>
    {on !== undefined && <Tick on={on} />}
  </button>
);

const Look: FC<ISheetLookControl> = ({ look, onChange, masks, differences, overlays, lens }) => {
  const modes = [
    { value: 'fill', label: masks ? 'Контуры с заливкой' : 'Чертёж с контурами', shown: true },
    { value: 'outline', label: 'Контуры без заливки', shown: masks },
    { value: 'differences', label: 'Только различия', shown: differences },
    { value: 'source', label: 'Только чертёж', shown: true },
  ] as const;
  const shown = modes.filter((mode) => mode.shown);
  // Выбранного вида на этом листе нет - холст рисует заливку, меню говорит то же.
  const value = shown.some((mode) => mode.value === look.mode) ? look.mode : 'fill';
  return (
    <>
      {overlays &&
        shown.map((mode) => (
          <button
            key={mode.value}
            type="button"
            role="menuitemradio"
            aria-checked={mode.value === value}
            tabIndex={-1}
            title={mode.value === 'source' ? 'На время: удерживайте H' : undefined}
            onClick={() => onChange({ ...look, mode: mode.value })}
            className={MENU_ITEM}
          >
            {mode.label}
            <Tick on={mode.value === value} />
          </button>
        ))}
      {overlays && masks && (
        <Item
          label="Тонкие линии"
          on={look.thin}
          onClick={() => onChange({ ...look, thin: !look.thin })}
        />
      )}
      {lens && (
        <Item
          label="Лупа PDF ×3"
          on={look.lens}
          onClick={() => onChange({ ...look, lens: !look.lens })}
        />
      )}
    </>
  );
};

/** Меню листа: всё, что нужно не каждый раз. */
export const SheetMenu: FC<ISheetMenuProps> = ({
  items,
  pdfHref,
  view,
  look,
  views = null,
  facts,
}) => {
  const footer: ReactNode = facts.length > 0 && (
    <div
      data-testid="sheet-facts"
      className={cx(
        GROUP,
        'grid gap-[var(--s-1)] px-[var(--s-4)] pb-[var(--s-2)] text-xs text-muted',
      )}
    >
      {facts.map((fact) => (
        <span key={fact} className="[overflow-wrap:anywhere]">
          {fact}
        </span>
      ))}
    </div>
  );
  return (
    <HeaderMenu
      label="Меню листа"
      trigger={<IconMore aria-hidden="true" width={20} height={20} />}
      triggerClassName="text-muted hover:bg-surface-muted hover:text-text"
      footer={footer}
    >
      {views && (
        <div
          role="group"
          aria-label="Вид листа"
          className="mb-[var(--s-2)] border-b border-border pb-[var(--s-2)]"
        >
          <p aria-hidden="true" className={cx(HEADING, 'm-0')}>
            Вид листа
          </p>
          {views.items.map((item) => (
            <button
              key={item}
              type="button"
              role="menuitemradio"
              aria-checked={item === views.value}
              tabIndex={-1}
              onClick={() => views.onChange(item)}
              className={MENU_ITEM}
            >
              {`Вид ${item}`}
              <Tick on={item === views.value} />
            </button>
          ))}
        </div>
      )}
      {items.map((item) => (
        <Item key={item.label} {...item} />
      ))}
      {pdfHref !== null && (
        <a
          href={pdfHref}
          target="_blank"
          rel="noopener noreferrer"
          role="menuitem"
          tabIndex={-1}
          className={MENU_ITEM}
        >
          Открыть PDF
        </a>
      )}
      <div role="group" aria-label="Вид чертежа" className={GROUP}>
        <p aria-hidden="true" className={cx(HEADING, 'm-0')}>
          Вид чертежа
        </p>
        {view.map((item) => (
          <Item key={item.label} {...item} />
        ))}
        <Look {...look} />
      </div>
    </HeaderMenu>
  );
};
