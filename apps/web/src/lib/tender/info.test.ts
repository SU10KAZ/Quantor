import { describe, expect, it } from 'vitest';

import { element, layer, polyline, product } from './fixtures';
import { sourceOf } from './geometry';
import { tenderInfo, versionTitle, type ITenderRef, type TenderObject } from './info';
import { elementProducts, polylineProducts, productIndex } from './products';

const SOURCE = sourceOf(layer());

describe('плашка объекта расчёта', () => {
  it('трасса: расчёт, версия, система, id, Ø, марка, квартира, примечание, длина', () => {
    const info = tenderInfo({
      source: SOURCE,
      object: {
        kind: 'polyline',
        data: polyline({ mark: 'Ст Т1', apt: '15.1', note: 'луч к конвектору КВ-2' }),
      },
    });
    expect(info.title).toBe('Трасса');
    const rows = Object.fromEntries(info.rows.map((row) => [row.label, row.value]));
    expect(rows['Расчёт']).toBe('Отопление жилой части');
    expect(rows['Версия']).toBe('№3 v3');
    expect(rows['Система']).toBe('Отопление');
    expect(rows['Объект']).toBe('T1-a');
    expect(rows['Диаметр']).toBe('Ø 20 мм');
    expect(rows['Марка']).toBe('Ст Т1');
    expect(rows['Квартира']).toBe('15.1');
    expect(rows['Примечание']).toBe('луч к конвектору КВ-2');
    expect(rows['Длина']).toBe('4 м');
  });

  it('короб: сечение, а не Ø', () => {
    const info = tenderInfo({
      source: SOURCE,
      object: {
        kind: 'polyline',
        data: polyline({ kind: 'duct', shape: 'rect', dn_mm: null, w_mm: 400, h_mm: 200 }),
      },
    });
    expect(info.title).toBe('Воздуховод');
    expect(info.rows).toContainEqual({ label: 'Сечение', value: '400×200 мм' });
  });

  it('прибор: размеры коробки и марка; устаревшая база помечена', () => {
    const info = tenderInfo({
      source: { ...SOURCE, baseStale: true },
      object: { kind: 'element', data: element() },
    });
    expect(info.title).toBe('Прибор');
    expect(info.rows).toContainEqual({ label: 'Размеры', value: '1500×300×110 мм' });
    expect(info.rows).toContainEqual({ label: 'Марка', value: 'КВ-2' });
    expect(info.rows.some((row) => row.label === 'База')).toBe(true);
  });

  it('прибор ЭОМ: тип по-русски и примечание; незнакомый подтип - как есть', () => {
    const rowsOf = (subtype: string) =>
      tenderInfo({
        source: SOURCE,
        object: { kind: 'element', data: element({ subtype, note: 'вид не одобрен' }) },
      }).rows;
    expect(rowsOf('luminaire')).toContainEqual({ label: 'Тип', value: 'Светильник' });
    expect(rowsOf('luminaire')).toContainEqual({ label: 'Примечание', value: 'вид не одобрен' });
    expect(rowsOf('convector')).toContainEqual({ label: 'Тип', value: 'convector' });
  });

  it('подпись версии', () => {
    expect(versionTitle({ number: 3, label: 'v3' })).toBe('№3 v3');
  });
});

const tray = product({
  material: 'сталь',
  coating: 'цинк',
  thickness_mm: 1.2,
  pitch_mm: 300,
  article: 'LT-300',
  maker: 'Завод',
  props: [{ name: 'Нагрузка', value: '80 кг/м' }],
});
const cable = product({
  key: 'cable',
  form: 'cable',
  title: 'Кабель ВВГнг 3×2,5',
  w_mm: null,
  h_mm: null,
  od_mm: 12,
  basis: 'project',
});
const pipe = product({
  key: 'pipe',
  form: 'pipe_corrugated',
  title: 'Труба гофрированная Ø20',
  w_mm: null,
  h_mm: null,
  od_mm: 20,
  id_mm: 15,
  basis: 'norm',
});
const cover = product({ key: 'cover', form: 'cover', title: 'Крышка лотка 300', h_mm: 15 });
const clip = product({
  key: 'clip',
  form: 'clip',
  title: 'Скоба металлическая',
  w_mm: null,
  h_mm: null,
  basis: 'assumption',
});
const tee = product({ key: 'tee', form: 'tee', title: 'Тройник лотка 300' });
const hanger = product({
  key: 'hanger',
  form: 'hanger',
  title: 'Подвес на шпильках',
  w_mm: null,
  h_mm: null,
  basis: 'calc',
});
const INDEX = productIndex([tray, cable, pipe, cover, clip, tee, hanger]);

