import { describe, expect, it } from 'vitest';

import { cadToNormalized } from '@/lib/cad/frame';

import { wetMark, wetRoom, wetSheet, wetTemplate } from './wet-fixtures';
import {
  buildWetShapes,
  contourPickIndex,
  createWetPainter,
  upstandSegments,
  wetPickIndex,
} from './wet-painter';
import {
  batchToAccept,
  batchWithoutTemplate,
  defaultTemplate,
  fittingTemplates,
  groupRooms,
  needsCheck,
} from './wet-rooms';
import {
  draftFromTemplate,
  emptyTemplateDraft,
  templateBody,
  templateProblems,
} from './wet-template';
import { formatArea, formatSum, roomProblems, unplacedText, warningTexts } from './wet-texts';

const plain = (text: string) => text.replace(/\s/g, ' ');

describe('разбор ведомости', () => {
  it('пачкой принимается только ok без решения, конфликта и прежнего решения', () => {
    const rooms = [
      wetRoom(),
      wetRoom({ id: 'check', status: 'check', reasons: ['area_mismatch'] }),
      wetRoom({ id: 'conflict', conflict: true }),
      wetRoom({ id: 'accepted', decision: 'accepted', template_id: 't1' }),
      wetRoom({ id: 'excluded', decision: 'excluded' }),
      wetRoom({ id: 'no-length', upstand_length_m: null }),
      wetRoom({
        id: 'stale',
        previous: {
          decision: 'accepted',
          room_class: 'bathroom',
          owner: 'apartment',
          template_id: 't1',
          reasons: [],
          area_m2: 3,
          upstand_length_m: 6,
        },
      }),
    ];
    expect(batchToAccept(rooms).map(({ id }) => id)).toEqual(['r1']);
    expect(rooms.filter(needsCheck).map(({ id }) => id)).toEqual([
      'check',
      'conflict',
      'no-length',
      'stale',
    ]);
  });

  it('группы - по виду и владельцу; неизвестный владелец отдельно', () => {
    const groups = groupRooms([
      wetRoom({ id: 'a', room_class: 'laundry', owner: 'mop' }),
      wetRoom({ id: 'b' }),
      wetRoom({ id: 'c', owner: null }),
      wetRoom({ id: 'd', status: 'check' }),
    ]);
    expect(groups.map(({ key }) => key)).toEqual([
      'bathroom:apartment',
      'bathroom:none',
      'laundry:mop',
    ]);
  });

  it('состав: подходит виду и владельцу; из нескольких выбирает человек', () => {
    const second = wetTemplate({ id: 't2', name: 'Рулонная' });
    const tenant = wetTemplate({ id: 't3', owners: ['tenant'] });
    const fitting = fittingTemplates([wetTemplate(), second, tenant], 'bathroom', 'apartment');
    expect(fitting.map(({ id }) => id)).toEqual(['t1', 't2']);
    expect(defaultTemplate([])).toBeNull();
    expect(defaultTemplate([wetTemplate()])).toBe('t1');
    expect(defaultTemplate(fitting)).toBeUndefined();
    expect(defaultTemplate(fitting, 't2')).toBe('t2');
    expect(fittingTemplates([wetTemplate()], 'bathroom', null)).toEqual([]);
  });

  it('принятые без состава получают его пачкой, исключённые - нет', () => {
    const rooms = [
      wetRoom({ id: 'a', decision: 'accepted' }),
      wetRoom({ id: 'b', decision: 'excluded' }),
    ];
    expect(batchWithoutTemplate(rooms).map(({ id }) => id)).toEqual(['a']);
  });
});

describe('тексты', () => {
  it('неизвестное - «не определено», а не ноль', () => {
    expect(formatArea(null)).toBe('не определено');
    expect(plain(formatSum({ rooms: 2, floor_m2: 7.5, upstand_m2: null, total_m2: null }))).toBe(
      '2 помещения · пол 7,5 м² + стены не определено',
    );
  });

  it('«проверьте проёмы» - и без проёма в списке', () => {
    const room = wetRoom({ status: 'check', reasons: ['gap_unknown'], openings: [] });
    expect(roomProblems(room, wetSheet({ rooms: [room] }))).toEqual([
      'Проверьте проёмы по чертежу.',
    ]);
  });

  it.each([
    ['room', 'в экспликации помещения нет'],
    ['kitchen_zone', 'в подписи зоны нет площади'],
  ] as const)('площадь сверить не с чем, %s: сказано, где её нет', (kind, where) => {
    const room = wetRoom({ kind, status: 'check', reasons: ['area_unverified'] });
    expect(needsCheck(room)).toBe(true);
    expect(roomProblems(room, wetSheet({ rooms: [room] }))).toEqual([
      `Площадь сверить не с чем: ${where}.`,
    ]);
  });

  it('ни одной двери и пропущенные проверки движка - своими словами', () => {
    const room = wetRoom({ status: 'check', reasons: ['no_opening'], openings: [] });
    const sheet = wetSheet({ rooms: [room], warnings: [{ code: 'engine_skipped', room_ids: [] }] });
    expect(roomProblems(room, sheet)).toEqual([
      'Не найдено ни одной двери: проверьте, длина завода может быть завышена.',
    ]);
    expect(warningTexts(sheet)).toEqual([
      'Чертёж слишком плотный: движок пропустил часть проверок, сверьте помещения с планом.',
    ]);
  });

  it('устаревшее решение: что изменилось, словами', () => {
    const previous = {
      decision: 'accepted',
      room_class: 'bathroom',
      owner: 'apartment',
      template_id: null,
      reasons: ['area_mismatch'],
      area_m2: 3.6,
      upstand_length_m: 7.2,
    } as const;
    const text = (patch: Parameters<typeof wetRoom>[0]) => {
      const room = wetRoom({ previous: { ...previous, reasons: [...previous.reasons] }, ...patch });
      return plain(roomProblems(room, wetSheet({ rooms: [room] }))[0] ?? '');
    };
    expect(text({})).toBe('Было принято, но изменилось — пол: было 3,6 м², стало 4 м².');
    expect(text({ area_m2: 3.6, status: 'check', reasons: ['gap_unknown'] })).toBe(
      'Было принято, но изменилось — появилось новое замечание.',
    );
    // Прежнее замечание человек уже видел.
    expect(text({ status: 'check', reasons: ['area_mismatch'] })).not.toContain('новое замечание');
  });

  it('незнакомые коды сервера показаны общим текстом, без самого кода', () => {
    const room = wetRoom({ status: 'check', reasons: ['brand_new'] });
    expect(roomProblems(room, wetSheet({ rooms: [room] }))).toEqual([
      'Проверьте контур помещения.',
    ]);
    expect(unplacedText({ reason: 'constructor', whole_kitchen: false })).toBe(
      'Контур не найден — обведите помещение.',
    );
    const texts = warningTexts(
      wetSheet({ warnings: [{ code: 'toString' as 'frame_missing', room_ids: ['r1', 'нет'] }] }),
    );
    expect(texts).toEqual(['Есть замечание к листу: проверьте помещения. 101 · С/у.']);
  });
});

