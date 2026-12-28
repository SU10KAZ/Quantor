import type { ISheetStatus } from '@/lib/sheet-status';

import type { ISheetName } from './sheet-names';

/** Что написано о листе в строке над чертежом и в шапке телефона. */
export interface ISheetHeading {
  readonly title: string;
  /** Мелкая строка: «+45,000 · АР1.1, лист 18». */
  readonly place: string;
  /** Полное имя, файл и версия - подсказкой. */
  readonly tooltip: string;
  /** `null` - состояние ещё не прочитано. */
  readonly status: ISheetStatus | null;
  /** Этап идёт прямо сейчас. */
  readonly busy: boolean;
  /** Подробность к состоянию: что идёт, что упало. */
  readonly detail: string | null;
  /** На экране не последний расчёт листа. */
  readonly oldRun: boolean;
}

interface IPlaceInput {
  readonly name: ISheetName;
  /** Номер листа: из штампа или порядковый. */
  readonly sheet: string;
  /** Шифр тома «АР1.1»; `null` - по имени файла не определился. */
  readonly code: string | null;
  readonly documentTitle: string;
}

const withoutExtension = (title: string): string => title.replace(/\.pdf$/i, '');

export const sheetPlace = ({ name, sheet, code, documentTitle }: IPlaceInput): string => {
  const volume = code ?? withoutExtension(documentTitle);
  const number = `лист ${sheet}`;
  // Название не определилось, и заголовок сам говорит номер: второй раз его не пишем.
  const where = name.title.toLowerCase() === number ? volume : `${volume}, ${number}`;
  return name.elevation === null ? where : `${name.elevation} · ${where}`;
};

export const sheetTooltip = ({
  name,
  documentTitle,
  revision,
}: {
  readonly name: ISheetName;
  readonly documentTitle: string;
  readonly revision: string | null;
}): string =>
  [
    name.full,
    withoutExtension(documentTitle),
    revision !== null ? `версия файла ${revision}` : null,
  ]
    .filter((part) => part !== null)
    .join('\n');
