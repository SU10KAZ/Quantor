'use client';

import type { RegionRead } from '@quantor/api-client';
import type { ComponentProps, FC, ReactNode } from 'react';

import { InspectorSection, cx } from '@/components/ui';
import { WorkspaceCadSide } from '@/components/workspace/cad/WorkspaceCadSide';
import { MeasurementInspector } from '@/components/workspace/MeasurementInspector';
import { RegionInspector } from '@/components/workspace/RegionInspector';

import type { SheetControl } from './SheetCanvas';
import type { SheetTakeoff } from './useSheetTakeoff';
import type { SheetCalibration } from './useScaleCalibration';

interface ISheetSideProps {
  readonly control: SheetControl;
  /** Панель CAD; `null` - открыт обмер или исходный чертёж. */
  readonly cad: ComponentProps<typeof WorkspaceCadSide> | null;
  /** Идёт обмер: панель показывает свойства измерения. */
  readonly measuring: boolean;
  readonly takeoff: SheetTakeoff;
  readonly calibration: SheetCalibration;
  readonly canMeasure: boolean;
  readonly pageLabel: string | null;
  /** Выбранный блок распознавания; `null` - не выбран или блоки скрыты. */
  readonly region: RegionRead | null;
  readonly regionPlace: string;
  readonly onCloseRegion: () => void;
  /** «Данные с листа» вне CAD; `null` - лист не источник расчётов. */
  readonly sources: ReactNode;
}

/** Правая панель листа: сверка этажа, разделы CAD, свойства измерения или блока. */
export const SheetSide: FC<ISheetSideProps> = ({
  control,
  cad,
  measuring,
  takeoff,
  calibration,
  canMeasure,
  pageLabel,
  region,
  regionPlace,
  onCloseRegion,
  sources,
}) => {
  const { selected } = takeoff;
  return (
    <div
      className={cx(
        'flex min-h-0 flex-1 flex-col overflow-auto overscroll-contain',
        !cad && 'gap-[var(--s-5)] p-[var(--s-4)]',
      )}
    >
      {control ? (
        control.side
      ) : cad ? (
        <>
          {region && (
            <div className="flex-none border-b border-border p-[var(--s-4)]">
              <div className="mb-[var(--s-3)] flex items-center justify-between gap-[var(--s-3)]">
                <span className="text-xs font-medium text-muted">Свойства блока</span>
                <button
                  type="button"
                  aria-label="Закрыть свойства блока"
                  onClick={onCloseRegion}
                  className="min-h-[32px] rounded-[var(--radius-sm)] border border-border px-[var(--s-3)] text-xs text-muted transition-colors duration-[var(--dur-fast)] hover:text-text max-lg:min-h-[44px]"
                >
                  Закрыть
                </button>
              </div>
              <RegionInspector region={region} sheetLabel={regionPlace} />
            </div>
          )}
          <WorkspaceCadSide {...cad} />
        </>
      ) : measuring ? (
        <MeasurementInspector
          measurement={selected}
          item={takeoff.items.find((row) => row.id === selected?.takeoff_item_id) ?? null}
          calibration={
            calibration.calibrations.find((row) => row.id === selected?.scale_calibration_id) ??
            null
          }
          quantity={selected ? (takeoff.quantityByMeasurement[selected.id] ?? null) : null}
          sheetLabel={pageLabel}
          canEdit={canMeasure}
          onDelete={takeoff.deletion.ask}
        />
      ) : region ? (
        <RegionInspector region={region} sheetLabel={regionPlace} />
      ) : (
        (sources ?? (
          <InspectorSection title="Ничего не выбрано">
            <p className="text-xs text-muted">
              Выберите область на чертеже — здесь появятся её идентификатор, тип, координаты и
              распознанный текст.
            </p>
          </InspectorSection>
        ))
      )}
    </div>
  );
};
