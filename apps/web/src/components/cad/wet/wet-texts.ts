/**
 * Мокрые помещения во вкладке CAD (ADR-0072): подписи и форматы. Величины считает сервер, здесь их
 * только показывают; `null` - «не определено», а не ноль. Чистая логика без DOM и сети.
 */

import type {
  CadWaterproofingTemplateRead,
  CadWetExplRead,
  CadWetRoomRead,
  CadWetSheetRead,
  CadWetSumRead,
  CadWetUnplacedRead,
} from '@quantor/api-client';

import { formatNumber } from '@/lib/cad/view-format';

export type RoomClass = CadWetRoomRead['room_class'];
/** Виды, которые можно принять. */
export type WetRoomClass = Exclude<RoomClass, 'other' | 'unknown'>;
export type RoomOwner = NonNullable<CadWetRoomRead['owner']>;
export type Basis = CadWaterproofingTemplateRead['basis'];
/** Сторона ручного контура: завод на стены есть только у стены. */
export type SideKind = 'wall' | 'door' | 'open';

export const NOT_DEFINED = 'не определено';

export const WET_CLASSES: readonly WetRoomClass[] = [
  'bathroom',
  'laundry',
  'cleaning',
  'washing',
  'kitchen',
  'disputed',
];

export const CLASS_LABELS: Readonly<Record<RoomClass, string>> = {
  bathroom: 'Санузлы и душевые',
  laundry: 'Постирочные',
  cleaning: 'Уборочный инвентарь',
  washing: 'Моечные',
  kitchen: 'Кухонные зоны и ниши',
  disputed: 'Спорные (вне итога)',
  other: 'Не мокрые',
  unknown: 'Вид не определён',
};

export const OWNERS: readonly RoomOwner[] = ['apartment', 'tenant', 'mop'];

export const OWNER_LABELS: Readonly<Record<RoomOwner, string>> = {
  apartment: 'Квартиры',
  tenant: 'Арендаторы',
  mop: 'Общие (МОП)',
};

export const BASES: readonly Basis[] = ['requirement', 'assumption', 'owner'];

export const BASIS_LABELS: Readonly<Record<Basis, string>> = {
  requirement: 'По требованию проекта',
  assumption: 'По допущению',
  owner: 'По решению владельца',
};

export const SIDE_LABELS: Readonly<Record<SideKind, string>> = {
  wall: 'Стена',
  door: 'Дверь',
  open: 'Открыто',
};

export const isWetClass = (value: RoomClass): value is WetRoomClass =>
  value !== 'other' && value !== 'unknown';

export const formatArea = (value: number | null): string =>
  value === null ? NOT_DEFINED : formatNumber(value, 2, 'м²');

export const formatLength = (value: number | null): string =>
  value === null ? NOT_DEFINED : formatNumber(value, 2, 'м');

export const roomsCount = (count: number): string => {
  const tail = count % 100;
  const last = count % 10;
  if (tail < 11 || tail > 14) {
    if (last === 1) return `${count} помещение`;
    if (last >= 2 && last <= 4) return `${count} помещения`;
  }
  return `${count} помещений`;
};

/** Справка о помещениях квартир, которых на плане нет совсем: общая экспликация на листы. */
export const explAbsentText = (count: number): string => {
  const one = count % 10 === 1 && count % 100 !== 11;
  const which = one ? 'которого' : 'которых';
  const check = one ? 'оно есть на своём листе' : 'они есть на своих листах';
  return `В экспликации есть ещё ${roomsCount(count)}, ${which} нет на этом плане. Обычно это другие секции — проверьте, что ${check}.`;
};

type Named = Pick<CadWetRoomRead, 'mark' | 'name'> & { readonly kind?: CadWetRoomRead['kind'] };

/** Имя помещения для списка: марка и название с листа. */
export const roomLabel = (room: Named): string => {
  const parts = [room.mark, room.name].filter((part) => part !== '');
  if (room.kind === 'kitchen_zone' && room.name.trim().toLowerCase() !== 'кухонная зона') {
    parts.push('кухонная зона');
  }
  return parts.length > 0 ? parts.join(' · ') : 'Без марки';
};

/** Пол и завод суммы. Завод известен не у всех - целиком «не определено», а не часть. */
export const formatSum = (sum: CadWetSumRead): string => {
  const floor = `${roomsCount(sum.rooms)} · пол ${formatArea(sum.floor_m2)}`;
  return `${floor} + стены ${formatArea(sum.upstand_m2)}`;
};

