import { describe, expect, it } from 'vitest';

import type { Warning } from './types';
import { canAccept, isBlocking, reasonText, warningText } from './underground-codes';
import { draftOf, emptyDraft, partBody, partProblems, partStamp } from './underground-draft';
import { undergroundPart, undergroundWall } from './underground-fixtures';
import { elevationField, metresToMm, parseNumber } from './underground-numbers';
import { jointShapes, sheetShapes } from './underground-shapes';
import { formatArea, formatElevation } from './underground-texts';

const plain = (text: string) => text.replace(/\s/g, ' ');
const SHEET = { revision_id: 'r1', page_index: 0 };
const LINE = {
  sheet: SHEET,
  points: [
    [0.1, 0.2],
    [0.3, 0.2],
  ] as [number, number][],
};

describe('числа', () => {
  it('отметка в метрах со знаком: любой минус, запятая, пробелы', () => {
    expect(metresToMm('−1,500')).toBe(-1500);
    expect(metresToMm(' - 7.2 ')).toBe(-7200);
    expect(metresToMm('–0,15')).toBe(-150);
    expect(metresToMm('158,400')).toBe(158400);
    expect(metresToMm('±0,000')).toBe(0);
  });

  it('пустое поле - не ноль, мусор - не число', () => {
    expect(parseNumber('')).toBeNull();
    expect(parseNumber('1,2,3')).toBeNaN();
  });

  it('отметка в поле читается обратно без потерь', () => {
    for (const mm of [-1500, 0, 3200, 158400, -7225, 0.5]) {
      expect(metresToMm(elevationField(mm, false))).toBe(mm);
    }
    expect(formatElevation(-1500)).toBe('−1,500');
    expect(formatElevation(3200)).toBe('+3,200');
    expect(formatElevation(0)).toBe('0,000');
  });
});

describe('черновик участка', () => {
  it('правка без изменений собирает те же данные и сохраняет решение', () => {
    const wall = undergroundWall({ decision: 'accepted' });
    const drawn = { sheet: SHEET, points: wall.points };
    const body = partBody('wall', draftOf(wall), drawn, wall);
    expect(body).toMatchObject({
      name: wall.name,
      decision: 'accepted',
      points: wall.points,
      params: wall.params,
    });
  });

  it('стена под двором отправляет отметки верха, а не земли', () => {
    const empty = emptyDraft('wall', 1, null);
    const [mark] = empty.top;
    const draft = {
      ...empty,
      location: 'yard' as const,
      top: [{ key: mark?.key ?? 0, at: '0', elevation: '−1,5' }],
    };
    expect(partBody('wall', draft, LINE, null)?.params).toEqual({
      kind: 'wall',
      location: 'yard',
      bottom_mm: null,
      top: [{ at_mm: 0, elevation_mm: -1500 }],
    });
  });

  it('пустая строка отметок в запрос не идёт, недописанная - ошибка', () => {
    const empty = emptyDraft('wall', 1, null);
    expect(partBody('wall', empty, LINE, null)?.params).toMatchObject({ ground: [] });
    const half = { ...empty, ground: [{ key: 900, at: '5', elevation: '' }] };
    expect(partProblems('wall', half)).toEqual({ '900.elevation': 'Введите отметку' });
    expect(partBody('wall', half, LINE, null)).toBeNull();
  });

  it('дверь с местом уходит в мм, место бывает только у одной', () => {
    const [row] = emptyDraft('slope', 1, null).rows;
    const door = { key: row?.key ?? 0, width: '900', count: '1', at: '12,5' };
    const draft = { ...emptyDraft('yard_wall', 1, null), doors: [door] };
    expect(partBody('yard_wall', draft, LINE, null)?.params).toMatchObject({
      doors: [{ width_mm: 900, count: 1, at_mm: 12500 }],
    });
    const two = { ...draft, doors: [{ ...door, count: '2' }] };
    expect(Object.values(partProblems('yard_wall', two))).toEqual(['Место — у одной двери']);
  });

  it('без размера сохранить можно: высота уйдёт пустой, а не нулём', () => {
    const body = partBody('edge', emptyDraft('edge', 1, null), LINE, null);
    expect(body?.params).toEqual({ kind: 'edge', height_mm: null });
  });

  it('без обводки участок не собирается, скосам она не нужна', () => {
    expect(partBody('slab', emptyDraft('slab', 1, null), null, null)).toBeNull();
    const slopes = emptyDraft('slope', 1, null);
    const rows = slopes.rows.map((row) => ({
      ...row,
      length: '2000',
      width: '1500',
      depth: '800',
      angle: '45',
    }));
    expect(partBody('slope', { ...slopes, rows }, null, null)).toMatchObject({
      sheet: null,
      points: [],
      params: {
        rows: [{ length_mm: 2000, width_mm: 1500, depth_mm: 800, angle_deg: 45, count: 1 }],
      },
    });
  });

  it('отпечаток участка меняют введённые данные, а не решение', () => {
    const part = undergroundPart();
    expect(partStamp({ ...part, decision: 'accepted' })).toBe(partStamp(part));
    expect(partStamp({ ...part, name: 'Другая' })).not.toBe(partStamp(part));
  });
});

