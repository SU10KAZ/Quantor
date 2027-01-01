import type { CalcElement, CalcPolyline, CalcProduct } from '@quantor/api-client';

import type { IRouteContent, IRouteJoint } from '@/lib/cad/floor3d-products';

/**
 * Изделия расчёта (ADR-0087): ключи объекта раскрываются по справочнику вида. Неизвестный ключ не
 * ошибка: изделия нет, позиция содержимого и фасонная деталь пропускаются.
 */

export type IProductIndex = ReadonlyMap<string, CalcProduct>;

export const NO_PRODUCTS: IProductIndex = new Map();

/** Справочник слоя по ключу: строится один раз на слой. */
export const productIndex = (products: readonly CalcProduct[] | null | undefined): IProductIndex =>
  products && products.length > 0
    ? new Map(products.map((product) => [product.key, product]))
    : NO_PRODUCTS;

/** Раскрытые изделия одного объекта. */
export interface ITenderProducts {
  readonly product: CalcProduct | null;
  readonly cover: CalcProduct | null;
  readonly clip: CalcProduct | null;
  readonly contents: readonly IRouteContent[];
  readonly joints: readonly IRouteJoint[];
}

const find = (index: IProductIndex, key: string | null | undefined): CalcProduct | null =>
  key ? (index.get(key) ?? null) : null;

export const polylineProducts = (line: CalcPolyline, index: IProductIndex): ITenderProducts => ({
  product: find(index, line.product),
  cover: find(index, line.cover),
  clip: find(index, line.clip),
  contents: (line.contents ?? []).flatMap((item) => {
    const product = find(index, item.product);
    return product ? [{ product, count: item.count, mark: item.mark ?? null }] : [];
  }),
  joints: (line.joints ?? []).flatMap((joint) => {
    const product = find(index, joint.product);
    return product ? [{ at: joint.at, product }] : [];
  }),
});

export const elementProducts = (element: CalcElement, index: IProductIndex): ITenderProducts => ({
  product: find(index, element.product),
  cover: null,
  clip: null,
  contents: [],
  joints: [],
});
