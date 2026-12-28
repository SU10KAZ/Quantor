'use client';

import type { CadFloorGroupRead } from '@quantor/api-client';
import { useMemo, useState, type FC } from 'react';

import { cx } from '@/components/ui';
import type { SheetState } from '@/lib/cad/sheet-state';
import { houseOf } from '@/lib/overview/floor-groups';
import { COLUMN_WIDTH, columnLayout } from '@/lib/overview/house-layout';
import { useElementSize } from '@/lib/overview/use-element-size';

import { HouseLabels } from './HouseLabels';
import { SheetsDialog } from './SheetsDialog';

/** Цвета те же, что у полосы состояний (`SheetStatesBar`) и значков листа. */
const FLOOR_FILLS: Readonly<Record<SheetState, string>> = {
  done: 'bg-fill-success',
  review: 'bg-fill-warning',
  failed: 'bg-fill-danger',
  running: 'bg-accent',
  idle: 'bg-fill-idle',
};

interface IHouseViewProps {
  readonly projectId: string;
  readonly group: CadFloorGroupRead;
}

/** Этажи корпуса колонкой снизу вверх цветом состояния листов, рядом подписи групп. */
export const HouseView: FC<IHouseViewProps> = ({ projectId, group }) => {
  const [box, size] = useElementSize<HTMLDivElement>();
  const [picked, setPicked] = useState<SheetState | null>(null);

  const house = useMemo(() => houseOf(group), [group]);
  const layout = size && columnLayout(size, group.floors.length);
  const chosen = house.groups.find((item) => item.state === picked) ?? null;

  return (
    <>
      <div
        ref={box}
        className="relative h-[300px] flex-none overflow-hidden lg:h-auto lg:min-h-0 lg:flex-1"
      >
        {layout && (
          <div aria-hidden="true" data-testid="floor-column">
            {house.states.map((state, index) => {
              const span = layout.spans[index];
              if (!span) return null;
              const height = span.bottom - span.top;
              return (
                <span
                  key={index}
                  data-floor={index}
                  data-state={state}
                  onClick={() => setPicked(state)}
                  className={cx('absolute cursor-pointer rounded-[2px]', FLOOR_FILLS[state])}
                  style={{
                    left: layout.columnX,
                    top: span.top,
                    width: COLUMN_WIDTH,
                    height: Math.max(1, height - (height > 9 ? 2 : 1)),
                  }}
                />
              );
            })}
          </div>
        )}
        {size && layout && (
          <HouseLabels
            house={house}
            spans={layout.spans}
            barX={layout.barX}
            labelX={layout.labelX}
            labelWidth={layout.labelWidth}
            size={size}
            onPick={setPicked}
          />
        )}
      </div>
      <SheetsDialog
        projectId={projectId}
        title={chosen?.title ?? ''}
        sheets={chosen?.sheets ?? null}
        onClose={() => setPicked(null)}
      />
    </>
  );
};
