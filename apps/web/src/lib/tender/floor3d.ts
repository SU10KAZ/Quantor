import type { CalcElement, CalcPolyline, CalcProduct } from '@quantor/api-client';

import type { IFloor3dMepElement } from '@/lib/cad/floor3d-mep-elements';
import type { IFloor3dRoutePolyline } from '@/lib/cad/floor3d-routes';

import { sourceOf, type ITenderLayerData } from './geometry';
import type { ITenderRef, ITenderSource } from './info';
import {
  NO_PRODUCTS,
  elementProducts,
  polylineProducts,
  productIndex,
  type IProductIndex,
} from './products';
import { systemColorToken } from './systems';
import { tenderLayerKey } from './view-key';

/**
 * Геометрия расчёта -> вход построителей 3D этажа (`floor3d-routes.ts`, `floor3d-mep-elements.ts`):
 * формат расчёта - надмножество `routes3d.v2`, поэтому перевод почти тождественный. Слой в сцене -
 * `tender:<calc_id>` (один слой на расчёт: по нему же скрытие и цвет системы).
 *
 * Ключи изделий (ADR-0087) раскрываются здесь по справочнику слоя.
 *
 * Постановка в здание: точка объекта = `R(rotation_deg) · точка вида + offset_mm`, `z` - от чистого
 * пола этажа, отметка чистого пола прибавляется построителем (`baseZMm`).
 */

/** Постановка этажа в систему здания; у одного листа вне здания - тождественная. */
export interface ITenderPlacement {
  readonly offsetMm: readonly [number, number];
  readonly rotationDeg: number;
}

export const IDENTITY_PLACEMENT: ITenderPlacement = { offsetMm: [0, 0], rotationDeg: 0 };

/** Постановка этажа здания из ответа сервера (`offset_mm`, `rotation_deg`). */
export const placementOf = (floor: {
  readonly offset_mm: readonly [number, number];
  readonly rotation_deg?: number;
}): ITenderPlacement => ({ offsetMm: floor.offset_mm, rotationDeg: floor.rotation_deg ?? 0 });

const isIdentity = (placement: ITenderPlacement): boolean =>
  placement.rotationDeg === 0 && placement.offsetMm[0] === 0 && placement.offsetMm[1] === 0;

const placePoint = (
  placement: ITenderPlacement,
  x: number,
  y: number,
): readonly [number, number] => {
  const radians = (placement.rotationDeg * Math.PI) / 180;
  const cos = Math.cos(radians);
  const sin = Math.sin(radians);
  return [cos * x - sin * y + placement.offsetMm[0], sin * x + cos * y + placement.offsetMm[1]];
};

/** Точка вида `[x, y, z]` в системе здания; `z` не меняется. */
export const placeVertex = (
  placement: ITenderPlacement,
  point: readonly [number, number, number],
): [number, number, number] => {
  const [x, y] = placePoint(placement, point[0], point[1]);
  return [x, y, point[2]];
};

/** Ось (единичный вектор × 1000) после поворота этажа. */
const placeAxis = (
  placement: ITenderPlacement,
  axis: readonly [number, number, number],
): [number, number, number] => {
  const radians = (placement.rotationDeg * Math.PI) / 180;
  const cos = Math.cos(radians);
  const sin = Math.sin(radians);
  return [cos * axis[0] - sin * axis[1], sin * axis[0] + cos * axis[1], axis[2]];
};

/** Угол, который не сводится к перестановке сторон коробки (корпус стоит под 20°); иначе 0. */
const bodyRotation = (placement: ITenderPlacement): number =>
  Math.abs(Math.sin((placement.rotationDeg * Math.PI) / 90)) < 1e-6 ? 0 : placement.rotationDeg;

/** Этаж повёрнут на нечётное число четвертей: стороны коробки `w` и `length` меняются местами. */
const quarterTurned = (placement: ITenderPlacement): boolean =>
  Math.abs(Math.sin((placement.rotationDeg * Math.PI) / 180)) > Math.SQRT1_2;

const DEFAULT_AXIS: readonly [number, number, number] = [1000, 0, 0];