const refOf = (object: TenderObject): ITenderRef => ({
  source: SOURCE,
  object,
  products:
    object.kind === 'polyline'
      ? polylineProducts(object.data, INDEX)
      : elementProducts(object.data, INDEX),
});
const sectionOf = (info: ReturnType<typeof tenderInfo>, title: string) =>
  info.sections?.find((section) => section.title === title);
const valuesOf = (info: ReturnType<typeof tenderInfo>, title: string) =>
  Object.fromEntries((sectionOf(info, title)?.rows ?? []).map((row) => [row.label, row.value]));

describe('карточка изделия', () => {
  const line = polyline({
    kind: 'tray',
    shape: 'rect',
    dn_mm: null,
    w_mm: 300,
    h_mm: 100,
    product: 'tray',
    cover: 'cover',
    contents: Array.from({ length: 2 }, (_, i) => ({
      product: 'cable',
      count: i + 1,
      mark: 'Гр.1',
    })),
    fill_pct: 45,
    fill_limit_pct: 40,
    joints: [{ at: 1, product: 'tee' }],
  });

  it('лоток: заголовок изделия, характеристики, крышка, внутри, заполнение, основание', () => {
    const info = tenderInfo(refOf({ kind: 'polyline', data: line }));
    expect(info.title).toBe('Лоток лестничный 300×100×3000');
    expect(valuesOf(info, 'Изделие')).toMatchObject({
      Сечение: '300×100 мм',
      Материал: 'сталь',
      Покрытие: 'цинк',
      'Толщина металла или стенки': '1,2 мм',
      'Шаг перекладин': '300 мм',
      Артикул: 'LT-300',
      Изготовитель: 'Завод',
      Нагрузка: '80 кг/м',
    });
    expect(valuesOf(info, 'Крышка')['Изделие']).toBe('Крышка лотка 300');
    expect(sectionOf(info, 'Внутри')?.items).toEqual([
      'Кабель ВВГнг 3×2,5, линия Гр.1 - 1 шт.',
      'Кабель ВВГнг 3×2,5, линия Гр.1 - 2 шт.',
    ]);
    expect(valuesOf(info, 'Заполнение')['Заполнено из предела']).toBe('45 % из 40 %');
    expect(sectionOf(info, 'Заполнение')?.warning).toBe('Предел заполнения превышен');
    expect(valuesOf(info, 'Откуда выбор')).toEqual({
      Основание: 'по рабочей документации',
      Источник: 'РД, лист 5',
    });
    expect(sectionOf(info, 'Фасонная деталь')).toBeUndefined();
  });

  it('фасонная деталь - только рядом с её вершиной', () => {
    const ref = refOf({ kind: 'polyline', data: line });
    expect(valuesOf(tenderInfo(ref, { joint: 1 }), 'Фасонная деталь')['Изделие']).toBe(
      'Тройник лотка 300',
    );
    expect(sectionOf(tenderInfo(ref, { joint: 0 }), 'Фасонная деталь')).toBeUndefined();
  });

  it('труба с кабелем: диаметры изделия, кабель внутри, крепление с шагом', () => {
    const info = tenderInfo(
      refOf({
        kind: 'polyline',
        data: polyline({
          kind: 'pipe',
          product: 'pipe',
          contents: [{ product: 'cable', count: 1 }],
          clip: 'clip',
          clip_step_mm: 500,
        }),
      }),
    );
    expect(valuesOf(info, 'К чему относится')['Вид']).toBe('Труба');
    expect(valuesOf(info, 'Изделие')).toMatchObject({
      'Наружный диаметр': '20 мм',
      'Внутренний диаметр': '15 мм',
    });
    expect(valuesOf(info, 'Изделие')['Диаметр']).toBeUndefined();
    expect(sectionOf(info, 'Внутри')?.items).toEqual(['Кабель ВВГнг 3×2,5 - 1 шт.']);
    expect(valuesOf(info, 'Крепление')).toEqual({ Изделие: 'Скоба металлическая', Шаг: '500 мм' });
    expect(valuesOf(info, 'Откуда выбор')['Основание']).toBe('по норме');
  });

  it('свойство, уже показанное полем изделия, второй раз не выводится', () => {
    const base = refOf({ kind: 'polyline', data: polyline({ kind: 'cable', product: 'cable' }) });
    const product = base.products?.product;
    if (!base.products || !product) throw new Error('изделие кабеля не найдено');
    const props = [
      { name: 'Наружный диаметр', value: '10 мм' },
      { name: 'Масса', value: '0,2 кг/м' },
    ];
    const info = tenderInfo({
      ...base,
      products: { ...base.products, product: { ...product, props } },
    });
    const labels = sectionOf(info, 'Изделие')?.rows.map((row) => row.label) ?? [];
    expect(labels.filter((label) => label === 'Наружный диаметр')).toHaveLength(1);
    expect(labels).toContain('Масса');
  });

  it('кабель в лотке: где лежит', () => {
    const info = tenderInfo(
      refOf({
        kind: 'polyline',
        data: polyline({ kind: 'cable', product: 'cable', laid_in: 'в лотке 300×100' }),
      }),
    );
    expect(info.title).toBe('Кабель ВВГнг 3×2,5');
    expect(valuesOf(info, 'К чему относится')['Где лежит']).toBe('в лотке 300×100');
    expect(valuesOf(info, 'Откуда выбор')['Основание']).toBe('по проекту');
  });

  it('крепление: планка и расстояние до плиты', () => {
    const info = tenderInfo(
      refOf({
        kind: 'element',
        data: element({
          type: 'support',
          subtype: 'hanger',
          product: 'hanger',
          w_mm: 400,
          length_mm: null,
          h_mm: 250,
          mark: null,
        }),
      }),
    );
    expect(info.title).toBe('Подвес на шпильках');
    expect(valuesOf(info, 'К чему относится')['Тип']).toBe('Подвес');
    expect(valuesOf(info, 'Изделие')).toMatchObject({
      'Длина планки': '400 мм',
      'До плиты или стены': '250 мм',
    });
    expect(valuesOf(info, 'Откуда выбор')['Основание']).toBe('по расчёту');
  });

  it('старый объект без изделий: только относящиеся разделы', () => {
    const info = tenderInfo(refOf({ kind: 'polyline', data: polyline() }));
    expect(info.title).toBe('Трасса');
    expect(info.sections?.map((section) => section.title)).toEqual(['К чему относится', 'Изделие']);
  });
});

