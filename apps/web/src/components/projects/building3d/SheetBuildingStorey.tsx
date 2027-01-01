import type { FC, ReactNode } from 'react';

import { REVIEW_TONE, siteTokens } from '@/lib/cad/building-viewer-colors';
import { elevationText } from '@/lib/cad/floor-names';
import { storeyQuantities } from '@/lib/cad/floor-quantities';
import type { ISheetStorey } from '@/lib/cad/sheet-building';
import { sheetName, squareMetres } from '@/lib/cad/sheet-building-text';
import type { SheetState } from '@/lib/cad/sheet-state';
import { formatNumber } from '@/lib/cad/view-format';

import { FloorCard } from './shell/FloorCard';
import { QuantityList } from './shell/QuantityList';

interface ISheetBuildingStoreyProps {
  readonly storey: ISheetStorey;
  readonly volumeName: string;
  readonly state: SheetState | null;
  readonly onOpen: () => void;
}

/** Имя этажа тома: номер, а без него - название вида с листа. */
export const storeyName = ({ floor, title }: Pick<ISheetStorey, 'floor' | 'title'>): string => {
  if (floor === null) return title ?? 'Номер этажа не определён';
  return `${floor < 0 ? `−${-floor}` : floor} этаж`;
};

/** Состояние листа этажа. Модель считает лист непринятым - «Принято» рядом с ней не пишем. */
export const storeyState = (
  { sheetAccepted }: Pick<ISheetStorey, 'sheetAccepted'>,
  state: SheetState | null,
): SheetState | null => (state === 'done' && sheetAccepted !== true ? 'review' : state);

/** Образец цвета непринятых тел на модели с подписью. */
export const ReviewMark: FC<{ readonly children: ReactNode }> = ({ children }) => (
  <span className="inline-flex min-w-0 items-center gap-[var(--s-3)] text-xs text-text">
    <span
      aria-hidden="true"
      className="size-3 flex-none rounded-[var(--radius-xs)]"
      // Цвет тот же, что на модели, - динамическое значение.
      style={{ backgroundColor: `var(${siteTokens[REVIEW_TONE]})` }}
    />
    <span className="tabular min-w-0 [overflow-wrap:anywhere]">{children}</span>
  </span>
);

const heights = (storey: ISheetStorey): string => {
  const low = storey.verticals.reduce((value, item) => Math.min(value, item.heightMm), Infinity);
  const high = storey.verticals.reduce((value, item) => Math.max(value, item.heightMm), 0);
  return low === high ? `${low} мм` : `${low}–${high} мм`;
};

/** Карточка этажа тома КР: что построено и по какому листу. Числа - из ответа сервера. */
export const SheetBuildingStorey: FC<ISheetBuildingStoreyProps> = ({
  storey,
  volumeName,
  state,
  onOpen,
}) => {
  const rows = storey.previewOf ? [] : storeyQuantities(storey);
  return (
    <FloorCard
      title={storeyName(storey)}
      place={volumeName}
      state={state}
      elevation={elevationText(storey.topMm)}
      onOpenPlan={onOpen}
      details={
        <div className="flex flex-col gap-[var(--s-2)] text-xs text-muted [overflow-wrap:anywhere]">
          <p>{sheetName(storey.view)}</p>
          {storey.title && storey.floor !== null && <p>{storey.title}</p>}
          {!storey.previewOf && storey.frameNote && <p>{storey.frameNote}</p>}
          {storey.slabs.map((slab, index) => (
            <p key={index} className="tabular">
              {slab.kind === 'foundation' ? 'Фундамент' : 'Плита'} {slab.thicknessMm} мм, площадь{' '}
              {squareMetres(slab.areaM2)}
              {slab.repeatedM2 !== null &&
                `, из них ${squareMetres(slab.repeatedM2)} посчитано на другом листе`}
            </p>
          ))}
          {storey.verticals.length > 0 && <p>Высота стен и колонн {heights(storey)}</p>}
          {storey.beams.length > 0 && (
            <>
              <p className="font-medium">Расчётные части балок</p>
              {storey.beams.map((beam, index) => (
                <p className="tabular" key={index}>
                  Сечение {beam.widthMm} × {beam.heightMm} мм · верх части{' '}
                  {elevationText(beam.topMm)} м · низ {elevationText(beam.bottomMm)} м ·{' '}
                  {formatNumber(beam.volumeM3, 3, 'м³')} · {beam.source}
                </p>
              ))}
            </>
          )}
        </div>
      }
    >
      {storey.previewOf && (
        <p className="text-xs text-warning">
          Локальная сетка по листу {storey.previewOf}. В объёмы и IFC не входит.
          {storey.frameNote && ` ${storey.frameNote}`}
        </p>
      )}
      {storey.sheetAccepted !== true && (
        <ReviewMark>На проверке: лист {storey.page} не принят</ReviewMark>
      )}
      {rows.length > 0 && (
        <QuantityList rows={rows} state={state} review={storey.sheetAccepted !== true} />
      )}
      {storey.slabs.length === 0 && <p className="text-xs text-muted">Плиты этажа в модели нет</p>}
      {storey.verticals.length === 0 && (
        <p className="text-xs text-muted">Стен и колонн этажа в модели нет</p>
      )}
    </FloorCard>
  );
};