describe('причины и предупреждения', () => {
  const part = undergroundPart();

  it('незнакомый код - общая фраза, а не код и не падение', () => {
    for (const code of ['brand_new', 'toString', '__proto__']) {
      expect(reasonText(code, part, [])).toBe(
        'Площадь под вопросом: проверьте размеры и обводку участка.',
      );
      const warning = { code } as unknown as Warning;
      expect(warningText(warning)).toBe('Проверьте введённые данные');
      expect(isBlocking(warning)).toBe(false);
    }
  });

  it('несвязанные листы: почему участок не в итоге и что сделать', () => {
    const text = reasonText('sheets_not_joined', part, []);
    for (const piece of ['не в итоге', 'дважды', 'стык', 'масштаб', 'разные места']) {
      expect(text).toContain(piece);
    }
  });

  it('наложение называет соседа по имени', () => {
    const other = undergroundPart({ id: 'slab-2', name: 'Плита 2' });
    expect(reasonText('parts_overlap', { ...part, overlaps_with: ['slab-2'] }, [other])).toContain(
      '«Плита 2»',
    );
  });

  it('пропуск без длины - «не определено», а не 0', () => {
    expect(warningText({ code: 'walls_gap' })).toContain('не определено');
    expect(plain(warningText({ code: 'walls_gap', value_m: 12.5 }))).toContain('12,5 м');
    expect(formatArea(null)).toBe('не определено');
  });

  it('коды после ревью сервера: свои тексты и величины', () => {
    expect(reasonText('door_place_missing', part, [])).toContain('место каждой двери');
    const lost: Warning = { code: 'joint_cut_lost', value_m: 12.5, value_m2: null };
    expect(plain(warningText(lost))).toBe(
      'За стыком участок не продолжен на соседнем листе: 12,5 м',
    );
    for (const code of ['joint_cut_lost', 'joint_short', 'sheets_not_linked'] as const) {
      expect(isBlocking({ code })).toBe(true);
    }
    for (const code of ['joint_turned', 'slabs_overlap_slightly', 'slope_overlaps_kept'] as const) {
      expect(isBlocking({ code })).toBe(false);
    }
  });

  it('принять нельзя без площади и с причиной; новый масштаб подтверждает само принятие', () => {
    expect(canAccept({ area_m2: null, reasons: [] })).toBe(false);
    expect(canAccept({ area_m2: 5, reasons: ['parts_overlap'] })).toBe(false);
    expect(canAccept({ area_m2: 5, reasons: ['calibration_changed'] })).toBe(true);
  });
});

describe('фигуры листа', () => {
  it('правят участок - вместо сохранённого черновик; чужой лист не рисуется', () => {
    const slab = undergroundPart();
    const wall = undergroundWall();
    const far = undergroundWall({ id: 'far', sheet: { revision_id: 'r1', page_index: 3 } });
    const shapes = sheetShapes([wall, far, slab], SHEET, 'wall-1', { drawn: LINE, closed: false });
    expect(shapes.map((shape) => shape.id)).toEqual(['slab-1', 'draft']);
  });

  it('недособранный стык рисует то, что уже отмечено', () => {
    const first = { ...SHEET, line: LINE.points as [[number, number], [number, number]] };
    const { shapes, labels } = jointShapes([{ first, second: null, keep: [0.2, 0.4] }], SHEET);
    expect(shapes).toHaveLength(1);
    expect(labels.map((label) => label.text)).toEqual(['1', '2', 'считаем']);
  });
});
