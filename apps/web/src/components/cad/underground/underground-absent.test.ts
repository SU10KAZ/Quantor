import { describe, expect, it, vi } from 'vitest';

import type { Warning } from './types';
import { canAccept, isBlocking, reasonText, warningHint, warningText } from './underground-codes';
import { draftOf, emptyDraft, partBody, partProblems } from './underground-draft';
import { undergroundAbsent, undergroundPart, undergroundWall } from './underground-fixtures';
import { absentShapes, planPainter, sheetShapes } from './underground-shapes';

const plain = (text: string) => text.replace(/\s/g, ' ');
const SHEET = { revision_id: 'r1', page_index: 0 };
const LINE = {
  sheet: SHEET,
  points: [
    [0.1, 0.2],
    [0.3, 0.2],
  ] as [number, number][],
};

describe('«по проекту нет»: черновик', () => {
  it('правка имени не превращает отметку в обычную стену', () => {
    const part = undergroundAbsent({ decision: 'accepted' });
    const draft = { ...draftOf(part), name: 'Проезд' };
    expect(partBody('wall', draft, { sheet: SHEET, points: part.points }, part)).toMatchObject({
      name: 'Проезд',
      decision: 'accepted',
      params: { kind: 'wall', location: 'facade', absent: true },
    });
    const edge = undergroundAbsent({ kind: 'edge', params: { kind: 'edge', absent: true } });
    expect(partBody('edge', draftOf(edge), LINE, edge)?.params).toEqual({
      kind: 'edge',
      absent: true,
    });
  });

  it('отметки, высота, состав и «допущение» не отправляются, но в черновике остаются', () => {
    const wall = undergroundWall({ assumption: true, template_id: 't1' });
    const draft = { ...draftOf(wall), absent: true };
    expect(partBody('wall', draft, LINE, wall)).toMatchObject({
      assumption: false,
      template_id: null,
    });
    expect(partBody('wall', draft, LINE, wall)?.params).toEqual({
      kind: 'wall',
      location: 'facade',
      absent: true,
    });
    const back = partBody('wall', { ...draft, absent: false }, LINE, wall);
    expect(back).toMatchObject({ assumption: true, template_id: 't1', params: wall.params });
    expect(back?.params).not.toHaveProperty('absent');

    const edge = { ...emptyDraft('edge', 1, 't1'), source: 'Лист 7', size: '900', absent: true };
    expect(partBody('edge', edge, LINE, null)?.params).toEqual({ kind: 'edge', absent: true });
  });

  it('поставили или сняли отметку - участок принимают заново', () => {
    const wall = undergroundWall({ decision: 'accepted' });
    const drawn = { sheet: SHEET, points: wall.points };
    const absent = partBody('wall', { ...draftOf(wall), absent: true }, drawn, wall);
    expect(absent).toMatchObject({ decision: null, params: { absent: true } });
    expect(partBody('wall', draftOf(wall), drawn, wall)?.decision).toBe('accepted');

    const none = undergroundAbsent({ decision: 'accepted' });
    expect(partBody('wall', { ...draftOf(none), absent: false }, LINE, none)?.decision).toBeNull();
  });

  it('источник обязателен, ошибки скрытых полей не мешают', () => {
    const draft = { ...emptyDraft('wall', 1, null), bottom: 'мусор', absent: true };
    expect(partProblems('wall', draft)).toEqual({
      source: 'Лист или разрез, где видно, что стены нет',
    });
    expect(partBody('wall', draft, LINE, null)).toBeNull();
    expect(partProblems('wall', { ...draft, source: 'Разрез 1-1' })).toEqual({});
    expect(partProblems('edge', { ...draft, source: '' })).toEqual({
      source: 'Лист или разрез, где видно, что края нет',
    });
    // У остальных видов признака нет: сервер его не примет.
    const step = { ...emptyDraft('step', 1, null), absent: true };
    expect(partBody('step', step, LINE, null)?.params).toEqual({ kind: 'step', height_mm: null });
  });
});

