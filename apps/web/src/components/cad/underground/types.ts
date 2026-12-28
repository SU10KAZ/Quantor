import type {
  CadUndergroundJoint,
  CadUndergroundPartRead,
  CadUndergroundPartWrite,
  CadUndergroundRead,
  CadUndergroundWarningRead,
} from '@quantor/api-client';

export type Ledger = CadUndergroundRead;
export type Part = CadUndergroundPartRead;
export type PartKind = Part['kind'];
export type PartReason = Part['reasons'][number];
export type PartParams = CadUndergroundPartWrite['params'];
export type WallLocation = Extract<PartParams, { kind: 'wall' }>['location'];
export type Decision = NonNullable<Part['decision']>;
export type Warning = CadUndergroundWarningRead;
export type Joint = CadUndergroundJoint;
export type JointMode = Joint['mode'];

/** Точка в долях листа от левого верхнего угла. */
export type Point = [number, number];
/** Лист: ревизия документа и страница PDF с 0. */
export type SheetRef = NonNullable<Part['sheet']>;

/** Проведённое на листе; у новой части до обводки его нет. */
export interface IDrawn {
  readonly sheet: SheetRef;
  readonly points: readonly Point[];
}

/** Что просят провести на листе. Пока просьба открыта, щелчки по листу ставят точки. */
export interface IPlanRequest {
  readonly mode: 'polygon' | 'polyline' | 'line' | 'count';
  /** Что делать: строка над листом. */
  readonly hint: string;
  /** Только на этом листе; `null` - на любом, лист выбирает человек. */
  readonly sheet: SheetRef | null;
  readonly onDone: (drawn: IDrawn) => void;
}

/** Действия с участками; `pending` - идёт запись, следующая ждёт её ответа. */
export interface IPartActions {
  readonly canWrite: boolean;
  readonly pending: boolean;
  /** Открыта форма: править и удалять другое пока нельзя. */
  readonly locked: boolean;
  readonly onDecide: (ids: readonly string[], decision: Decision | null) => void;
  readonly onEdit: (part: Part) => void;
  readonly onDelete: (part: Part) => void;
  readonly onAdd: (kind: PartKind) => void;
}

/** Виды, у которых бывает «по проекту здесь нет»: только их ведут по контуру плиты. */
export const canBeAbsent = (kind: PartKind): kind is 'wall' | 'edge' =>
  kind === 'wall' || kind === 'edge';

/** «По проекту здесь нет»: у места есть длина, а площади, отметок и состава нет. */
export const isAbsent = ({ params }: Pick<Part, 'params'>): boolean =>
  (params.kind === 'wall' || params.kind === 'edge') && params.absent === true;

export const sameSheet = (first: SheetRef | null, second: SheetRef | null): boolean =>
  first !== null &&
  second !== null &&
  first.revision_id === second.revision_id &&
  first.page_index === second.page_index;
