import type { TenderBuildingLayerRead } from '@quantor/api-client';

import { DISCIPLINE_LABELS, SYSTEM_LABELS, systemLabel, type TenderDiscipline } from './systems';

/**
 * Вкладка «ВИС (ЭОМ СС)»: расчёты по разделам и системам. ЭОМ и СС видны сразу, остальные системы -
 * только по галочке.
 */

type Layer = Pick<TenderBuildingLayerRead, 'calc_id' | 'discipline' | 'system' | 'title'>;

/** Раздел ЭОМ или СС: то, ради чего открыта вкладка. */
export const isElectrical = (layer: Pick<TenderBuildingLayerRead, 'discipline'>): boolean =>
  layer.discipline === 'eom' || layer.discipline === 'ss';

/** Сколько процентов включённых расчётов загружено; `null` - всё пришло. */
export const loadingPercent = (
  rows: readonly {
    readonly selected: boolean;
    readonly floors: number;
    readonly loaded: number;
    readonly failed: number;
  }[],
): number | null => {
  const selected = rows.filter((row) => row.selected);
  const total = selected.reduce((sum, row) => sum + row.floors, 0);
  const done = selected.reduce((sum, row) => sum + row.loaded + row.failed, 0);
  return done < total ? Math.floor((done / total) * 100) : null;
};

export interface IMepSystem<TRow> {
  readonly system: string;
  readonly label: string;
  readonly rows: readonly TRow[];
}

export interface IMepSection<TRow> {
  readonly key: TenderDiscipline;
  readonly label: string;
  readonly systems: readonly IMepSystem<TRow>[];
}

/** В панели название раздела «Механика» непонятно: там всё, что не ЭОМ и не СС. */
const SECTIONS: readonly { readonly key: TenderDiscipline; readonly label: string }[] = [
  { key: 'eom', label: DISCIPLINE_LABELS.eom },
  { key: 'ss', label: DISCIPLINE_LABELS.ss },
  { key: 'mech', label: 'Остальные системы' },
];

const SYSTEM_ORDER = Object.keys(SYSTEM_LABELS);
const orderOf = (system: string): number => {
  const at = SYSTEM_ORDER.indexOf(system);
  return at < 0 ? SYSTEM_ORDER.length : at;
};

/** Разделы в порядке ЭОМ, СС, остальные; внутри - системы в порядке словаря. Пустых разделов нет. */
export const groupMepRows = <TRow extends { readonly layer: Layer }>(
  rows: readonly TRow[],
): IMepSection<TRow>[] =>
  SECTIONS.flatMap(({ key, label }) => {
    const bySystem = new Map<string, TRow[]>();
    for (const row of rows) {
      const section = isElectrical(row.layer) ? row.layer.discipline : 'mech';
      if (section !== key) continue;
      const list = bySystem.get(row.layer.system);
      if (list === undefined) bySystem.set(row.layer.system, [row]);
      else list.push(row);
    }
    if (bySystem.size === 0) return [];
    const systems = [...bySystem]
      .sort(([a], [b]) => orderOf(a) - orderOf(b))
      .map(([system, items]) => ({ system, label: systemLabel(system), rows: items }));
    return [{ key, label, systems }];
  });
