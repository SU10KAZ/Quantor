/**
 * Черновик участка подземной гидроизоляции. Поля - строками, как их набрал человек; тело запроса
 * собирается из них. Проверка повторяет контракт сервера, сервер всё равно проверяет заново.
 */

import type { CadUndergroundPartWrite } from '@quantor/api-client';

import {
  canBeAbsent,
  isAbsent,
  type IDrawn,
  type Part,
  type PartKind,
  type PartParams,
  type WallLocation,
} from './types';
import {
  HEIGHT_MAX_MM,
  SIZE_MAX_MM,
  countProblem,
  distanceField,
  distanceProblem,
  elevationField,
  elevationProblem,
  metresToMm,
  numberField,
  parseNumber,
  sizeProblem,
} from './underground-numbers';
import { ABSENT_SOURCE, KIND_LABELS } from './underground-texts';

export const NAME_MAX = 200;
export const SOURCE_MAX = 500;
export const MAX_MARKS = 100;
export const MAX_DOORS = 50;
export const MAX_ROWS = 200;

type Mark = NonNullable<Extract<PartParams, { kind: 'wall' }>['ground']>[number];
type SlopeRow = NonNullable<Extract<PartParams, { kind: 'slope' }>['rows']>[number];

interface IRow {
  /** Ключ строки на экране: порядковый номер меняется при удалении. */
  readonly key: number;
}

export interface IMarkDraft extends IRow {
  /** Расстояние от начала участка, м. */
  readonly at: string;
  readonly elevation: string;
}

export interface IDoorDraft extends IRow {
  readonly width: string;
  readonly count: string;
  /** От начала участка до ближнего края, м; пусто - место не важно. */
  readonly at: string;
}

export interface ISlopeDraft extends IRow {
  readonly shape: SlopeRow['shape'];
  readonly name: string;
  readonly length: string;
  readonly width: string;
  readonly depth: string;
  readonly angle: string;
  readonly count: string;
  readonly sizeAt: NonNullable<SlopeRow['size_at']>;
}

export interface IPartDraft {
  readonly name: string;
  readonly source: string;
  /**
   * «Здесь по проекту нет». Отметки, состав и «допущение» остаются в черновике, но не отправляются:
   * отметку сняли - они на месте.
   */
  readonly absent: boolean;
  readonly assumption: boolean;
  readonly templateId: string | null;
  /** Высота уступа или края, ширина полки, мм. */
  readonly size: string;
  readonly heightStart: string;
  readonly heightEnd: string;
  readonly location: WallLocation;
  readonly bottom: string;
  /** Земля: абсолютные отметки. */
  readonly ground: readonly IMarkDraft[];
  /** Верх стены от нуля. */
  readonly top: readonly IMarkDraft[];
  /** Верх плиты двора от нуля. */
  readonly deck: readonly IMarkDraft[];
  readonly doors: readonly IDoorDraft[];
  readonly rows: readonly ISlopeDraft[];
}

let lastKey = 0;
const nextKey = (): number => {
  lastKey += 1;
  return lastKey;
};

/** Первая отметка почти всегда стоит в начале участка. */
export const emptyMark = (first: boolean): IMarkDraft => ({
  key: nextKey(),
  at: first ? '0' : '',
  elevation: '',
});

export const emptyDoor = (): IDoorDraft => ({
  key: nextKey(),
  width: '',
  count: '1',
  at: '',
});

/** Новый типоразмер повторяет вид, угол и сторону прошлого: на схеме они обычно одинаковы. */
export const nextSlope = (previous: ISlopeDraft | undefined): ISlopeDraft => ({
  key: nextKey(),
  shape: previous?.shape ?? 'rect',
  name: '',
  length: '',
  width: '',
  depth: previous?.depth ?? '',
  angle: previous?.angle ?? '',
  count: '1',
  sizeAt: previous?.sizeAt ?? 'wide',
});

export const emptyDraft = (
  kind: PartKind,
  number: number,
  templateId: string | null,
): IPartDraft => ({
  name: `${KIND_LABELS[kind]} ${number}`,
  source: '',
  absent: false,
  assumption: false,
  templateId,
  size: '',
  heightStart: '',
  heightEnd: '',
  location: 'facade',
  bottom: '',
  ground: [emptyMark(true)],
  top: [emptyMark(true)],
  deck: [emptyMark(true)],
  doors: [],
  rows: kind === 'slope' ? [nextSlope(undefined)] : [],
});

const marksOf = (
  marks: readonly Mark[] | undefined,
  absolute: boolean,
): readonly IMarkDraft[] | null =>
  marks === undefined || marks.length === 0
    ? null
    : marks.map((mark) => ({
        key: nextKey(),
        at: distanceField(mark.at_mm),
        elevation: elevationField(mark.elevation_mm, absolute),
      }));

const isNumber = (value: number | null | undefined): value is number =>
  value !== null && value !== undefined;