export const STATUS_TEXTS: Readonly<Record<NonNullable<CadWetSheetRead['status']>, string>> = {
  ok: 'Помещения посчитаны',
  partial: 'Помещения посчитаны не полностью',
  missing: 'Не посчитано: пересчитайте конструкции листа',
  not_floor: 'Лист — не план этажа',
};

const UNPLACED_REASONS: Readonly<Record<string, string>> = {
  not_closed: 'Стены не замкнулись — обведите помещение.',
  two_marks: 'В одном контуре две марки — обведите помещение.',
  outside_view: 'Марка стоит вне плана.',
};

/** Незнакомый код движка - общий текст: код человеку ничего не скажет. */
export const unplacedText = (
  item: Pick<CadWetUnplacedRead, 'reason' | 'whole_kitchen'>,
): string => {
  // Кухня целиком в счёт не идёт: нужна только её зона у мойки и плиты.
  if (item.whole_kitchen) return 'Обведите на плане только кухонную зону.';
  return Object.hasOwn(UNPLACED_REASONS, item.reason)
    ? (UNPLACED_REASONS[item.reason] ?? '')
    : 'Контур не найден — обведите помещение.';
};

/** Что сделать с помещением экспликации, которого на плане не нашли. */
export const explText = (
  item: Pick<CadWetExplRead, 'mark' | 'room_class' | 'whole_kitchen'>,
): string => {
  const what = item.whole_kitchen ? 'на плане только кухонную зону' : 'помещение на плане';
  if (item.mark.trim() === '') {
    return `Обведите ${what}. После этого нажмите здесь «Не считать»: номера в экспликации нет.`;
  }
  // Вид зоны один, а нераспознанный называет человек: сервер сверяет его, только если он известен.
  const kept = item.whole_kitchen || item.room_class === 'unknown' ? '' : ' и вид';
  return `Обведите ${what}. Номер «${item.mark}»${kept} в форме оставьте как есть.`;
};

const reasonText = (code: string, room: CadWetRoomRead): string => {
  switch (code) {
    case 'area_mismatch':
      return room.expl_area_m2 === null
        ? 'Площадь не сходится с проектом: проверьте контур.'
        : `Площадь не сходится с проектом: ${formatArea(room.area_m2)}, в проекте ${formatArea(room.expl_area_m2)}.`;
    case 'area_unverified':
      // Зона - часть кухни: в экспликации её не бывает, площадь пишут в подписи на плане.
      return room.kind === 'kitchen_zone'
        ? 'Площадь сверить не с чем: в подписи зоны нет площади.'
        : 'Площадь сверить не с чем: в экспликации помещения нет.';
    case 'no_opening':
      return 'Не найдено ни одной двери: проверьте, длина завода может быть завышена.';
    case 'two_marks':
      return 'В контуре две марки: проверьте границы.';
    case 'wall_cut':
      return 'Из пола вычтен короб или выступ у стены, в проекте он, похоже, не вычтен: проверьте площадь.';
    case 'gap_unknown':
      // Код приходит и без проёма в списке: окно или дверь, у которой не нашлось места в стене.
      return 'Проверьте проёмы по чертежу.';
    case 'mark_duplicate':
      return 'Такая марка есть у нескольких помещений.';
    case 'open_edge_assumed':
      return 'Граница без стены проведена по допущению: проверьте её.';
    default:
      return 'Проверьте контур помещения.';
  }
};

/** Что изменилось с прежнего решения: было -> стало, как это видно на экране. */
const previousText = (
  room: CadWetRoomRead,
  previous: NonNullable<CadWetRoomRead['previous']>,
): string => {
  const ownerText = (owner: RoomOwner | null) =>
    owner === null ? NOT_DEFINED : OWNER_LABELS[owner].toLowerCase();
  const pairs: readonly (readonly [string, string, string])[] = [
    [
      'вид',
      CLASS_LABELS[previous.room_class].toLowerCase(),
      CLASS_LABELS[room.room_class].toLowerCase(),
    ],
    ['чьё', ownerText(previous.owner), ownerText(room.owner)],
    ['пол', formatArea(previous.area_m2), formatArea(room.area_m2)],
    ['длина завода', formatLength(previous.upstand_length_m), formatLength(room.upstand_length_m)],
  ];
  const changes = pairs
    .filter(([, before, now]) => before !== now)
    .map(([title, before, now]) => `${title}: было ${before}, стало ${now}`);
  // Замечание без причины сервер хранит кодом `check`.
  const doubts = room.reasons.length > 0 ? room.reasons : room.status === 'check' ? ['check'] : [];
  if (doubts.some((code) => !previous.reasons.includes(code))) {
    changes.push('появилось новое замечание');
  }
  const decision = previous.decision === 'accepted' ? 'принято' : 'исключено';
  return `Было ${decision}, но изменилось — ${changes.join('; ') || 'проверьте заново'}.`;
};

