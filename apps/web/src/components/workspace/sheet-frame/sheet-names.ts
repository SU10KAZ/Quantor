import type { CadSheetFloorTitle } from '@quantor/api-client';

import { floorsText, formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { formatElevation } from '@/lib/model/model-elements';

/** Как назвать лист человеку: этаж с чертежа, без него - из названия в штампе, иначе номер. */
export interface ISheetName {
  /** Строка списка: «16 этаж», «Кровля», короткое название или «Лист 7». */
  readonly short: string;
  /** Корпус и секция: «К9 · С3»; нет - `null`. */
  readonly place: string | null;
  /** Заголовок листа: «План 16 этажа». */
  readonly title: string;
  /** Отметка «+45,000»; не известна - `null`. */
  readonly elevation: string | null;
  /** Полное имя для подсказки. */
  readonly full: string;
}

interface ISheetNameInput {
  readonly index: number;
  readonly label: string | null;
  readonly floorTitle?: CadSheetFloorTitle | null;
  /** Название из штампа. */
  readonly title?: string | null;
  /** Подпись листа-источника расчётов: без этажа с чертежа она главнее штампа. */
  readonly source?: { readonly caption: string } | null;
}

/** Уровни без номера этажа: подпись строки и заголовок. */
const LEVELS: readonly {
  readonly kind: string;
  readonly test: RegExp;
  readonly short: string;
  readonly title: string;
}[] = [
  {
    kind: 'roof_exit',
    test: /выход\S*\s+на\s+кровл/i,
    short: 'Выход на кровлю',
    title: 'План выхода на кровлю',
  },
  { kind: 'roof', test: /кровл/i, short: 'Кровля', title: 'План кровли' },
  {
    kind: 'technical',
    test: /техпространств|тех\S*\s*этаж|техэтаж/i,
    short: 'Техэтаж',
    title: 'План техэтажа',
  },
];

const PLAN = /^\s*(план|схем|раскладк)/i;
/** Плита над этажом и покрытие относятся к двум уровням: этаж по такому названию не определить. */
const BETWEEN = /(над|под)\s+[-−+]?\d+\S*\s+этаж/i;
const NUMBER = String.raw`[+]?([-−]?\d+)(?:-?(?:го|ого|ый|ой|й|ий|м|ом))?`;
const SPAN = new RegExp(String.raw`${NUMBER}\s*(?:-|–|—|\.{2,}|…|по)\s*${NUMBER}\s*этаж`, 'i');
const LIST = new RegExp(String.raw`((?:${NUMBER}\s*(?:,|и)\s*)+${NUMBER})\s*этаж`, 'i');
const SINGLE = new RegExp(String.raw`(?:^|\s)${NUMBER}\s*этаж`, 'i');
const CORPS = /корпус[а-я]*\s*№?\s*(\d+[а-я]?)/i;
const SCALE = /[\s.,]*\(?\s*[МM]\s*1\s*:\s*\d+\s*\)?\.?\s*$/;
const ELEVATION = /отм\S*\s*([+-−]?\d+[.,]\d{3})(?:\s*(\.{2,}|…|,|и)\s*([+-−]?\d+[.,]\d{3}))?/i;

const minus = (value: string): string => value.replace('-', '−');

/** Этажи из названия в штампе; не названы однозначно - `null`. */
const floorsOf = (title: string): string | null => {
  if (!PLAN.test(title) || BETWEEN.test(title)) return null;
  const span = SPAN.exec(title);
  if (span) return `${span[1]}–${span[2]}`;
  const list = LIST.exec(title);
  if (list) return (list[1]?.match(/[-−]?\d+/g) ?? []).join(', ');
  return SINGLE.exec(title)?.[1] ?? null;
};

const elevationOf = (title: string): string | null => {
  const found = ELEVATION.exec(title);
  if (!found?.[1]) return null;
  const sign = (value: string) => minus(value.replace('.', ','));
  if (!found[3]) return sign(found[1]);
  return `${sign(found[1])}${found[2] === ',' || found[2] === 'и' ? ', ' : '…'}${sign(found[3])}`;
};

const many = (floors: string): boolean => /[–,]/.test(floors);

/** Имя листа для списка, заголовка и подсказки. */
export const sheetNameOf = ({
  index,
  label,
  floorTitle = null,
  title = null,
  source = null,
}: ISheetNameInput): ISheetName => {
  const sheet = `Лист ${label ?? index + 1}`;
  const stamp = title?.trim() || null;
  const clean = stamp?.replace(SCALE, '') || null;
  const floors = floorsText(floorTitle?.floors) ?? (stamp ? floorsOf(stamp) : null);
  // Уровень без номера берётся по виду заголовка с чертежа, а без него - по словам штампа.
  const level =
    floors !== null
      ? null
      : (LEVELS.find((item) => item.kind === floorTitle?.kind) ??
        (stamp && PLAN.test(stamp) && !BETWEEN.test(stamp)
          ? LEVELS.find((item) => item.test.test(stamp))
          : undefined) ??
        null);
  const corps = floorTitle?.corps ?? (stamp ? CORPS.exec(stamp)?.[1] : null) ?? null;
  const place = [corps && `К${corps}`, floorTitle?.section && `С${floorTitle.section}`]
    .filter(Boolean)
    .join(' · ');
  const mark = floorTitle?.marks_mm?.[0];
  const name: ISheetName = {
    short: floors !== null ? `${minus(floors)} этаж` : (level?.short ?? clean ?? sheet),
    place: place || null,
    title:
      floors !== null
        ? `План ${minus(floors)} ${many(floors) ? 'этажей' : 'этажа'}`
        : (level?.title ?? clean ?? sheet),
    elevation:
      mark !== undefined ? formatElevation(mark) : stamp !== null ? elevationOf(stamp) : null,
    full: formatFloorTitleFull(floorTitle) ?? stamp ?? sheet,
  };
  if (source === null || formatFloorTitle(floorTitle, '') !== '') return name;
  const { caption } = source;
  return { ...name, short: caption, place: null, title: caption, full: caption };
};

/** Имена, которых в списке больше одного: рядом с ними нужен номер листа. */
export const repeatedNames = (names: readonly ISheetName[]): ReadonlySet<string> => {
  const seen = new Set<string>();
  const repeated = new Set<string>();
  for (const { short, place } of names) {
    const key = `${short}|${place ?? ''}`;
    if (seen.has(key)) repeated.add(key);
    seen.add(key);
  }
  return repeated;
};
