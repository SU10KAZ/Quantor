import type { CadFloorGroupRead, CadFloorSheetRead } from '@quantor/api-client';

import type { SheetState } from '@/lib/cad/sheet-state';
import { plural, SHEETS_FORMS } from '@/lib/format';

/**
 * Колонка этажей на «Обзоре»: этажи корпуса, окрашенные по состоянию листов, и подписи к ним. Этажи одного
 * состояния - одна группа с одной подписью, даже если стоят не подряд: «16, 17, 19–21 этажи».
 */

/** Чем раньше, тем важнее: этаж показывает худшее из состояний своих листов. */
export const STATE_ORDER: readonly SheetState[] = ['failed', 'review', 'running', 'idle', 'done'];

type StatefulSheet = Pick<CadFloorSheetRead, 'revision_id' | 'page_index' | 'state'>;

/** Лист узнаётся по версии файла и странице: строки листа у страницы может не быть. */
export const sheetKey = (sheet: Pick<CadFloorSheetRead, 'revision_id' | 'page_index'>): string =>
  `${sheet.revision_id}:${sheet.page_index}`;

/** Типовой лист стоит на каждом своём этаже, а считается один раз. */
export const uniqueSheets = <T extends StatefulSheet>(sheets: readonly T[]): readonly T[] => [
  ...new Map(sheets.map((sheet) => [sheetKey(sheet), sheet])).values(),
];

export const worstState = (sheets: readonly Pick<StatefulSheet, 'state'>[]): SheetState =>
  STATE_ORDER.find((state) => sheets.some((sheet) => sheet.state === state)) ?? 'idle';

/** Сначала то, что ждёт человека; порядок внутри состояния - как в ответе. */
export const byState = <T extends StatefulSheet>(sheets: readonly T[]): readonly T[] =>
  [...sheets].sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state));

type Level = Pick<CadFloorGroupRead['floors'][number], 'floor' | 'label'>;

const numberText = (floor: number): string => (floor < 0 ? `−${Math.abs(floor)}` : String(floor));

/** «16, 17, 19–21»: диапазон - от трёх надземных этажей подряд. */
const rangesText = (floors: readonly number[]): string => {
  const parts: string[] = [];
  for (let at = 0; at < floors.length;) {
    const first = floors[at] as number;
    let end = at;
    while (first > 0 && floors[end + 1] === (floors[end] as number) + 1) end += 1;
    if (end - at >= 2) {
      parts.push(`${first}–${floors[end]}`);
      at = end + 1;
    } else {
      parts.push(numberText(first));
      at += 1;
    }
  }
  return parts.join(', ');
};

/** Подпись этажей снизу вверх: «−1, 1–15 этажи», «22–24 этажи, кровля». Имён не придумывает. */
export const floorsTitle = (levels: readonly Level[]): string => {
  const parts: string[] = [];
  let run: number[] = [];
  const flush = (): void => {
    if (run.length > 0) parts.push(`${rangesText(run)} ${run.length === 1 ? 'этаж' : 'этажи'}`);
    run = [];
  };
  for (const { floor, label } of levels) {
    if (floor !== null) {
      run.push(floor);
      continue;
    }
    flush();
    parts.push(label);
  }
  flush();
  const text = parts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
};

const NOTES: Readonly<Record<SheetState, readonly [string, string]>> = {
  done: ['принят', 'приняты'],
  review: ['проверить', 'проверить'],
  failed: ['с ошибкой', 'с ошибкой'],
  running: ['считается', 'считаются'],
  idle: ['не посчитан', 'не посчитаны'],
};

/** «6 листов не посчитаны», «1 лист с ошибкой». */
export const sheetsNote = (state: SheetState, count: number): string => {
  const [one, many] = NOTES[state];
  const noun = plural(count, SHEETS_FORMS);
  return `${count} ${noun} ${noun === SHEETS_FORMS[0] ? one : many}`;
};

/** Непрерывный участок этажей одного состояния: отрезок полосы рядом с домом. Индексы - снизу. */
export interface IFloorBand {
  readonly state: SheetState;
  readonly from: number;
  readonly to: number;
}

export interface IFloorStateGroup {
  readonly state: SheetState;
  readonly title: string;
  readonly note: string;
  /** Самый высокий из участков группы - к нему ведёт выноска подписи. */
  readonly anchor: IFloorBand;
  /** Все листы этажей группы без повторов, важные - первыми. */
  readonly sheets: readonly CadFloorSheetRead[];
}

export interface IHouse {
  /** Состояния этажей снизу вверх. */
  readonly states: readonly SheetState[];
  /** Сверху вниз, как стоят на доме. */
  readonly groups: readonly IFloorStateGroup[];
}

const bandsOf = (states: readonly SheetState[]): readonly IFloorBand[] => {
  const bands: IFloorBand[] = [];
  states.forEach((state, index) => {
    const last = bands.at(-1);
    if (last?.state === state) bands[bands.length - 1] = { ...last, to: index };
    else bands.push({ state, from: index, to: index });
  });
  return bands;
};

export const houseOf = (group: Pick<CadFloorGroupRead, 'floors'>): IHouse => {
  const states = group.floors.map((floor) => worstState(floor.sheets));
  const bands = bandsOf(states);
  const groups = STATE_ORDER.flatMap((state): IFloorStateGroup[] => {
    const own = bands.filter((band) => band.state === state);
    const first = own[0];
    if (first === undefined) return [];
    const floors = group.floors.filter((_, index) => states[index] === state);
    const sheets = uniqueSheets(floors.flatMap((floor) => floor.sheets));
    const size = (band: IFloorBand): number => band.to - band.from;
    return [
      {
        state,
        title: floorsTitle(floors),
        note: sheetsNote(state, sheets.filter((sheet) => sheet.state === state).length),
        // Из равных участков - верхний: подпись не уезжает вниз, к соседним.
        anchor: own.reduce((best, band) => (size(band) >= size(best) ? band : best), first),
        sheets: byState(sheets),
      },
    ];
  });
  return { states, groups: groups.sort((a, b) => b.anchor.from - a.anchor.from) };
};

/** Листы без этажа по состояниям: рисовать нечего, остаётся список. */
export const stateGroups = (
  sheets: readonly CadFloorSheetRead[],
): readonly Pick<IFloorStateGroup, 'state' | 'note' | 'sheets'>[] =>
  STATE_ORDER.flatMap((state) => {
    const own = uniqueSheets(sheets).filter((sheet) => sheet.state === state);
    return own.length > 0 ? [{ state, note: sheetsNote(state, own.length), sheets: own }] : [];
  });

/** Корпус, с которого открывается дом: где лежит следующий лист на проверку, иначе первый. */
export const defaultGroupKey = (
  groups: readonly CadFloorGroupRead[],
  next: CadFloorSheetRead | null,
): string | null => {
  const wanted = next === null ? null : sheetKey(next);
  const home = groups.find((group) =>
    group.floors.some((floor) => floor.sheets.some((sheet) => sheetKey(sheet) === wanted)),
  );
  return (home ?? groups[0])?.key ?? null;
};

/** Название листа; без него - номер страницы. */
export const sheetTitle = (sheet: Pick<CadFloorSheetRead, 'title' | 'page_index'>): string =>
  sheet.title?.trim() || `Лист ${sheet.page_index + 1}`;
