import type { FC } from 'react';

import { MENU_ITEM } from '@/components/shell/HeaderMenu';
import { cx } from '@/components/ui';

export interface IBuildingModel {
  readonly key: 'masks' | 'floors' | 'sheets' | 'mep';
  readonly label: string;
  readonly query: string;
}

interface IBuildingMenuProps {
  /** Модели, которые есть у проекта: одна - выбирать нечего. */
  readonly models: readonly IBuildingModel[];
  readonly active: IBuildingModel['key'] | null;
  /** Есть листы КР с контурами. */
  readonly hasSheets: boolean;
  readonly refreshing: boolean;
  readonly onOpen: (query: string) => void;
  readonly onRefresh: () => void;
}

const SEPARATOR =
  'mt-[var(--s-3)] border-t border-border pt-[var(--s-3)] first:mt-0 first:border-0';

/** «Ещё» на «Здании»: какую модель показать, таблицы монолита, сверка АР и КР, листы КР и обновление данных. */
export const BuildingMenu: FC<IBuildingMenuProps> = ({
  models,
  active,
  hasSheets,
  refreshing,
  onOpen,
  onRefresh,
}) => (
  <>
    {models.length > 1 && (
      <div role="group" aria-label="Модель" className={SEPARATOR}>
        {models.map(({ key, label, query }) => (
          <button
            key={key}
            type="button"
            role="menuitemradio"
            aria-checked={key === active}
            tabIndex={-1}
            className={cx(MENU_ITEM, key === active && 'font-medium text-accent')}
            onClick={() => onOpen(query)}
          >
            {label}
            {key === active && <span aria-hidden="true">✓</span>}
          </button>
        ))}
      </div>
    )}
    <div role="none" className={SEPARATOR}>
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className={MENU_ITEM}
        onClick={() => onOpen('source=monolith')}
      >
        Таблицы монолита
      </button>
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className={MENU_ITEM}
        onClick={() => onOpen('source=compare')}
      >
        АР и КР
      </button>
      {hasSheets && (
        <button
          type="button"
          role="menuitem"
          tabIndex={-1}
          className={MENU_ITEM}
          onClick={() => onOpen('source=masks&list=1')}
        >
          Листы КР
        </button>
      )}
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className={MENU_ITEM}
        disabled={refreshing}
        title="Прочитать данные заново и пересобрать модель"
        onClick={onRefresh}
      >
        {refreshing ? 'Обновляем…' : 'Обновить'}
      </button>
    </div>
  </>
);