const paramsDraft = (params: PartParams): Partial<IPartDraft> => {
  switch (params.kind) {
    case 'slab':
      return {};
    case 'slope':
      return {
        rows: (params.rows ?? []).map((row) => ({
          key: nextKey(),
          shape: row.shape,
          name: row.name ?? '',
          length: numberField(row.length_mm),
          width: numberField(row.width_mm),
          depth: numberField(row.depth_mm),
          angle: numberField(row.angle_deg),
          count: numberField(row.count),
          sizeAt: row.size_at ?? 'wide',
        })),
      };
    case 'step':
      return { size: numberField(params.height_mm) };
    case 'edge':
      return { absent: params.absent ?? false, size: numberField(params.height_mm) };
    case 'shelf':
      return { size: numberField(params.width_mm) };
    case 'wall':
      return {
        absent: params.absent ?? false,
        location: params.location,
        bottom: elevationField(params.bottom_mm, false),
        ...withMarks('ground', marksOf(params.ground, true)),
        ...withMarks('top', marksOf(params.top, false)),
      };
    case 'yard_wall':
      return {
        ...withMarks('deck', marksOf(params.deck, false)),
        ...withMarks('ground', marksOf(params.ground, true)),
        doors: (params.doors ?? []).map((door) => ({
          key: nextKey(),
          width: numberField(door.width_mm),
          count: numberField(door.count),
          at: isNumber(door.at_mm) ? distanceField(door.at_mm) : '',
        })),
      };
    case 'deck_step':
      return {
        heightStart: numberField(params.height_start_mm),
        heightEnd: numberField(params.height_end_mm),
      };
  }
};

const withMarks = (
  field: 'ground' | 'top' | 'deck',
  marks: readonly IMarkDraft[] | null,
): Partial<IPartDraft> => (marks === null ? {} : { [field]: marks });

export const draftOf = (part: Part): IPartDraft => ({
  ...emptyDraft(part.kind, 1, part.template_id),
  name: part.name,
  source: part.source_note,
  assumption: part.assumption,
  ...paramsDraft(part.params),
});

/** Ошибки по полям: `name`, `bottom`, у строк таблиц - `<ключ строки>.<поле>`. */
export type PartProblems = Readonly<Record<string, string>>;

/** Строка, в которой ничего не набрали, - ещё не отметка: в запрос она не идёт. */
const written = (mark: IMarkDraft): boolean => mark.elevation.trim() !== '';

const blank = (mark: IMarkDraft): boolean =>
  !written(mark) && (mark.at.trim() === '' || parseNumber(mark.at) === 0);

type Problem = readonly [string, string | undefined];

const markProblems = (marks: readonly IMarkDraft[], absolute: boolean): Problem[] => {
  const seen = new Set<number>();
  return marks
    .filter((mark) => !blank(mark))
    .flatMap((mark): Problem[] => {
      const at = metresToMm(mark.at);
      const repeated = at !== null && seen.has(at);
      if (at !== null) seen.add(at);
      return [
        [
          `${mark.key}.at`,
          distanceProblem(mark.at) ?? (repeated ? 'Здесь уже есть отметка' : undefined),
        ],
        [`${mark.key}.elevation`, elevationProblem(mark.elevation, absolute, true)],
      ];
    });
};

const slopeProblems = (row: ISlopeDraft): Problem[] => {
  const angle = parseNumber(row.angle);
  return [
    [`${row.key}.length`, sizeProblem(row.length, SIZE_MAX_MM, true)],
    [
      `${row.key}.width`,
      row.shape === 'rect' ? sizeProblem(row.width, SIZE_MAX_MM, true) : undefined,
    ],
    [`${row.key}.depth`, sizeProblem(row.depth, HEIGHT_MAX_MM, true)],
    [
      `${row.key}.angle`,
      angle !== null && angle >= 5 && angle <= 90 ? undefined : 'Угол от 5 до 90°',
    ],
    [`${row.key}.count`, countProblem(row.count, 10_000)],
  ];
};

const doorPlaceProblem = (raw: string): string | undefined => {
  const at = parseNumber(raw);
  if (at === null) return undefined;
  return at < 0 ? 'Расстояние не меньше 0' : distanceProblem(raw);
};

const kindProblems = (kind: PartKind, draft: IPartDraft): Problem[] => {
  switch (kind) {
    case 'slab':
      return [];
    case 'slope':
      return draft.rows.flatMap(slopeProblems);
    case 'step':
    case 'edge':
      return [['size', sizeProblem(draft.size, HEIGHT_MAX_MM, false)]];
    case 'shelf':
      return [['size', sizeProblem(draft.size, SIZE_MAX_MM, false)]];
    case 'wall':
      return [
        ['bottom', elevationProblem(draft.bottom, false, false)],
        ...(draft.location === 'facade'
          ? markProblems(draft.ground, true)
          : markProblems(draft.top, false)),
      ];
    case 'yard_wall':
      return [
        ...markProblems(draft.deck, false),
        ...markProblems(draft.ground, true),
        ...draft.doors.flatMap((door): Problem[] => [
          [`${door.key}.width`, sizeProblem(door.width, SIZE_MAX_MM, true)],
          [
            `${door.key}.count`,
            countProblem(door.count, 1000) ??
              (door.at.trim() !== '' && parseNumber(door.count) !== 1
                ? 'Место — у одной двери'
                : undefined),
          ],
          [`${door.key}.at`, doorPlaceProblem(door.at)],
        ]),
      ];
    case 'deck_step': {
      const flat = parseNumber(draft.heightStart) === 0 && parseNumber(draft.heightEnd) === 0;
      return [
        [
          'heightStart',
          sizeProblem(draft.heightStart, HEIGHT_MAX_MM, false, true) ??
            (flat ? 'Хотя бы одна высота должна быть больше 0' : undefined),
        ],
        ['heightEnd', sizeProblem(draft.heightEnd, HEIGHT_MAX_MM, false, true)],
      ];
    }
  }
};