export const polylineOf = (
  polyline: CalcPolyline,
  source: ITenderSource,
  placement: ITenderPlacement,
  index: IProductIndex = NO_PRODUCTS,
): IFloor3dRoutePolyline => {
  const products = polylineProducts(polyline, index);
  const ref: ITenderRef = { source, object: { kind: 'polyline', data: polyline }, products };
  const up = polyline.up ?? null;
  return {
    layer: tenderLayerKey(source.calcId),
    pts: isIdentity(placement) ? polyline.pts : polyline.pts.map((p) => placeVertex(placement, p)),
    shape: polyline.shape ?? null,
    dn_mm: polyline.dn_mm ?? null,
    w_mm: polyline.w_mm ?? null,
    h_mm: polyline.h_mm ?? null,
    insulation_mm: polyline.insulation_mm ?? null,
    kind: polyline.kind,
    mark: polyline.mark ?? null,
    slope: polyline.slope ?? null,
    apt: polyline.apt ?? null,
    product: products.product,
    cover: products.cover,
    clip: products.clip,
    contents: products.contents,
    joints: products.joints,
    clip_step_mm: polyline.clip_step_mm ?? null,
    up: up === null ? null : placeAxis(placement, up),
    tender: ref,
  };
};

/**
 * Наружный диаметр круглой гильзы: у расчёта его нет отдельным полем. Равные стороны - стальная труба,
 * разные - прямоугольная обойма (`null`), без сторон - диаметр изделия.
 */
const sleeveOuterD = (element: CalcElement, product: CalcProduct | null): number | null => {
  if (element.type !== 'sleeve') return null;
  if (element.w_mm == null && element.h_mm == null) return product?.od_mm ?? null;
  return element.w_mm === element.h_mm ? (element.w_mm ?? null) : null;
};

export const elementOf = (
  element: CalcElement,
  source: ITenderSource,
  placement: ITenderPlacement,
  index: IProductIndex = NO_PRODUCTS,
): IFloor3dMepElement => {
  const products = elementProducts(element, index);
  const ref: ITenderRef = { source, object: { kind: 'element', data: element }, products };
  // У крепления `w_mm` идёт вдоль `axis`, а ось уже повёрнута: стороны не меняются.
  // У гильзы длина тоже идёт вдоль `axis`.
  const support = element.type === 'support';
  const alongAxis = support || element.type === 'sleeve';
  const rotation = support ? 0 : bodyRotation(placement);
  const swap = !alongAxis && rotation === 0 && quarterTurned(placement);
  return {
    type: element.type,
    subtype: element.subtype ?? '',
    layer: tenderLayerKey(source.calcId),
    pos: isIdentity(placement) ? element.pos : placeVertex(placement, element.pos),
    axis: placeAxis(placement, element.axis ?? DEFAULT_AXIS),
    rotation_deg: rotation,
    dn_mm: element.dn_mm ?? null,
    outer_d_mm: sleeveOuterD(element, products.product),
    w_mm: swap ? (element.length_mm ?? null) : (element.w_mm ?? null),
    length_mm: swap ? (element.w_mm ?? null) : (element.length_mm ?? null),
    h_mm: element.h_mm ?? null,
    apt: element.apt ?? null,
    mark: element.mark ?? null,
    product: products.product,
    tender: ref,
  };
};

export interface ITenderFloor3dInput {
  readonly polylines: IFloor3dRoutePolyline[];
  readonly elements: IFloor3dMepElement[];
  /** Слой сцены -> токен цвета системы (`readFloor3dRouteColors`). */
  readonly layerTokens: Record<string, string>;
}

/** Геометрия слоёв расчётов, поставленная в систему этажа или здания. */
export const tenderFloor3dInput = (
  layers: readonly ITenderLayerData[],
  placement: ITenderPlacement = IDENTITY_PLACEMENT,
): ITenderFloor3dInput => {
  const polylines: IFloor3dRoutePolyline[] = [];
  const elements: IFloor3dMepElement[] = [];
  const layerTokens: Record<string, string> = {};
  for (const layer of layers) {
    const source = sourceOf(layer);
    layerTokens[tenderLayerKey(layer.calc_id)] = systemColorToken(layer.system);
    const index = productIndex(layer.products);
    for (const polyline of layer.polylines) {
      polylines.push(polylineOf(polyline, source, placement, index));
    }
    for (const element of layer.elements) {
      elements.push(elementOf(element, source, placement, index));
    }
  }
  return { polylines, elements, layerTokens };
};
