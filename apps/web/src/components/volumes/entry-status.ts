import { sheetStatusOf, type ISheetStatus } from '@/lib/sheet-status';
import type { IFloorEntry } from '@/lib/volumes/table-model';

// Состояние есть только у листов текущей версии файла: приняли другой чертёж.
const REPLACED: ISheetStatus = {
  label: 'Загружена новая версия файла',
  plural: 'Загружена новая версия файла',
  tone: 'neutral',
  mark: 'dot',
};

export const entryStatus = (entry: Pick<IFloorEntry, 'source'>): ISheetStatus =>
  entry.source.state ? sheetStatusOf(entry.source.state) : REPLACED;
