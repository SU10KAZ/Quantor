import type { CadConstructionGroupRead, CadConstructionsRead } from '@quantor/api-client';

import { siteTokens } from './building-viewer-colors';
import { materialLabel } from './construction-labels';
import type { ISheetSplit, ISheetStorey, ISheetVolume } from './sheet-building';
import type { SheetState } from './sheet-state';

/**
 * Строки количеств карточки этажа. Числа - как их отдал сервер, по одной строке на его группу: здесь
 * ничего не складывается. Не посчитано - `null`, а не 0.
 */

export interface IQuantityRow {
  readonly key: string;
  readonly label: string;
  readonly value: number | null;
  readonly unit: 'м³' | 'м²' | 'шт.';
  /** Токен цвета материала на модели; нет - строка без образца цвета. */
  readonly token: string | null;
}

const NAMES: Readonly<Record<CadConstructionGroupRead['kind'], string>> = {
  floor_slab: 'Плита',
  monolith_wall: 'Стены монолитные',
  monolith_pylon: 'Пилоны',
  monolith_column: 'Колонны',
  masonry: 'Кладка',
  frame_partition: 'Перегородки',
};

const tokenOf = (kind: CadConstructionGroupRead['kind']): string => {
  if (kind === 'floor_slab') return siteTokens.slab;
  return kind === 'masonry' || kind === 'frame_partition'
    ? siteTokens.masonry
    : siteTokens.monolith;
};

/** Итоги листа: плита, монолит, кладка, перегородки (площадью) и двери. */
export const sheetQuantities = ({
  totals,
  summary,
}: Pick<CadConstructionsRead, 'totals' | 'summary'>): readonly IQuantityRow[] => {
  const nameOf = (group: CadConstructionGroupRead): string =>
    `${group.element === 'lintel' ? 'Перемычки, ' : ''}${
      group.element === 'lintel' ? NAMES[group.kind].toLowerCase() : NAMES[group.kind]
    } ${group.thickness_mm} мм`;
  const repeated = new Map<string, number>();
  for (const group of totals) repeated.set(nameOf(group), (repeated.get(nameOf(group)) ?? 0) + 1);
  const rows = totals.map((group, index): IQuantityRow => {
    const name = nameOf(group);
    // Одна толщина из двух материалов - две группы сервера: без материала строки не отличить.
    const label =
      (repeated.get(name) ?? 0) > 1 ? `${name}, ${materialLabel(group.material)}` : name;
    const area = group.kind === 'frame_partition';
    return {
      key: `${index}`,
      label,
      value: area ? group.wall_area_m2 : group.volume_m3,
      unit: area ? 'м²' : 'м³',
      token: tokenOf(group.kind),
    };
  });
  const doors = summary.door_count ?? 0;
  return doors > 0
    ? [...rows, { key: 'doors', label: 'Двери', value: doors, unit: 'шт.', token: null }]
    : rows;
};

/** Этаж тома КР: плиты с объёмом сервера, стены и колонны - числом: объёма по этажу сервер не даёт. */
export const storeyQuantities = (storey: ISheetStorey): readonly IQuantityRow[] => [
  ...storey.slabs.map((slab, index): IQuantityRow => ({
    key: `slab-${index}`,
    label: `${slab.kind === 'foundation' ? 'Фундамент' : 'Плита'} ${slab.thicknessMm} мм`,
    value: slab.volumeM3,
    unit: 'м³',
    token: siteTokens.slab,
  })),
  ...(storey.verticals.length > 0
    ? [
        {
          key: 'verticals',
          label: 'Стены и колонны',
          value: storey.verticals.length,
          unit: 'шт.',
          token: siteTokens.monolith,
        } as const,
      ]
    : []),
];

interface IVolumePart {
  readonly state: SheetState | null;
  readonly rows: readonly IQuantityRow[];
}

/** Том КР: принятое и то, что ждёт проверки, - раздельно, как их отдал сервер; пустая часть не нужна. */
export const volumeQuantities = (volume: ISheetVolume): readonly IVolumePart[] => {
  const part = (
    state: SheetState | null,
    { slabsM3, verticalsM3 }: ISheetSplit['accepted'],
  ): IVolumePart => ({
    state,
    // Ноль здесь - не объём, а отсутствие тел: ни одной конструкции этого вида том не поставил.
    // `null` - объём не определён: строка остаётся, вместо числа - «не определено».
    rows: [
      { key: 'slabs', label: 'Плиты', value: slabsM3, unit: 'м³', token: siteTokens.slab } as const,
      {
        key: 'verticals',
        label: 'Стены и колонны',
        value: verticalsM3,
        unit: 'м³',
        token: siteTokens.monolith,
      } as const,
    ].filter(({ value }) => value !== 0),
  });
  const parts =
    volume.split === null
      ? [part(null, volume)]
      : [part('done', volume.split.accepted), part('review', volume.split.review)];
  return parts.filter(({ rows }) => rows.length > 0);
};
