import { buildSpecRows } from '@/components/workspace/cad/CadMonolithSheetSpec';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { classifyMonolithLayer } from '@/lib/cad/monolith-painter';
import {
  assumptionNote,
  constructionRows,
  contoursToggle,
  maskRows,
  maskVolumeNote,
  type IBriefLayers,
  type IBriefRow,
  type IBriefToggle,
} from '@/lib/cad/sheet-brief';
import type { SectionId } from '@/lib/documentSections';

export interface ISheetBrief {
  readonly rows: readonly IBriefRow[];
  /** Все контуры разом; `null` - контуров на листе нет. */
  readonly contours: IBriefToggle | null;
  /** Почему строк или кубов нет - словами. */
  readonly note: string | null;
}

const only = (note: string): ISheetBrief => ({ rows: [], contours: null, note });

type BriefSource = Pick<IWorkspaceCad, 'side' | 'beside'>;

const layersOf = ({ side, beside }: BriefSource): IBriefLayers | null => {
  const layers = side.view?.layers ?? null;
  return layers && { ...layers, only3d: layers.mode3d === true && !beside };
};

const maskBrief = (monolith: NonNullable<IWorkspaceCad['side']['monolith']>): ISheetBrief => {
  const { sheet, masks = null, review } = monolith;
  // Пока на листе ставят рамку замечания, слои не переключаются - так решает сам блок контуров.
  const busy = review !== undefined && (review.drawing || review.draft !== null);
  const classes = buildSpecRows(sheet, masks).map((row) => ({
    ...row,
    layer: classifyMonolithLayer(row.key),
  }));
  const contours: IBriefToggle = {
    visibility: monolith.visible ? 'shown' : 'hidden',
    onChange: monolith.onVisibleChange,
    disabled: busy,
  };
  if (classes.length === 0) {
    if (monolith.masksError !== null) return only(`Контуры не загрузились: ${monolith.masksError}`);
    if (monolith.masksLoading) return only('Контуры загружаются');
    return { rows: [], contours, note: 'Количеств по контурам нет' };
  }
  return {
    rows: maskRows(classes, monolith.layers, monolith.onToggleLayer, busy || !monolith.visible),
    contours,
    note: maskVolumeNote(
      sheet,
      classes.some((row) => row.areaM2 !== null),
    ),
  };
};

/** Что показать в карточке «На этом листе»; `null` - листа нет. `failed` - расчёт листа упал. */
export const sheetBriefOf = (
  cad: BriefSource,
  section: SectionId | null,
  failed = false,
): ISheetBrief | null => {
  const { side } = cad;
  const { monolith = null, constructions = null } = side;
  if (side.state === 'no-sheet') return null;
  // Контуры КР на листе АР - основа сверки, а не содержимое листа: считаем то, что посчитано по АР.
  const byMasks = monolith?.sheet.has_masks === true && section !== 'ar';
  const layers = layersOf(cad);

  if (!byMasks && constructions?.status === 'ready' && constructions.data) {
    const rows = constructionRows(constructions.data, layers, section === 'ar');
    return {
      rows,
      contours: contoursToggle(layers, constructions.data),
      note:
        rows.length === 0
          ? 'Конструкций на листе не найдено'
          : assumptionNote(constructions.data, section === 'ar'),
    };
  }
  if (monolith?.sheet.has_masks) return maskBrief(monolith);

  const contours = contoursToggle(layers);
  const because = (note: string): ISheetBrief => ({ rows: [], contours, note });
  if (side.state === 'loading') return because('Загружаем данные листа');
  if (side.state === 'error')
    return because(`Данные листа не загрузились: ${side.loadError ?? 'повторите позже'}`);
  if (failed) return because('Лист не посчитался. Причина — в «Что случилось»');
  if (side.state === 'none') return because('Лист ещё не посчитан');
  if (constructions?.loadError)
    return because(`Количества не загрузились: ${constructions.loadError}`);
  if (constructions?.status === 'loading' || (side.viewLoading && !constructions))
    return because('Загружаем количества');
  if (constructions?.calculating) return because('Лист считается');
  if (constructions?.notReadyText) return because(constructions.notReadyText);
  if (side.viewError) return because(side.viewError.text);
  return because('Количеств на этом листе нет');
};

/** Та же оговорка отдельной строкой карточки: «На проверке». */
export const captionNote = (caption: string | null): string | null =>
  caption && caption.charAt(0).toUpperCase() + caption.slice(1);
