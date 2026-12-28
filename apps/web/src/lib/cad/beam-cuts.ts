import type { DrawingText, RenderBackend } from '../viewer/backend';

type Words = readonly DrawingText[];
type Reference = { number: string; sheet: number; mark: DrawingText; linked: boolean };
export type BeamCut = {
  number: string;
  section?: readonly [number, number];
  levels: ReadonlySet<number>;
  atSlab: boolean;
  crossing?: { x: number; from: number; to: number; label: DrawingText };
  planTop?: number;
  widthEnd?: number;
  split?: readonly [number, number];
  // Пара подписей полок и положение секущей на текущем плане.
  step?: { outer: number; inner: number; left: number; right: number; y: number };
};

export function sectionLabel(s: unknown): readonly [number, number] | undefined {
  const match =
    typeof s === 'string' && /^(\d{2,4})\s*[xх×]\s*(\d{2,4})(?:\s*\([hн]\))?$/iu.exec(s.trim());
  if (match && Number(match[1]) > 0 && Number(match[2]) > 0)
    return [Number(match[1]), Number(match[2])];
}

export function taperedLabel(s: unknown) {
  const m =
    typeof s === 'string' &&
    /^(\d{2,4})(?:\.{3}|…)(\d{2,4})\s*[xх×]\s*(\d{2,4})(?:\s*\([hн]\))?$/iu.exec(s.trim());
  if (m && Number(m[1]) > 0 && Number(m[2]) > Number(m[1]) && Number(m[3]) > 0)
    return { start: Number(m[1]), end: Number(m[2]), height: Number(m[3]) };
}

// Пара марок разреза на плане и собственная подпись рядом с секущей.
function crossing(plan: Words, ref: Reference, size: readonly [number, number]) {
  const ends = plan.filter(
    (p) =>
      p.t === (ref.linked ? 'по' : '') + ref.number &&
      Math.abs(p.x - ref.mark.x) < 8 &&
      p.y > ref.mark.y,
  );
  if (ends.length !== 1) return;
  const from = ref.mark.y,
    to = ends[0]!.y,
    x = (ends[0]!.x + ref.mark.x) / 2;
  const labels = plan.filter((p) => {
    const s = sectionLabel(p.t);
    return (
      p.y > from &&
      p.y < to &&
      Math.abs(p.x - x) < 90 &&
      s?.[0] === size[0] &&
      s[1] === size[1] &&
      plan.some(
        (t) => /^балка$/iu.test(t.t) && Math.abs(t.x - p.x) < 30 && t.y < p.y && p.y - t.y < 25,
      )
    );
  });
  if (labels.length === 1) return { x, from, to, label: labels[0]! };
}

function references(words: Words): Reference[] {
  return words.flatMap((mark) => {
    const m = /^(по)?\s*(\d{1,3})\s*\((\d{1,3})\)$/iu.exec(mark.t);
    return m ? [{ number: m[2]!, sheet: Number(m[3]), mark, linked: !!m[1] }] : [];
  });
}

function headings(words: Words) {
  return words.flatMap(({ x, y, t }) => {
    const m = /^(\d{1,3})\s*[-–—]\s*\1$/u.exec(t);
    return m ? [{ x, y, number: m[1]! }] : [];
  });
}

// Вырезаем блок подписей под заголовком до соседнего разреза в том же ряду.
// Никаких измерений по графике разреза: он может быть в другом масштабе.
function readCut(words: Words, ref: Reference, plan: Words): BeamCut | undefined {
  const titles = headings(words);
  const own = titles.filter((title) => title.number === ref.number);
  if (own.length !== 1) return;
  const title = own[0]!;
  const block = words.filter(
    ({ x, y }) =>
      y > title.y &&
      y <= title.y + 210 &&
      Math.abs(x - title.x) < 210 &&
      !titles.some(
        (other) =>
          other !== title &&
          (Math.abs(other.y - title.y) < 18
            ? Math.abs(other.x - x) <= Math.abs(title.x - x)
            : other.y > title.y && other.y <= y && Math.abs(other.x - title.x) < 170),
      ),
  );
  const sizes = block.flatMap(({ t }) => {
    const s = sectionLabel(t);
    return s ? [s] : [];
  });
  const tapered = block.flatMap(({ t }) => {
    const s = taperedLabel(t);
    return s ? [s] : [];
  });
  if (sizes.length + tapered.length > 1) return;
  const levels = new Set<number>();
  for (const { t } of block) {
    const m = /^([+−-])(\d{1,3})[.,](\d{3})$/u.exec(t);
    if (m) levels.add((m[1] === '+' ? 1 : -1) * (Number(m[2]) * 1000 + Number(m[3])));
  }
  const cut: BeamCut = {
    number: ref.number,
    levels,
    atSlab: block.some(({ t }) => /отм\.?\s*верха плиты/iu.test(t)),
  };
  const heights = new Set(
    plan.flatMap(({ t }) => {
      const m = /^Схема .*этажа на отм\.\s*([+−-])(\d{1,3})[.,](\d{3})$/iu.exec(t);
      return m ? [(m[1] === '+' ? 1 : -1) * (Number(m[2]) * 1000 + Number(m[3]))] : [];
    }),
  );
  if (heights.size === 1) cut.planTop = [...heights][0];
  const range = tapered[0];
  if (range) return { ...cut, section: [range.start, range.height], widthEnd: range.end };
  const split = block.flatMap(({ t }) => {
    const m = /^(\d{2,4})\s+(\d{2,4})$/.exec(t);
    return m ? [[Number(m[1]), Number(m[2])] as const] : [];
  });
  if (sizes[0])
    return {
      ...cut,
      section: sizes[0],
      crossing: crossing(plan, ref, sizes[0]),
      split: split.length === 1 ? split[0] : undefined,
    };
  if (ref.linked) return;
  const ends = plan.filter(
    (p) => p.t === ref.number && Math.abs(p.y - ref.mark.y) < 6 && p.x < ref.mark.x,
  );
  if (ends.length !== 1 || split.length !== 1) return;
  const [outer, inner] = split[0]!;
  if (!outer || !inner || !block.some(({ t }) => t === String(outer + inner))) return;
  return {
    ...cut,
    step: { outer, inner, left: ends[0]!.x, right: ref.mark.x, y: (ref.mark.y + ends[0]!.y) / 2 },
  };
}

/** В пределах открытой ревизии. Для ссылки «по N(лист)» проверяем и номер
 * печатного листа, и парную марку, и заголовок. Номер PDF сам по себе не доказательство. */
export async function readBeamCuts(backend: RenderBackend, pageIndex: number): Promise<BeamCut[]> {
  if (!backend.drawingText) return [];
  const text = await backend.drawingText(pageIndex);
  const titles = headings(text);
  const refs = references(text);
  const locals = refs.filter((r) => !r.linked && titles.some((t) => t.number === r.number));
  const result: BeamCut[] = [];
  for (const ref of locals) {
    const cut = readCut(text, ref, text);
    if (cut) result.push(cut);
  }
  const sheetNumbers = new Set(locals.map((r) => r.sheet));
  if (sheetNumbers.size !== 1 || pageIndex === 0) return result;
  const links = refs.filter((r) => r.linked && sheetNumbers.has(r.sheet + 1));
  if (!links.length) return result;
  const previous = await backend.drawingText(pageIndex - 1).catch(() => []);
  const marks = references(previous);
  for (const ref of links) {
    if (!marks.some((r) => !r.linked && r.number === ref.number && r.sheet === ref.sheet)) continue;
    const cut = readCut(previous, ref, text);
    if (cut) result.push(cut);
  }
  return result;
}
