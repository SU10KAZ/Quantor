import { categoryOfLayer, isMonolithLayer } from './layer-categories';

/**
 * Цвета слоёв DXF.
 *
 * Слой кладки и монолита красится цветом материала - тем же, что контуры конструкций и 3D: иначе
 * один цвет означал бы кладку на плане и монолит в 3D. Остальные слои берут палитру
 * `--cad-layer-1…N` (packages/ui/src/base.css) по порядку, без цветов, похожих на материалы.
 * Один и тот же предпросмотр красится одинаково и на холсте, и в списке слоёв.
 */

/** Сколько цветов в палитре (число токенов `--cad-layer-N`). */
export const CAD_LAYER_PALETTE_SIZE = 12;

export const MASONRY_COLOR_TOKEN = '--cad-construction-masonry';
export const MONOLITH_COLOR_TOKEN = '--cad-construction-monolith';

/** Синие 1, 9 и 10 похожи на плиту и монолит, коричневый 4 - на кладку: прочим слоям их не дают. */
const MATERIAL_LIKE_NUMBERS: ReadonlySet<number> = new Set([1, 4, 9, 10]);

const NEUTRAL_TOKENS: readonly string[] = Array.from(
  { length: CAD_LAYER_PALETTE_SIZE },
  (_, index) => index + 1,
).flatMap((number) => (MATERIAL_LIKE_NUMBERS.has(number) ? [] : [`--cad-layer-${number}`]));

/** Токены, из которых складываются цвета слоёв: их значения читает холст. */
export const LAYER_COLOR_TOKENS: readonly string[] = [
  MASONRY_COLOR_TOKEN,
  MONOLITH_COLOR_TOKEN,
  ...NEUTRAL_TOKENS,
];

const materialTokenOf = (name: string): string | null => {
  if (isMonolithLayer(name)) return MONOLITH_COLOR_TOKEN;
  const category = categoryOfLayer(name);
  return category === 'masonry' || category === 'frame_partition' ? MASONRY_COLOR_TOKEN : null;
};

/** Токен цвета (без `var()`) каждого слоя предпросмотра, в порядке слоёв. */
export const layerColorTokens = (names: readonly string[]): string[] => {
  let neutral = 0;
  return names.map((name) => {
    const material = materialTokenOf(name);
    if (material !== null) return material;
    const token = NEUTRAL_TOKENS[neutral % NEUTRAL_TOKENS.length] ?? MASONRY_COLOR_TOKEN;
    neutral += 1;
    return token;
  });
};

/** Разобранные значения токенов слоёв: имя токена → цвет текущей темы. */
export type LayerPalette = ReadonlyMap<string, string>;

/** Цвета слоёв для холста (Canvas2D не понимает `var()`). Пустая палитра - цветов нет. */
export const assignLayerColors = (palette: LayerPalette, names: readonly string[]): string[] =>
  palette.size === 0 ? [] : layerColorTokens(names).map((token) => palette.get(token) ?? '');
