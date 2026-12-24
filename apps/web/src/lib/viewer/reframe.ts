import type { Camera, ContentSize, Viewport } from './camera';
import type { NormalizedBounds } from './spatial-index';

/** Допуск на округление размеров области, px. */
const EDGE_PX = 2;

const measurable = (size: Viewport): boolean => size.width > 0 && size.height > 0;

/** Лист виден целиком: человек смотрит на него весь, а не на место, которое приблизил. */
export const isWholeSheetVisible = (camera: Camera, page: ContentSize, size: Viewport): boolean => {
  const { offsetX: x, offsetY: y, scale } = camera.getState();
  return (
    x >= -EDGE_PX &&
    y >= -EDGE_PX &&
    x + page.width * scale <= size.width + EDGE_PX &&
    y + page.height * scale <= size.height + EDGE_PX
  );
};

/**
 * План получил другой размер области (режим «Рядом» включён или выключен). Лист, который был виден
 * целиком, вписывается заново; приближенное место остаётся в середине области с тем же масштабом.
 */
export const reframeSheet = (
  camera: Camera,
  page: ContentSize,
  before: Viewport,
  after: Viewport,
): void => {
  if (!measurable(before) || !measurable(after)) return;
  if (before.width === after.width && before.height === after.height) return;
  if (isWholeSheetVisible(camera, page, before)) {
    camera.fitPage(page, after);
    return;
  }
  camera.panBy((after.width - before.width) / 2, (after.height - before.height) / 2);
};

/** Поля у края области, px: там лежат подписи масштаба и кнопки, место под ними не видно. */
const REVEAL_PADDING = 56;

/** Отрезок виден, когда в поле зрения хотя бы половина его - или половина поля, если он длиннее. */
const isSpanVisible = (from: number, to: number, size: number): boolean => {
  const padding = Math.min(REVEAL_PADDING, size / 4);
  const seen = Math.min(to, size - padding) - Math.max(from, padding);
  return seen >= Math.min(to - from, size - 2 * padding) / 2;
};

/**
 * Показать место листа (доли листа): видимое не двигается, ушедшее за край или прижатое к нему
 * встаёт в середину. Масштаб прежний.
 */
export const revealBox = (
  camera: Camera,
  box: NormalizedBounds,
  page: ContentSize,
  size: Viewport,
): void => {
  if (!measurable(size)) return;
  const { offsetX: x, offsetY: y, scale } = camera.getState();
  const left = x + box.minX * page.width * scale;
  const right = x + box.maxX * page.width * scale;
  const top = y + box.minY * page.height * scale;
  const bottom = y + box.maxY * page.height * scale;
  if (isSpanVisible(left, right, size.width) && isSpanVisible(top, bottom, size.height)) return;
  camera.panBy(size.width / 2 - (left + right) / 2, size.height / 2 - (top + bottom) / 2);
};
