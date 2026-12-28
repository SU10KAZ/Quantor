'use client';

import type { CadSheetVolumeGapRead, CadSheetVolumesRead } from '@quantor/api-client';

import { Button } from '@/components/ui';

interface Props {
  data: CadSheetVolumesRead;
  onOpen: (page: number) => void;
}

const KINDS = [
  ['slab', 'Плиты'],
  ['zone', 'Участки'],
  ['beam', 'Балки'],
  ['capital', 'Капители'],
  ['upright', 'Стены и колонны'],
] as const;
const NAMES: Record<CadSheetVolumeGapRead['kind'], string> = {
  slab: 'Плита',
  zone: 'Участок',
  beam: 'Балки',
  capital: 'Капители',
  upright: 'Стены и колонны',
  sheet: 'Лист',
  stairs: 'Лестницы',
  review: 'Спорные контуры',
};
const SUMMARY = 'flex min-h-11 cursor-pointer items-center lg:min-h-0';
const TEXT = new Set(['Элемент', 'Основание']);
const VIEW = 'sticky left-0 bg-bg py-1 pr-2 text-left';

const cubic = new Intl.NumberFormat('ru-RU', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});
const integer = new Intl.NumberFormat('ru-RU');
/** Нет значения — не посчитано: прочерк, а не ноль. */
const quantity = (value: number | null | undefined) =>
  value === null || value === undefined ? '—' : cubic.format(value);
const levels = (tops: number[]) => {
  const marks = tops.map((mm) => (mm / 1000).toFixed(3).replace('.', ','));
  return marks.length > 2 ? `${marks[0]} … ${marks.at(-1)}` : marks.join('; ');
};
const storeys = (floors: number[]) =>
  floors.length > 1 ? `${floors[0]}–${floors.at(-1)}` : floors.join('');

function Head({ titles }: { titles: readonly string[] }) {
  return (
    <thead className="text-muted">
      <tr>
        {titles.map((title, i) => (
          <th key={title} className={i ? `px-2 py-1 ${TEXT.has(title) ? 'text-left' : ''}` : VIEW}>
            {title}
          </th>
        ))}
      </tr>
    </thead>
  );
}