describe('«по проекту нет»: тексты', () => {
  it('справка полноте не мешает, противоречие мешает', () => {
    const absent: Warning = { code: 'parts_absent', value_m: 8.5 };
    expect(plain(warningText(absent))).toBe('По проекту нет стен или краёв: 8,5 м');
    expect(isBlocking(absent)).toBe(false);
    const conflict: Warning = { code: 'absent_conflict', value_m: 3.2 };
    expect(plain(warningText(conflict))).toBe(
      'Отмечено «по проекту нет», но линия там проведена: 3,2 м. Оставьте одно',
    );
    expect(isBlocking(conflict)).toBe(true);
  });

  it('пропуск стен и краёв подсказывает второй выход, остальные - нет', () => {
    for (const code of ['walls_gap', 'edges_gap'] as const) {
      expect(warningHint({ code })).toContain('«Здесь по проекту нет»');
    }
    expect(warningHint({ code: 'slab_missing' })).toBeUndefined();
  });

  it('причины говорят о длине, а не о площади; принять можно', () => {
    const part = undergroundAbsent();
    expect(reasonText('calibration_changed', part, [])).toContain('проверьте длину');
    expect(reasonText('source_missing', part, [])).not.toContain('итог');
    expect(reasonText('calibration_changed', undergroundPart(), [])).toContain('площадь');
    expect(canAccept(part)).toBe(true);
  });
});

describe('«по проекту нет»: лист', () => {
  const COLORS = { accepted: 'green', unreviewed: 'blue', excluded: 'grey', hidden: 'transparent' };

  it('выбирается как все, рисуется пунктиром с подписью', () => {
    const parts = [undergroundWall(), undergroundAbsent()];
    expect(sheetShapes(parts, SHEET, null, null).map((shape) => shape.colorKey)).toEqual([
      'unreviewed',
      'hidden',
    ]);
    const { dashed, labels } = absentShapes(parts, SHEET, null);
    expect(dashed.map((shape) => [shape.id, shape.colorKey])).toEqual([['absent-1', 'unreviewed']]);
    expect(labels).toEqual([{ key: 'absent-absent-1', point: [0.3, 0.5], text: 'стены нет' }]);
    // Правят или чужой лист - рисовать нечего; снятое остаётся линией без подписи.
    expect(absentShapes(parts, SHEET, 'absent-1').dashed).toEqual([]);
    expect(absentShapes(parts, { ...SHEET, page_index: 4 }, null).dashed).toEqual([]);
    const excluded = absentShapes([undergroundAbsent({ decision: 'excluded' })], SHEET, null);
    expect([excluded.dashed[0]?.colorKey, excluded.labels]).toEqual(['excluded', []]);
  });

  it('слой рисует пунктир цветом решения и отдаёт полосу только со своей линией', () => {
    const strokes: { color: string; dash: number[]; width: number }[] = [];
    let dash: number[] = [];
    const context = {
      canvas: { width: 1000, height: 1000 },
      setLineDash: (next: number[]) => {
        dash = next;
      },
      stroke(this: { strokeStyle: string; lineWidth: number }) {
        strokes.push({ color: this.strokeStyle, dash, width: this.lineWidth });
      },
      strokeStyle: '',
      ...Object.fromEntries(
        'save restore scale setTransform rect clip clearRect beginPath closePath moveTo lineTo arc fill'
          .split(' ')
          .map((name) => [name, vi.fn()]),
      ),
    } as unknown as CanvasRenderingContext2D;
    const { dashed } = absentShapes([undergroundAbsent({ decision: 'accepted' })], SHEET, null);
    const painter = planPainter({ backdrop: [], dashed, activeId: null, colors: COLORS });
    const placement = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 } as const;
    painter.paint(context, placement, 1, null);
    // Толще контура плиты (2 px), на котором место лежит.
    expect(strokes).toEqual([{ color: 'green', dash: [10, 8], width: 5 }]);
    expect(painter.touches(placement, 1, [{ x: 290, y: 490, width: 20, height: 20 }])).toBe(true);
    expect(painter.touches(placement, 1, [{ x: 800, y: 800, width: 20, height: 20 }])).toBe(false);
  });
});
