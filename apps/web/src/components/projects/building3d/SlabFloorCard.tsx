import type { CadSlabFloorRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { siteTokens } from '@/lib/cad/building-viewer-colors';
import { elevationText } from '@/lib/cad/floor-names';
import { sheetName, squareMetres } from '@/lib/cad/sheet-building-text';
import type { SheetState } from '@/lib/cad/sheet-state';

import { FloorCard } from './shell/FloorCard';
import { QuantityList } from './shell/QuantityList';

interface ISlabFloorCardProps {
  readonly row: CadSlabFloorRead;
  readonly name: string;
  readonly state: SheetState | null;
  readonly verticals: number;
  /** Номер страницы PDF с 1. */
  readonly onOpen: (page: number) => void;
  readonly onCheck: () => void;
}

const levelText = (row: CadSlabFloorRead): string | null => {
  if (row.level_source === 'table') return 'Отметка по таблице этажей';
  return row.level_source === 'plan' ? 'Отметка по марке плана' : null;
};

/** Карточка этажа по листу КР: объём плиты и число вертикалей - из ответа сервера. */
export const SlabFloorCard: FC<ISlabFloorCardProps> = ({
  row,
  name,
  state,
  verticals,
  onOpen,
  onCheck,
}) => {
  const section = row.section_page ?? null;
  const level = section === null ? levelText(row) : null;
  return (
    <FloorCard
      title={name}
      place={`Корпус ${row.grid}`}
      state={state}
      elevation={elevationText(row.top_mm)}
      onOpenPlan={() => onOpen(Number(row.view.split('.')[0]))}
      secondary={
        <Button variant="ghost" className="w-full justify-center" onClick={onCheck}>
          Сверить с соседним этажом
        </Button>
      }
      details={
        <div className="flex flex-col items-start gap-[var(--s-2)] text-xs text-muted">
          <p>
            {sheetName(row.view)}, площадь нетто {squareMetres(row.area_m2)}, отверстий {row.holes}
          </p>
          {level && <p>{level}</p>}
          {section !== null && (
            <Button variant="ghost" onClick={() => onOpen(section)}>
              Открыть разрез, стр. {section}
            </Button>
          )}
        </div>
      }
    >
      <QuantityList
        state={state}
        rows={[
          {
            key: 'slab',
            label: `Плита ${row.thickness_mm} мм`,
            value: row.volume_m3,
            unit: 'м³',
            token: siteTokens.slab,
          },
          {
            key: 'verticals',
            label: 'Стены и колонны',
            value: verticals,
            unit: 'шт.',
            token: siteTokens.monolith,
          },
        ]}
      />
      {row.vertical_top_mm === null && verticals > 0 && (
        <p className="text-xs text-muted">Высоты стен и колонн нет: на модели только контуры</p>
      )}
      {row.contact_hold && <p className="text-xs text-warning">Высота снята. {row.contact_hold}</p>}
    </FloorCard>
  );
};
