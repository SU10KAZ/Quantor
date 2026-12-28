import type { IFloorEntry, IVolumeRow, IVolumeSection } from '@/lib/volumes/table-model';

/** Выбранный вклад: чья величина и с какого листа. Ключ - пара, один лист есть у многих строк. */
export interface IOrigin {
  readonly row: IVolumeRow;
  readonly entry: IFloorEntry;
}

export const originKey = (origin: IOrigin): string => `${origin.row.key}:${origin.entry.key}`;

export const findOrigin = (
  sections: readonly IVolumeSection[],
  key: string | null,
): IOrigin | null => {
  if (key === null) return null;
  for (const row of sections.flatMap((section) => section.rows)) {
    const entry = row.entries.find((item) => originKey({ row, entry: item }) === key);
    if (entry) return { row, entry };
  }
  return null;
};
