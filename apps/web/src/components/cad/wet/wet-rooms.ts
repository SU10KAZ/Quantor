/**
 * Разбор ведомости мокрых помещений для экрана (ADR-0072): что проверить поштучно, что принять
 * пачкой и какой состав подходит. Правила повторяют сервер, он всё равно проверяет заново.
 * Чистая логика без DOM и сети.
 */

import type {
  CadWaterproofingTemplateRead,
  CadWetExplRead,
  CadWetRoomDecisionWrite,
  CadWetRoomRead,
  CadWetUnplacedRead,
} from '@quantor/api-client';

import { OWNERS, isWetClass, type RoomClass, type RoomOwner, type WetRoomClass } from './wet-texts';

/** Больше решений за один раз сервер не принимает. */
export const MAX_BATCH = 200;

/** Решения нет, и принять его пачкой нельзя: на помещение должен посмотреть человек. */
export const needsCheck = (room: CadWetRoomRead): boolean =>
  room.conflict ||
  room.previous !== null ||
  (room.decision === null &&
    (room.status === 'check' ||
      room.area_m2 === null ||
      room.upstand_length_m === null ||
      !isWetClass(room.room_class)));

const measurable = (room: CadWetRoomRead): boolean =>
  room.status === 'ok' &&
  !room.conflict &&
  room.previous === null &&
  room.area_m2 !== null &&
  room.upstand_length_m !== null;

/** «Принять все»: только помещения без замечаний, на которые решения ещё нет. */
export const batchToAccept = (rooms: readonly CadWetRoomRead[]): readonly CadWetRoomRead[] =>
  rooms.filter((room) => measurable(room) && room.decision === null);

/** «Задать состав»: приняты без состава (его завели позже, изменили или удалили). */
export const batchWithoutTemplate = (rooms: readonly CadWetRoomRead[]): readonly CadWetRoomRead[] =>
  rooms.filter(
    (room) => measurable(room) && room.decision === 'accepted' && room.template_id === null,
  );

export interface IWetGroup {
  readonly key: string;
  readonly roomClass: RoomClass;
  /** `null` - в названии и разделе экспликации не сказано, чьё помещение: называет человек. */
  readonly owner: RoomOwner | null;
  readonly rooms: readonly CadWetRoomRead[];
}

const CLASS_ORDER: readonly RoomClass[] = [
  'bathroom',
  'laundry',
  'cleaning',
  'washing',
  'kitchen',
  'disputed',
  'unknown',
  'other',
];

/**
 * Помещения, которые не надо проверять поштучно, по виду и владельцу: от этой пары зависит состав,
 * поэтому у группы он один.
 */
export const groupRooms = (rooms: readonly CadWetRoomRead[]): readonly IWetGroup[] => {
  const rest = rooms.filter((room) => !needsCheck(room));
  return CLASS_ORDER.flatMap((roomClass) =>
    [...OWNERS, null].flatMap((owner) => {
      const own = rest.filter((room) => room.room_class === roomClass && room.owner === owner);
      return own.length > 0
        ? [{ key: `${roomClass}:${owner ?? 'none'}`, roomClass, owner, rooms: own }]
        : [];
    }),
  );
};

export const fittingTemplates = (
  templates: readonly CadWaterproofingTemplateRead[],
  roomClass: WetRoomClass | null,
  owner: RoomOwner | null,
): readonly CadWaterproofingTemplateRead[] =>
  roomClass === null || owner === null
    ? []
    : templates.filter(
        (item) => item.room_classes.includes(roomClass) && item.owners.includes(owner),
      );

/** Выбор состава: `null` - без состава, `undefined` - подходящих несколько, выбирает человек. */
export type TemplateChoice = string | null | undefined;

export const defaultTemplate = (
  fitting: readonly CadWaterproofingTemplateRead[],
  preferred: string | null = null,
): TemplateChoice => {
  if (fitting.length === 0) return null;
  if (fitting.some((item) => item.id === preferred)) return preferred;
  return fitting.length === 1 ? fitting[0]?.id : undefined;
};

/** Вид, владелец и состав называются явно: без них сервер откажет или додумает прежние. */
export const acceptBody = (
  roomId: string,
  roomClass: WetRoomClass,
  owner: RoomOwner,
  templateId: string | null,
): CadWetRoomDecisionWrite => ({
  room_id: roomId,
  decision: 'accepted',
  room_class: roomClass,
  owner,
  template_id: templateId,
});

/** Марка без контура или помещение экспликации, которого на плане не нашли. */
type Pending = Pick<CadWetUnplacedRead | CadWetExplRead, 'unresolved' | 'decision'>;

/** Из-за чего лист неполон: обвести или не считать. */
export const openItems = <T extends Pending>(items: readonly T[]): readonly T[] =>
  items.filter((item) => item.unresolved);

/** Что человек решил не считать: это можно вернуть. */
export const skippedItems = <T extends Pending>(items: readonly T[]): readonly T[] =>
  items.filter((item) => item.decision === 'excluded');

/** Спорные марки без контура: в итог они не идут, поэтому обводить их не требуют. */
export const disputedMarks = (
  items: readonly CadWetUnplacedRead[],
): readonly CadWetUnplacedRead[] =>
  items.filter(
    (item) =>
      item.room_class === 'disputed' &&
      !item.unresolved &&
      item.covered_by === null &&
      item.decision === null,
  );

/** Спорные помещения экспликации, которых на плане не нашли: обводить их тоже не требуют. */
export const disputedExpl = (items: readonly CadWetExplRead[]): readonly CadWetExplRead[] =>
  items.filter(
    (item) =>
      item.room_class === 'disputed' && !item.unresolved && !item.covered && item.decision === null,
  );
