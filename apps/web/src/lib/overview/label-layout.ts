/**
 * Подписи рядом с домом: каждая - напротив своего участка, а если тесно, раздвигаются, не выходя за
 * края. Порядок сверху вниз сохраняется. Возвращает середины подписей.
 */
export const spreadLabels = (
  anchors: readonly number[],
  size: number,
  top: number,
  bottom: number,
): readonly number[] => {
  const half = size / 2;
  const placed: number[] = [];
  anchors.forEach((anchor, index) => {
    const previous = placed[index - 1];
    const min = previous === undefined ? top + half : previous + size;
    placed.push(Math.max(anchor, min));
  });
  let limit = bottom - half;
  for (let index = placed.length - 1; index >= 0; index -= 1) {
    placed[index] = Math.min(placed[index] as number, limit);
    limit = (placed[index] as number) - size;
  }
  return placed;
};
