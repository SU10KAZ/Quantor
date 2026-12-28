/** Фрагмент листа вокруг участка замечания. Координаты - pt PDF от левого верхнего угла. */

import type { PageRegion } from '@/lib/viewer/backend';
import { clamp } from '@/lib/viewer/coordinates';

import type { BboxPt, IPageSizePt } from './remarks';

/** Во сколько раз фрагмент шире самого участка: нужно окружение, по которому узнаётся место. */
const CONTEXT = 3;
/** Наименьшая ширина фрагмента, pt: крошечная отметка не должна растянуться на всю картинку. */
const MIN_WIDTH_PT = 480;

export interface IRemarkPlaceRegion {
  readonly region: PageRegion;
  /** CSS-пикселей на pt: фрагмент целиком вписывается в отведённое место. */
  readonly scale: number;
}

/** Фрагмент с пропорциями отведённого места, по центру участка и не выходящий за лист. */
export const placeRegion = (
  bbox: BboxPt,
  page: IPageSizePt,
  box: { readonly width: number; readonly height: number },
): IRemarkPlaceRegion => {
  const [x0, y0, x1, y1] = bbox;
  const aspect = box.width / box.height;
  const wanted = Math.max(MIN_WIDTH_PT, (x1 - x0) * CONTEXT, (y1 - y0) * CONTEXT * aspect);
  const width = Math.min(wanted, page.width);
  const height = Math.min(wanted / aspect, page.height);
  return {
    region: {
      x: clamp((x0 + x1) / 2 - width / 2, 0, page.width - width),
      y: clamp((y0 + y1) / 2 - height / 2, 0, page.height - height),
      width,
      height,
    },
    scale: Math.min(box.width / width, box.height / height),
  };
};
