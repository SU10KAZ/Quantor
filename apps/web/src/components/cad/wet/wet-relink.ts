/**
 * Привязка ручной обводки к марке и прежнему контуру после пересчёта стен (ADR-0072). Их id живут
 * внутри одного расчёта, поэтому обводка помнит место на листе и находит то же самое заново.
 * Чистая логика без DOM и сети.
 */

import type { CadWetRoomRead, CadWetSheetRead, CadWetUnplacedRead } from '@quantor/api-client';

import { cadToNormalized, type ICadFrame, type IPageSize } from '@/lib/cad/frame';

import type { IWetSeed, WetLost } from './types';

/** Допуск места марки - как у сервера (`MARK_TOLERANCE_MM`). */
const PLACE_TOLERANCE_MM = 300;

/** Кадр и размер листа: сервер отдаёт точки в мм вида, а начало координат могло смениться. */
export interface IWetPage {
  readonly frame: ICadFrame;
  readonly size: IPageSize;
}

interface IPlace {
  readonly id: string;
  /** Номер и вид, выведенный из чертежа: решение человека их не меняет. */
  readonly identity: string;
  /** Место в долях листа. */
  readonly at: readonly [number, number];
}

/** К чему и по какому расчёту привязана обводка. */
export interface IWetAnchor {
  readonly wallsSha256: string;
  readonly mark: IPlace | null;
  readonly room: IPlace | null;
}

const markPlace = (item: CadWetUnplacedRead, { frame, size }: IWetPage): IPlace => ({
  id: item.id,
  identity: JSON.stringify([item.mark, item.room_class]),
  at: cadToNormalized(frame, size, ...item.mark_mm),
});

/** Место помещения - его марка. Её нет только у ручного контура, а вместо него не обводят. */
const roomPlace = (room: CadWetRoomRead, { frame, size }: IWetPage): IPlace | null =>
  room.mark_mm === null
    ? null
    : {
        id: room.id,
        identity: JSON.stringify([room.kind, room.mark, room.auto_class]),
        at: cadToNormalized(frame, size, ...room.mark_mm),
      };

export const anchorOf = (
  seed: IWetSeed,
  sheet: CadWetSheetRead,
  page: IWetPage | null,
): IWetAnchor => {
  const mark = sheet.unplaced.find((item) => item.id === seed.markId);
  const room = sheet.rooms.find((item) => item.id === seed.replaces);
  return {
    wallsSha256: sheet.walls_sha256,
    mark: mark && page ? markPlace(mark, page) : null,
    room: room && page ? roomPlace(room, page) : null,
  };
};

/** То же самое в свежей ведомости: тот же номер и вид, ближайшее по месту в пределах допуска. */
const find = (
  place: IPlace | null,
  candidates: readonly (IPlace | null)[],
  { frame, size }: IWetPage,
): string | null => {
  if (place === null) return null;
  const [best] = candidates
    .flatMap((item) => {
      if (item === null || item.identity !== place.identity) return [];
      const dx = (item.at[0] - place.at[0]) * size.width * frame.mmPerPt;
      const dy = (item.at[1] - place.at[1]) * size.height * frame.mmPerPt;
      const distance = Math.hypot(dx, dy);
      return distance <= PLACE_TOLERANCE_MM ? [{ id: item.id, distance }] : [];
    })
    .sort((first, second) => first.distance - second.distance);
  return best?.id ?? null;
};

/** Обводка с id из показанной ведомости; чего в ней больше нет - названо в `lost`. */
export const relinkSeed = (
  seed: IWetSeed,
  anchor: IWetAnchor,
  sheet: CadWetSheetRead | null,
  page: IWetPage | null,
): { readonly seed: IWetSeed; readonly lost: WetLost | null } => {
  if (sheet === null || sheet.walls_sha256 === anchor.wallsSha256) return { seed, lost: null };
  const markId = page
    ? find(
        anchor.mark,
        sheet.unplaced.map((item) => markPlace(item, page)),
        page,
      )
    : null;
  const replaces = page
    ? find(
        anchor.room,
        sheet.rooms.map((room) => roomPlace(room, page)),
        page,
      )
    : null;
  const lost =
    seed.markId !== null && markId === null
      ? 'mark'
      : seed.replaces !== null && replaces === null
        ? 'room'
        : null;
  return { seed: { ...seed, markId, replaces }, lost };
};