const absentHere = (kind: PartKind, draft: IPartDraft): boolean =>
  draft.absent && canBeAbsent(kind);

export const partProblems = (kind: PartKind, draft: IPartDraft): PartProblems => {
  const all: readonly Problem[] = [
    ['name', draft.name.trim() === '' ? 'Введите название' : undefined],
    // Скрытые поля не проверяются: исправить их было бы негде.
    ...(absentHere(kind, draft)
      ? [['source', draft.source.trim() === '' ? ABSENT_SOURCE[kind] : undefined] as const]
      : kindProblems(kind, draft)),
  ];
  return Object.fromEntries(
    all.flatMap(([field, text]) => (text === undefined ? [] : [[field, text]])),
  );
};

const marksBody = (marks: readonly IMarkDraft[]): Mark[] =>
  marks.filter(written).map((mark) => ({
    at_mm: metresToMm(mark.at) ?? 0,
    elevation_mm: metresToMm(mark.elevation) ?? 0,
  }));

const paramsBody = (kind: PartKind, draft: IPartDraft): PartParams => {
  if (draft.absent && kind === 'wall') return { kind, location: draft.location, absent: true };
  if (draft.absent && kind === 'edge') return { kind, absent: true };
  switch (kind) {
    case 'slab':
      return { kind };
    case 'slope':
      return {
        kind,
        rows: draft.rows.map((row) => ({
          shape: row.shape,
          name: row.name.trim(),
          length_mm: parseNumber(row.length) ?? 0,
          width_mm: row.shape === 'rect' ? parseNumber(row.width) : null,
          size_at: row.sizeAt,
          depth_mm: parseNumber(row.depth) ?? 0,
          angle_deg: parseNumber(row.angle) ?? 0,
          count: parseNumber(row.count) ?? 0,
        })),
      };
    case 'step':
    case 'edge':
      return { kind, height_mm: parseNumber(draft.size) };
    case 'shelf':
      return { kind, width_mm: parseNumber(draft.size) };
    case 'wall':
      return {
        kind,
        location: draft.location,
        bottom_mm: metresToMm(draft.bottom),
        ...(draft.location === 'facade'
          ? { ground: marksBody(draft.ground) }
          : { top: marksBody(draft.top) }),
      };
    case 'yard_wall':
      return {
        kind,
        deck: marksBody(draft.deck),
        ground: marksBody(draft.ground),
        doors: draft.doors.map((door) => ({
          width_mm: parseNumber(door.width) ?? 0,
          count: parseNumber(door.count) ?? 0,
          at_mm: metresToMm(door.at),
        })),
      };
    case 'deck_step':
      return {
        kind,
        height_start_mm: parseNumber(draft.heightStart),
        height_end_mm: parseNumber(draft.heightEnd),
      };
  }
};

/**
 * Тело записи без отпечатка ведомости; `null` - черновик заполнен не до конца. `current` - участок из
 * показанной ведомости, а не каким его открыли: решение могли сменить, и правка его не откатывает.
 */
export const partBody = (
  kind: PartKind,
  draft: IPartDraft,
  drawn: IDrawn | null,
  current: Part | null,
): Omit<CadUndergroundPartWrite, 'seen_sha256'> | null => {
  if (Object.keys(partProblems(kind, draft)).length > 0) return null;
  if (kind !== 'slope' && drawn === null) return null;
  const absent = absentHere(kind, draft);
  return {
    name: draft.name.trim(),
    source_note: draft.source.trim(),
    assumption: draft.assumption && !absent,
    // Правка решения не снимает: число на экране сразу новое. «По проекту нет» - другое решение:
    // поставили или сняли отметку - участок принимают заново.
    decision: current && isAbsent(current) === absent ? current.decision : null,
    template_id: absent ? null : draft.templateId,
    sheet: kind === 'slope' ? (current?.sheet ?? null) : (drawn?.sheet ?? null),
    points: kind === 'slope' ? [] : (drawn?.points ?? []).map(([x, y]) => [x, y]),
    params: paramsBody(kind, draft),
  };
};

/**
 * Введённое в участок человеком: по нему видно, что участок изменили, пока открыта форма. Решение
 * форма сравнивает отдельно: его сохранение не заменяет.
 */
export const partStamp = (part: Part): string =>
  JSON.stringify([
    part.name,
    part.source_note,
    part.assumption,
    part.template_id,
    part.sheet,
    part.points,
    part.params,
  ]);
