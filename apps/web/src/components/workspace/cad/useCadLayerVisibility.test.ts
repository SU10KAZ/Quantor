import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  layerVisibilityKey,
  legacyLayerVisibilityKey,
  useCadLayerVisibility,
} from './useCadLayerVisibility';

const NAMES = ['01_КЛАДКА', '02_МОНОЛИТ', '04_ОСИ'] as const;
const KEY = layerVisibilityKey('rev-1', 3);

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('видимость слоёв листа', () => {
  it('по умолчанию ничего не скрыто', () => {
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect(result.current.hiddenLayers.size).toBe(0);
    expect(result.current.hiddenCategories.size).toBe(0);
  });

  it('слой скрывается по имени, категория - вместе с ним; выбор пишется в хранилище', () => {
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    act(() => result.current.toggleLayer(0));
    expect([...result.current.hiddenLayers]).toEqual([0]);
    expect([...result.current.hiddenCategories]).toEqual(['masonry']);
    expect(JSON.parse(window.localStorage.getItem(KEY) ?? '{}')).toEqual({
      layers: ['01_КЛАДКА'],
      extra: [],
    });
    act(() => result.current.toggleLayer(0));
    expect(result.current.hiddenLayers.size).toBe(0);
  });

  it('«Плита» хранится вместе со слоями', () => {
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    act(() => result.current.setExtraHidden('slab', true));
    act(() => result.current.setLayersHidden([2], true));
    expect([...result.current.hiddenCategories]).toEqual(['slab']);
    expect(JSON.parse(window.localStorage.getItem(KEY) ?? '{}')).toEqual({
      layers: ['04_ОСИ'],
      extra: ['slab'],
    });
  });

  it('восстанавливается из хранилища и не зависит от порядка слоёв вида', () => {
    window.localStorage.setItem(KEY, JSON.stringify({ layers: ['01_КЛАДКА'], extra: ['slab'] }));
    const reordered = ['04_ОСИ', '01_КЛАДКА'];
    const { result } = renderHook(() => useCadLayerVisibility(KEY, reordered));
    expect([...result.current.hiddenLayers]).toEqual([1]);
    expect([...result.current.hiddenCategories].sort()).toEqual(['masonry', 'slab']);
  });

  it('миграция: прежнее скрытие слоя 02_МОНОЛИТ скрывает обе монолитные строки', () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ layers: ['02_МОНОЛИТ', '04_ОСИ'], extra: ['slab'] }),
    );
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect([...result.current.hiddenLayers]).toEqual([2]);
    expect([...result.current.hiddenCategories].sort()).toEqual([
      'monolith_column',
      'monolith_vertical',
      'slab',
    ]);
    expect(result.current.categories.monolithVertical).toBe(false);
    expect(result.current.categories.monolithColumn).toBe(false);
  });

  it('монолитные строки переключаются по одной и хранятся в extra', () => {
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    act(() => result.current.categories.onChange('monolith_column', false));
    expect([...result.current.hiddenCategories]).toEqual(['monolith_column']);
    expect(result.current.categories.monolithVertical).toBe(true);
    expect(JSON.parse(window.localStorage.getItem(KEY) ?? '{}')).toEqual({
      layers: [],
      extra: ['monolith_column'],
    });
  });

  describe('«Контуры» - всё разом', () => {
    const hiddenNow = (value: ReturnType<typeof useCadLayerVisibility>) => ({
      layers: [...value.hiddenLayers].sort(),
      categories: [...value.hiddenCategories].sort(),
    });

    it('скрывает слои, монолит и плиту, потом возвращает ровно то, что было скрыто', () => {
      const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
      act(() => result.current.toggleLayer(2));
      act(() => result.current.setExtraHidden('monolith_column', true));
      const before = hiddenNow(result.current);

      act(() => result.current.setContoursVisible(false));
      expect(hiddenNow(result.current)).toEqual({
        layers: [0, 2],
        categories: ['masonry', 'monolith_column', 'monolith_vertical', 'slab'],
      });
      expect(result.current.categories).toMatchObject({
        monolithVertical: false,
        monolithColumn: false,
        slab: false,
      });
      act(() => result.current.setContoursVisible(true));
      expect(hiddenNow(result.current)).toEqual(before);
    });

    it('набор переживает перезагрузку страницы', () => {
      const first = renderHook(() => useCadLayerVisibility(KEY, NAMES));
      act(() => first.result.current.toggleLayer(0));
      act(() => first.result.current.setContoursVisible(false));
      first.unmount();

      const again = renderHook(() => useCadLayerVisibility(KEY, NAMES));
      act(() => again.result.current.setContoursVisible(true));
      expect(hiddenNow(again.result.current)).toEqual({ layers: [0], categories: ['masonry'] });
    });

    it('после правки по одному слою прежний набор забыт: возвращается всё', () => {
      const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
      act(() => result.current.toggleLayer(2));
      act(() => result.current.setContoursVisible(false));
      act(() => result.current.toggleLayer(0));
      act(() => result.current.setContoursVisible(true));
      expect(hiddenNow(result.current)).toEqual({ layers: [], categories: [] });
    });

    it('слои расчётов TENDER общий переключатель не трогает', () => {
      const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
      act(() => result.current.setNamesHidden(['tender:1'], true));
      act(() => result.current.setContoursVisible(false));
      expect(result.current.hiddenLayerNames.has('tender:1')).toBe(true);
      act(() => result.current.setContoursVisible(true));
      expect([...result.current.hiddenLayerNames]).toEqual(['tender:1']);
    });
  });

  it('смена листа читает его собственный выбор', () => {
    const other = layerVisibilityKey('rev-1', 4);
    window.localStorage.setItem(other, JSON.stringify({ layers: ['01_КЛАДКА'], extra: [] }));
    const { result, rerender } = renderHook(({ key }) => useCadLayerVisibility(key, NAMES), {
      initialProps: { key: KEY },
    });
    expect(result.current.hiddenLayers.size).toBe(0);
    rerender({ key: other });
    expect([...result.current.hiddenLayers]).toEqual([0]);
  });

  it('битый JSON и чужой формат - ничего не скрыто, без падения', () => {
    window.localStorage.setItem(KEY, '{не json');
    const broken = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect(broken.result.current.hiddenLayers.size).toBe(0);

    window.localStorage.setItem(
      KEY,
      JSON.stringify({ layers: [1, null, '01_КЛАДКА'], extra: ['x', 'slab'] }),
    );
    const partial = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect([...partial.result.current.hiddenLayers]).toEqual([0]);
    expect([...partial.result.current.hiddenCategories].sort()).toEqual(['masonry', 'slab']);

    window.localStorage.setItem(KEY, '42');
    const scalar = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect(scalar.result.current.hiddenLayers.size).toBe(0);
  });

  it('хранилище недоступно - выбор живёт в состоянии, страница не падает', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota');
    });
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    act(() => result.current.toggleLayer(1));
    expect([...result.current.hiddenLayers]).toEqual([1]);
  });

  it('вида нет (ключ null) - ничего не пишется', () => {
    const { result } = renderHook(() => useCadLayerVisibility(null, NAMES));
    act(() => result.current.toggleLayer(0));
    expect(window.localStorage.length).toBe(0);
  });

  it('миграция v1 -> v2: старая запись по заданию читается один раз и переписывается в v2', () => {
    const legacy = legacyLayerVisibilityKey('job-1', 3);
    window.localStorage.setItem(legacy, JSON.stringify({ layers: ['01_КЛАДКА'], extra: ['slab'] }));
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES, legacy));
    expect([...result.current.hiddenLayers]).toEqual([0]);
    expect([...result.current.hiddenCategories].sort()).toEqual(['masonry', 'slab']);
    expect(JSON.parse(window.localStorage.getItem(KEY) ?? '{}')).toEqual({
      layers: ['01_КЛАДКА'],
      extra: ['slab'],
    });
    // Запись только в v2: v1 не меняется.
    act(() => result.current.toggleLayer(0));
    expect(JSON.parse(window.localStorage.getItem(legacy) ?? '{}')).toEqual({
      layers: ['01_КЛАДКА'],
      extra: ['slab'],
    });
    expect(JSON.parse(window.localStorage.getItem(KEY) ?? '{}')).toEqual({
      layers: [],
      extra: ['slab'],
    });
  });

  it('запись v2 приоритетнее v1', () => {
    const legacy = legacyLayerVisibilityKey('job-1', 3);
    window.localStorage.setItem(legacy, JSON.stringify({ layers: ['01_КЛАДКА'], extra: [] }));
    window.localStorage.setItem(KEY, JSON.stringify({ layers: ['04_ОСИ'], extra: [] }));
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES, legacy));
    expect([...result.current.hiddenLayers]).toEqual([2]);
  });

  it('новое задание того же листа сохраняет выбор: ключ не зависит от job', () => {
    const first = renderHook(() =>
      useCadLayerVisibility(KEY, NAMES, legacyLayerVisibilityKey('job-1', 3)),
    );
    act(() => first.result.current.toggleLayer(2));
    first.unmount();
    const second = renderHook(() =>
      useCadLayerVisibility(KEY, NAMES, legacyLayerVisibilityKey('job-2', 3)),
    );
    expect([...second.result.current.hiddenLayers]).toEqual([2]);
  });

  it('слоя нет в новом DXF - он просто не попадает в скрытые', () => {
    window.localStorage.setItem(KEY, JSON.stringify({ layers: ['99_СТАРЫЙ'], extra: [] }));
    const { result } = renderHook(() => useCadLayerVisibility(KEY, NAMES));
    expect(result.current.hiddenLayers.size).toBe(0);
  });
});
