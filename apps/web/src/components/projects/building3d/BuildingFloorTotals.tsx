'use client';

import type { FC } from 'react';

import { ConstructionsTotals } from '@/components/workspace/cad/ConstructionsTotals';
import { WALLS_NOT_READY, useCadConstructions } from '@/lib/cad/constructions-queries';
import { cadErrorText } from '@/lib/cad/errors';
import { sheetQuantities } from '@/lib/cad/floor-quantities';
import type { SheetState } from '@/lib/cad/sheet-state';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { extractCode } from '@/lib/errors';
import { Skeleton } from '@/components/ui';

import { Disclosure } from './shell/Disclosure';
import { QuantityList } from './shell/QuantityList';

interface IBuildingFloorTotalsProps {
  /** Параметры чтения листа; `null` - читать нечего. */
  readonly params: ICadViewParams | null;
  /** Задание листа ещё читается. */
  readonly pending: boolean;
  /** Состояние листа: принятые количества и те, что ждут проверки, названы по-разному. */
  readonly state: SheetState | null;
}

const NO_OP = (): void => undefined;

/** Количества листа этажа: считает сервер, здесь только показ. Полный свод - по нажатию. */
export const BuildingFloorTotals: FC<IBuildingFloorTotalsProps> = ({ params, pending, state }) => {
  const query = useCadConstructions(params, true);

  if (pending || (params !== null && query.isPending)) {
    return (
      <div role="status" aria-label="Загрузка итогов" className="flex flex-col gap-[var(--s-2)]">
        <Skeleton className="h-[12px] w-full" />
        <Skeleton className="h-[12px] w-[70%]" />
        <Skeleton className="h-[12px] w-[85%]" />
      </div>
    );
  }
  if (params === null) {
    return <p className="text-xs text-muted">Итоги недоступны: у листа нет готового расчёта.</p>;
  }
  if (query.isError || query.data === undefined) {
    return (
      <p role="status" className="text-xs text-muted [overflow-wrap:anywhere]">
        {extractCode(query.error) === WALLS_NOT_READY
          ? 'Конструкции листа ещё не посчитаны.'
          : cadErrorText(query.error)}
      </p>
    );
  }
  const rows = sheetQuantities(query.data);
  return (
    <div className="min-w-0">
      {rows.length > 0 ? (
        <QuantityList rows={rows} state={state} />
      ) : (
        <p className="text-xs text-muted">Конструкций на листе нет.</p>
      )}
      <Disclosure title="Длины, площади и число конструкций">
        <div className="max-w-full overflow-x-auto [overscroll-behavior-x:contain]">
          <ConstructionsTotals data={query.data} activeGroup={null} onSelectGroup={NO_OP} />
        </div>
      </Disclosure>
    </div>
  );
};
