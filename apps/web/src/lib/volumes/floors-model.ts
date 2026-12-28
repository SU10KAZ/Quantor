import type { CadFloorGroupRead } from '@quantor/api-client';

import {
  compareFloors,
  type Amount,
  type BuildingIndex,
  type FloorPlace,
  type IFloorEntry,
  type IParts,
  type IVolumeRow,
  type IVolumeSection,
} from './table-model';

/**
 * Объёмы по корпусам и этажам. Складываются только присланные величины одной конструкции в одной
 * единице, принятое и непроверенное - отдельно; чего не хватает, сумма говорит признаком «неполно».
 */

/** Корпус листа по его месту в проекте. Корпус один или лист стоит в нескольких - подписи нет. */
export const buildingIndex = (
  groups: readonly Pick<CadFloorGroupRead, 'key' | 'label' | 'floors'>[],
): BuildingIndex => {
  const index = new Map<string, string>();
  if (groups.length < 2) return index;
  const doubtful = new Set<string>();
  for (const { label, floors } of groups) {
    for (const { revision_id, page_index } of floors.flatMap((floor) => floor.sheets)) {
      const key = `${revision_id}:${page_index}`;
      const known = index.get(key);
      if (known !== undefined && known !== label) doubtful.add(key);
      index.set(key, label);
    }
  }
  for (const key of doubtful) index.delete(key);
  return index;
};

export const addAmounts = (amounts: readonly Amount[]): Amount => {
  let sum: number | null = null;
  let incomplete = false;
  for (const amount of amounts) {
    if (amount.state === 'value') {
      sum = (sum ?? 0) + amount.value;
      incomplete ||= amount.incomplete;
    } else if (amount.state === 'unknown') incomplete = true;
  }
  if (sum !== null) return { state: 'value', value: sum, incomplete };
  return { state: incomplete ? 'unknown' : 'none' };
};

export interface IFloorLine {
  readonly key: string;
  readonly row: IVolumeRow;
  /** Вклад листов этажа в конструкцию. */
  readonly entries: readonly IFloorEntry[];
  /** `null` - итог посчитан до разделения по приёмке. */
  readonly parts: IParts | null;
  readonly total: Amount;
}

export interface IFloorSection extends FloorPlace {
  readonly key: string;
  readonly lines: readonly IFloorLine[];
}

const lineOf = (row: IVolumeRow, entries: readonly IFloorEntry[]): IFloorLine => {
  const sum = (accepted: boolean): Amount =>
    addAmounts(entries.filter((entry) => entry.accepted === accepted).map(({ amount }) => amount));
  return {
    key: row.key,
    row,
    entries,
    parts: entries.some((entry) => entry.accepted === null)
      ? null
      : { accepted: sum(true), review: sum(false) },
    total: addAmounts(entries.map(({ amount }) => amount)),
  };
};

export const floorSections = (sections: readonly IVolumeSection[]): readonly IFloorSection[] => {
  const floors = new Map<string, { place: FloorPlace; lines: IFloorLine[] }>();
  for (const row of sections.flatMap((section) => section.rows)) {
    const byFloor = new Map<string, IFloorEntry[]>();
    for (const entry of row.entries) {
      const key = entry.known
        ? `${entry.building ?? ''}|${entry.floor ?? ''}|${entry.label}`
        : 'unknown';
      const same = byFloor.get(key);
      if (same) same.push(entry);
      else byFloor.set(key, [entry]);
    }
    for (const [key, entries] of byFloor) {
      const [place] = entries;
      if (place === undefined) continue;
      const line = lineOf(row, entries);
      const floor = floors.get(key);
      if (floor) floor.lines.push(line);
      else floors.set(key, { place, lines: [line] });
    }
  }
  return [...floors]
    .map(([key, { place, lines }]) => ({
      key,
      building: place.known ? place.building : null,
      floor: place.floor,
      label: place.label,
      known: place.known,
      lines,
    }))
    .sort(compareFloors);
};