describe('карточка линии из нескольких кусков', () => {
  const rowsOf = (line: ITenderRef['line']) =>
    Object.fromEntries(
      tenderInfo({
        source: SOURCE,
        object: { kind: 'polyline', data: polyline({ kind: 'cable' }) },
        line,
      }).rows.map((row) => [row.label, row.value]),
    );
  const whole = {
    route: null,
    single: false,
    totalM: 12.5,
    floorM: 4,
    floors: '−1…10',
    partial: undefined,
  };

  it('длины всей линии и этажа вместо длины куска', () => {
    const rows = rowsOf({ ...whole, route: { from: 'ВРУ', to: 'Щит' } });
    expect(rows).toMatchObject({
      Откуда: 'ВРУ',
      Куда: 'Щит',
      'Вся линия': '12,5 м',
      'На этом этаже': '4 м',
      Этажи: '−1…10',
    });
    expect(rows['Длина']).toBeUndefined();
  });

  it('без разобранного пути строк «Откуда» и «Куда» нет; неполная загрузка помечена', () => {
    const rows = rowsOf({ ...whole, partial: 'loading' });
    expect(rows['Откуда']).toBeUndefined();
    expect(rows['Куда']).toBeUndefined();
    expect(rows['Вся линия']).toBe('12,5 м (загружены не все этажи)');
  });

  it('один кусок: «Длина» с пометкой и путём', () => {
    const route = { from: 'ВРУ', to: 'Щит' };
    const rows = rowsOf({ ...whole, single: true, partial: 'hidden', route });
    expect(rows).toMatchObject({
      Откуда: 'ВРУ',
      Куда: 'Щит',
      Длина: '12,5 м (показаны не все этажи)',
    });
    expect(rows['Вся линия']).toBeUndefined();
  });
});