/** Что проверить в помещении: замечания движка и состояние решения. Пусто - вопросов нет. */
export const roomProblems = (
  room: CadWetRoomRead,
  { rooms, warnings }: Pick<CadWetSheetRead, 'rooms' | 'warnings'>,
): readonly string[] => {
  const problems: string[] = [];
  if (room.overlaps_views.length > 0) {
    problems.push(
      `Уже принято на другом виде листа (вид ${room.overlaps_views.join(', ')}). Оставьте одно.`,
    );
  }
  if (room.overlaps_with.length > 0) {
    const others = room.overlaps_with.map((id) => {
      const other = rooms.find((item) => item.id === id);
      return other ? roomLabel(other) : 'другое помещение';
    });
    problems.push(`Место посчитано дважды: ещё ${others.join('; ')}. Оставьте одно.`);
  } else if (room.conflict && room.overlaps_views.length === 0) {
    problems.push('На помещение пришлось два решения: выберите заново.');
  }
  if (room.previous !== null) problems.push(previousText(room, room.previous));
  problems.push(...room.reasons.map((code) => reasonText(code, room)));
  if (room.status === 'check' && room.reasons.length === 0) {
    problems.push(reasonText('', room));
  }
  if (room.area_m2 === null) {
    problems.push('Площадь не определена: масштаб листа не подтверждён.');
  } else if (room.upstand_length_m === null) {
    problems.push(
      'Проёмы длиннее стен: длину завода не посчитать. Исключите помещение и обведите его вручную.',
    );
  }
  if (room.decision === null && room.room_class === 'unknown') {
    problems.push('Выберите вид помещения.');
  }
  if (room.decision === null && room.room_class === 'other') {
    problems.push(
      warnings.some(
        ({ code, room_ids }) => code === 'kitchen_zone_missing' && room_ids.includes(room.id),
      )
        ? 'Кухонная зона не найдена: обведите её на плане.'
        : 'По названию помещение не мокрое: исключите его или выберите вид.',
    );
  }
  return [...new Set(problems)];
};

type WetWarning = CadWetSheetRead['warnings'][number];

/**
 * Предупреждения, о которых экран говорит в другом месте: состояние расчёта - сверху, потерянные
 * решения - строкой с кнопкой, остальное - у самих помещений, марок и сумм.
 */
const SHOWN_ELSEWHERE: ReadonlySet<string> = new Set<WetWarning['code']>([
  'rooms_not_computed',
  'decision_lost',
  'decision_conflict',
  'rooms_overlap',
  'decision_outdated',
  'unreviewed',
  'class_unknown',
  'no_template',
  'marks_unplaced',
  'expl_unplaced',
  'kitchen_zone_missing',
  'upstand_undefined',
]);

const WARNING_TEXTS: Readonly<Record<string, string>> = {
  engine_skipped:
    'Чертёж слишком плотный: движок пропустил часть проверок, сверьте помещения с планом.',
  frame_missing:
    'Масштаб листа не подтверждён: какие помещения уже приняты, сейчас не видно, принимать нельзя.',
  template_mismatch:
    'Состав изменили, и части помещений он больше не подходит: задайте состав заново.',
};

/** Предупреждения отдельными строками. Новый код сервера не прячется: у него общий текст. */
export const warningTexts = (
  sheet: Pick<CadWetSheetRead, 'rooms' | 'warnings'>,
): readonly string[] => {
  const texts = sheet.warnings
    .filter(({ code }) => !SHOWN_ELSEWHERE.has(code))
    .map(({ code, room_ids }) => {
      const text =
        (Object.hasOwn(WARNING_TEXTS, code) ? WARNING_TEXTS[code] : undefined) ??
        'Есть замечание к листу: проверьте помещения.';
      const names = room_ids.flatMap((id) => {
        const room = sheet.rooms.find((item) => item.id === id);
        return room ? [roomLabel(room)] : [];
      });
      return names.length > 0 ? `${text} ${names.join('; ')}.` : text;
    });
  return [...new Set(texts)];
};