export function SheetVolumes({ data, onOpen }: Props) {
  const link = (row: { page: number; view: string }) => (
    <Button compact className="max-lg:min-w-[44px]" onClick={() => onOpen(row.page)}>
      {row.view}
    </Button>
  );
  if (data.hold) return <p className="text-warning">Объём по листам не посчитан. {data.hold}.</p>;
  return (
    <div className="space-y-2">
      <p className="font-medium">
        {data.total_m3 === null
          ? 'Объём по листам не определён'
          : `Монолит по листам: ${cubic.format(data.total_m3)} м³`}
        {' · '}
        <span className="text-warning">по контурам КР, черновик, не проверено человеком</span>
      </p>
      <p
        className="text-muted"
        title={`Версия расчёта ${data.generator_version}, контуры ${data.masks_sha256.slice(0, 8)}`}
      >
        Посчитано не всё: пропусков {data.not_counted.length}, они перечислены ниже и в сумму не
        входят. С монолитом по АР не складывайте: это те же конструкции.
      </p>
      {data.sheets.length > 0 && (
        <div className="overflow-x-auto overscroll-x-contain">
          <table className="w-full whitespace-nowrap text-right tabular">
            <Head
              titles={[
                'Вид',
                'Этаж',
                'Итого, м³',
                'Пропуски',
                ...KINDS.map(([, title]) => `${title}, м³`),
                'Плит',
                'Верх плит, м',
              ]}
            />
            <tbody>
              {data.sheets.map((s) => (
                <tr key={s.view} className="border-t border-border" title={s.title ?? undefined}>
                  <td className={VIEW}>{link(s)}</td>
                  <td className="px-2">{storeys(s.floors) || '—'}</td>
                  <td className="px-2 font-medium">{quantity(s.total_m3)}</td>
                  <td className={s.gaps ? 'px-2 text-warning' : 'px-2'}>{s.gaps}</td>
                  {KINDS.map(([kind]) => (
                    <td key={kind} className="px-2">
                      {quantity(s.volumes_m3[kind])}
                    </td>
                  ))}
                  <td className="px-2">{s.tops_mm.length || '—'}</td>
                  <td className="px-2">{levels(s.tops_mm) || '—'}</td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t border-border-strong font-medium">
                <th scope="row" className={VIEW}>
                  Том
                </th>
                <td />
                <td className="px-2">{quantity(data.total_m3)}</td>
                <td className="px-2">{data.not_counted.length}</td>
                {KINDS.map(([kind]) => (
                  <td key={kind} className="px-2">
                    {quantity(data.volumes_m3[kind])}
                  </td>
                ))}
                <td colSpan={2} />
              </tr>
            </tfoot>
          </table>
        </div>
      )}
      {data.sheets.map(
        (s) =>
          s.note && (
            <p key={s.view} className="text-warning">
              Вид {s.view}: {s.note}
            </p>
          ),
      )}
      {data.unmasked_pages.length > 0 && (
        <p className="break-words text-warning">
          Листы без контуров ({data.unmasked_pages.length}): {data.unmasked_pages.join(', ')}
        </p>
      )}
      {data.other_pages.length > 0 && (
        <p className="break-words text-muted">
          Листы без плана (разрезы, узлы, общие данные): {data.other_pages.join(', ')}
        </p>
      )}
      {data.not_counted.length > 0 && (
        <details>
          <summary className={`${SUMMARY} text-warning`}>
            Не посчитано: {data.not_counted.length} · причины
          </summary>
          <ul className="space-y-1">
            {data.not_counted.map((gap, i) => (
              <li key={`${gap.view}/${gap.kind}/${i}`} className="flex items-baseline gap-2">
                {link(gap)}
                <span className="min-w-0 break-words">
                  {NAMES[gap.kind]}
                  {gap.elements.length > 1 && `, ${gap.elements.length} шт.`}: {gap.reason}
                  {gap.area_m2 != null && ` · ${cubic.format(gap.area_m2)} м²`}
                  {gap.candidate_m3 != null && (
                    <span className="text-muted">
                      {' '}
                      · справочно {cubic.format(gap.candidate_m3)} м³
                      {gap.candidate_mm != null && ` при ${integer.format(gap.candidate_mm)} мм`}, в
                      сумму не входит
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {data.rows.length > 0 && (
        <details>
          <summary className={SUMMARY}>Строки расчёта: {data.rows.length}</summary>
          <p className="my-1 max-w-4xl text-muted">
            Плита: площадь без отверстий × толщина × число плит вида. Участок: разница с толщиной
            своей плиты. Высота стен и колонн — от верха своей плиты до низа следующей, у пачки
            этажей это сумма. Повтор — часть, уже посчитанная на другом листе: в площадь и объём
            строки она не входит.
          </p>
          <div className="overflow-x-auto overscroll-x-contain">
            <table className="w-full whitespace-nowrap text-right tabular">
              <Head
                titles={[
                  'Вид',
                  'Элемент',
                  'Площадь, м²',
                  'Размер, мм',
                  'Плит',
                  'Объём, м³',
                  'Основание',
                ]}
              />
              <tbody>
                {data.rows.map((r, i) => (
                  <tr
                    key={`${r.view}/${r.kind}/${r.elements[0]}/${i}`}
                    className="border-t border-border"
                  >
                    <td className={VIEW}>{link(r)}</td>
                    <td className="px-2 text-left" title={r.elements.join(', ')}>
                      {NAMES[r.kind]}{' '}
                      {r.elements.length > 1 ? `${r.elements.length} шт.` : r.elements[0]}
                    </td>
                    <td className="px-2">{quantity(r.area_m2)}</td>
                    <td className="px-2">
                      {r.size_mm === null ? '—' : integer.format(r.size_mm)}
                      {r.base_mm != null && ` − ${integer.format(r.base_mm)}`}
                    </td>
                    <td className="px-2">{r.plates}</td>
                    <td className="px-2">{quantity(r.volume_m3)}</td>
                    <td className="px-2 text-left">
                      {r.basis}
                      {r.above && ` · лист ${r.above}`}
                      {r.repeated_m2 != null &&
                        ` · вычтен повтор ${cubic.format(r.repeated_m2)} м² (лист ${r.repeated_sheet})`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}