describe('черновик состава', () => {
  it('чисел-заготовок нет, пустой черновик не отправить', () => {
    const draft = emptyTemplateDraft(['bathroom'], ['mop']);
    expect([draft.coats, draft.thickness, draft.upstand, draft.basis]).toEqual(['', '', '', null]);
    expect(Object.keys(templateProblems(draft)).sort()).toEqual([
      'basis',
      'coats',
      'material',
      'name',
      'upstand',
      'work',
    ]);
    expect(templateBody(draft)).toBeNull();
  });

  it('ноль завода и пустая толщина допустимы, 1501 мм и дробное число слоёв - нет', () => {
    const draft = { ...draftFromTemplate(wetTemplate()), upstand: '0', thickness: '' };
    expect(templateBody(draft)).toMatchObject({ upstand_mm: 0, thickness_mm: null, coats: 2 });
    expect(templateBody({ ...draft, upstand: '1501' })).toBeNull();
    expect(templateBody({ ...draft, coats: '1,5' })).toBeNull();
    expect(templateBody({ ...draft, thickness: 'три' })).toBeNull();
  });
});

const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };
const at = (x: number, y: number) => {
  const [nx, ny] = cadToNormalized(FRAME, PAGE, x, y);
  return { x: nx, y: ny };
};

describe('слой на плане', () => {
  it('завод прерывается у двери, соседние стороны целы', () => {
    const { shell, openings } = wetRoom();
    const segments = upstandSegments(
      shell,
      openings.map(({ line }) => line),
    );
    expect(segments).toEqual([
      [
        [0, 0],
        [600, 0],
      ],
      [
        [1400, 0],
        [2000, 0],
      ],
      [
        [2000, 0],
        [2000, 2000],
      ],
      [
        [2000, 2000],
        [0, 2000],
      ],
      [
        [0, 2000],
        [0, 0],
      ],
    ]);
  });

  it('щелчок: зона внутри кухни раньше неё, марка раньше помещения', () => {
    const zone = wetRoom({
      id: 'zone',
      kind: 'kitchen_zone',
      shell: [
        [0, 0],
        [600, 0],
        [600, 600],
        [0, 600],
      ],
    });
    const mark = wetMark({ mark_mm: [1500, 1500] });
    const { shapes, marks } = buildWetShapes(
      wetSheet({
        rooms: [wetRoom(), zone],
        unplaced: [mark, wetMark({ id: 'mark-002', covered_by: 'r1', unresolved: false })],
      }),
      FRAME,
      PAGE,
    );
    const index = wetPickIndex(shapes, marks);
    expect(marks).toHaveLength(1);
    expect(index.hit(at(300, 300), 0.001)).toBe('zone');
    expect(index.hit(at(1000, 500), 0.001)).toBe('r1');
    expect(index.hit(at(1500, 1500), 0.001)).toBe('mark-001');
    expect(index.hit(at(4000, 4000), 0.001)).toBeNull();
  });

  it('щелчок по стороне обведённого контура называет её номер', () => {
    const index = contourPickIndex({
      points: [
        [0.1, 0.1],
        [0.5, 0.1],
        [0.5, 0.5],
        [0.1, 0.5],
      ],
      sides: ['wall', 'wall', 'wall', 'wall'],
    });
    expect(index.hit({ x: 0.3, y: 0.1 }, 0.01)).toBe('0');
    expect(index.hit({ x: 0.1, y: 0.3 }, 0.01)).toBe('3');
    expect(index.hit({ x: 0.3, y: 0.3 }, 0.01)).toBeNull();
  });

  it('полоса вне помещений слой не трогает', () => {
    const { shapes, marks } = buildWetShapes(wetSheet(), FRAME, PAGE);
    const color = 'CanvasText';
    const painter = createWetPainter(
      {
        shapes,
        marks,
        contour: null,
        activeId: null,
        colors: {
          accepted: color,
          excluded: color,
          unreviewed: color,
          check: color,
          accent: color,
          gap: color,
          badge: color,
        },
      },
      { clear: true },
    );
    const placement = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 } as const;
    const near = at(1000, 1000);
    const strip = (x: number, y: number) => [{ x: x - 5, y: y - 5, width: 10, height: 10 }];
    expect(painter.touches(placement, 1, strip(near.x * 1000, near.y * 1000))).toBe(true);
    expect(painter.touches(placement, 1, strip(990, 990))).toBe(false);
  });
});
