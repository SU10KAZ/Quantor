/**
 * Общая раскладка таблиц «Объёмов»: до 768 px строка - карточка из трёх колонок, шире - строка
 * таблицы. Подпись величины нужна только карточке: в таблице её заменяет шапка.
 */

export const ROW =
  'border-t border-border max-md:grid max-md:grid-cols-3 max-md:gap-x-[var(--s-4)] max-md:py-[var(--s-3)] md:table-row';
export const TITLE_CELL =
  'text-left align-middle font-normal max-md:col-span-full md:py-[var(--s-1)] md:pr-[var(--s-4)]';
export const UNIT_CELL = 'text-muted max-md:hidden md:px-[var(--s-3)] md:py-[var(--s-4)]';
export const NUMBER_CELL =
  'tabular max-md:block max-md:min-w-0 max-md:pb-[var(--s-3)] md:px-[var(--s-4)] md:py-[var(--s-4)] md:text-right';
export const CELL_LABEL = 'block text-xs font-normal text-muted md:hidden';
const HEAD = 'py-[var(--s-4)] text-xs font-normal text-muted';
export const HEAD_TITLE_CELL = `${HEAD} pr-[var(--s-4)] text-left`;
export const HEAD_UNIT_CELL = `${HEAD} px-[var(--s-3)] text-left`;
export const HEAD_CELL = `${HEAD} px-[var(--s-4)] text-right`;
/** Кнопка на всю ячейку названия. */
export const ROW_BUTTON =
  'flex min-h-[44px] w-full min-w-0 cursor-pointer items-center gap-[var(--s-4)] rounded-[var(--radius-sm)] text-left [-webkit-tap-highlight-color:transparent] [touch-action:manipulation]';
export const TEXT_BUTTON =
  'inline-flex min-h-[44px] cursor-pointer items-center rounded-[var(--radius-sm)] text-left text-accent underline-offset-4 hover:underline [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-[28px]';
