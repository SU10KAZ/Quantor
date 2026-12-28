'use client';

import type { CadJointScenarioRead, CadMonolithVolumeRead } from '@quantor/api-client';
import { useState } from 'react';

import { Button, SkeletonRows } from '@/components/ui';
import { isMonolithJobActive } from '@/lib/cad/monolith-queries';
import {
  useMonolithVolumes,
  useSlabEstimate,
  useSlabExport,
  useStartVolumes,
} from '@/lib/cad/monolith-volumes';
import { useHasPermission } from '@/lib/session';

import { SheetVolumes } from './SheetVolumes';

interface Props {
  projectId: string;
  onOpen: (revision: string, page: number) => void;
}

const fmt = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const quantity = (n: number | null) => (n === null ? '—' : fmt.format(n));

function Joints({ data, open }: { data: CadJointScenarioRead; open: (page: number) => void }) {
  const rows = data.floors;
  const link = (view: string) => (
    <Button
      compact
      className="max-lg:min-w-[44px]"
      onClick={() => open(Number(view.split('.')[0]))}
    >
      {view}
    </Button>
  );
  if (data.gross_only) {
    const intervals = rows.filter((row) => row.gross_m3 !== null);
    return (
      <div className="space-y-2 border-l-2 border-border pl-3">
        <p className="font-medium">
          Стены и колонны до вычета капителей: {quantity(data.gross_m3 ?? null)} м³
        </p>
        <p className="max-w-4xl text-muted">
          На каждом этаже пересекающиеся контуры объединены. Высота — от верха своей плиты до низа
          следующей. При пропуске этажа объём не определён. Не складывайте с капителями.
        </p>
        <details>
          <summary className="max-lg:py-[13px] cursor-pointer">
            По нижнему сечению · интервалов: {intervals.length}
          </summary>
          <div className="overflow-x-auto">
            <table className="w-full whitespace-nowrap text-right tabular">
              <thead className="text-muted">
                <tr>
                  {[
                    'Корпус / этаж',
                    'Вид',
                    'Следующий вид',
                    'Контуры',
                    'Просвет, мм',
                    'До вычета, м³',
                  ].map((h) => (
                    <th key={h} className="px-2 py-1">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={`${r.grid}/${r.floor}`} className="border-t border-border">
                    <td>
                      {r.grid} / {r.floor}
                    </td>
                    <td>{link(r.view)}</td>
                    <td>{r.upper_view ? link(r.upper_view) : '—'}</td>
                    <td>{r.vertical_count}</td>
                    <td>{r.gap_mm ?? '—'}</td>
                    <td>{quantity(r.gross_m3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    );
  }
  return (
    <div className="space-y-2 border-l-2 border-border pl-3">
      <p className="font-medium">
        Капители сверх плит: {quantity(data.capital_extra_m3)} м³ · Стены и колонны по нижнему
        сечению: {quantity(data.vertical_net_m3)} м³
      </p>
      <p>
        Вычтены пересечения с капителями: {quantity(data.overlap_m3)} м³. Альтернатива по верхнему
        сечению: {quantity(data.upper_net_m3)} м³. Варианты не складываются.
      </p>
      <details>
        <summary className="max-lg:py-[13px] cursor-pointer">
          Примыкания · рассчитано интервалов:{' '}
          {rows.filter((r) => r.vertical_net_m3 !== null).length}
        </summary>
        <p className="my-2 max-w-4xl text-muted">
          Добавка вниз относится к плите текущего этажа. Стены и колонны идут от её верха до низа
          следующей плиты за вычетом пересечения с её капителями. Проверьте высоты по разрезам и
          изменение сечений. При пропуске этажа объём стен и колонн не определён.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap text-right tabular">
            <thead className="text-muted">
              <tr>
                {[
                  'Корпус / этаж',
                  'Вид',
                  'Капители / восстановлено',
                  'Добавка, м³',
                  'Следующий вид',
                  'Просвет, мм',
                  'Вычет, м³',
                  'По низу, м³',
                  'По верху, м³',
                ].map((h) => (
                  <th key={h} className="px-2 py-1">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.grid}/${r.floor}`} className="border-t border-border">
                  <td>
                    {r.grid} / {r.floor}
                  </td>
                  <td>{link(r.view)}</td>
                  <td>
                    {r.capital_count} / {r.recovered_count}
                  </td>
                  <td>{quantity(r.capital_extra_m3)}</td>
                  <td>{r.upper_view ? link(r.upper_view) : '—'}</td>
                  <td>{r.gap_mm ?? '—'}</td>
                  <td>{quantity(r.overlap_m3)}</td>
                  <td>{quantity(r.vertical_net_m3)}</td>
                  <td>{quantity(r.upper_net_m3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

function Estimate({ volume, projectId, onOpen }: Props & { volume: CadMonolithVolumeRead }) {
  const query = useSlabEstimate(projectId, volume);
  if (query.isPending) return <SkeletonRows rows={1} />;
  if (query.isError)
    return (
      <p role="alert">
        Расчёт недоступен.{' '}
        <Button compact onClick={() => void query.refetch()}>
          Повторить расчёт
        </Button>
      </p>
    );
  const data = query.data;
  const excluded = Object.entries(data.excluded);
  const bySheets = data.sheet_volumes?.total_m3 != null;
  // Объём по листам есть, а базовые плиты ничего не дали: второго итога нет, не о чем и писать.
  const empty =
    data.subtotal_m3 === null &&
    !data.rows.length &&
    !data.joints &&
    !(data.review_plans && data.review_plans.length);
  const sheets = data.sheet_volumes && (
    <SheetVolumes data={data.sheet_volumes} onOpen={(page) => onOpen(volume.revision_id, page)} />
  );
  if (bySheets && empty) return <div className="my-2">{sheets}</div>;
  return (
    <div className="my-2 space-y-2">
      {sheets}
      <p className="font-medium">
        {bySheets && 'Другой расчёт, с объёмом по листам не складывать. '}
        {data.subtotal_m3 === null
          ? 'Объём не определён'
          : `Базовые плиты: ${fmt.format(data.subtotal_m3)} м³`}
        {' · '}
        {data.mode === 'floor_assembly' ? 'По этажам' : 'По отдельным планам'}
      </p>
      {data.joints && <Joints data={data.joints} open={(n) => onOpen(volume.revision_id, n)} />}
      {data.review_plans && data.review_plans.length > 0 && (
        <div className="space-y-1">
          <p className="text-warning">Контуры вне суммы · условно по каждому</p>
          {data.review_plans.map((r) => (
            <p key={`${r.view}/${r.mask_id}`}>
              <Button
                compact
                className="max-lg:min-w-[44px]"
                onClick={() => onOpen(volume.revision_id, r.page)}
              >
                {r.view}
              </Button>{' '}
              {r.mask_id} · Верх {r.top_mm} мм · {fmt.format(r.area_m2)} м² × {r.thickness_mm} мм ·{' '}
              {fmt.format(r.volume_m3)} м³ ·{' '}
              {data.excluded[r.view] ?? data.excluded[String(r.page)]}
            </p>
          ))}
        </div>
      )}
      {data.rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap text-right tabular">
            <thead className="text-muted">
              <tr>
                {[
                  'Вид PDF',
                  'Корпус / этаж',
                  'Верх, мм',
                  'Толщина, мм',
                  'Кольца',
                  'Нетто, м²',
                  'Плита, м³',
                  'Источник отметки',
                ].map((h) => (
                  <th className="px-2 py-1" key={h}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={`${r.view}/${r.grid}/${r.floor}`} className="border-t border-border">
                  <td>
                    <Button
                      compact
                      className="max-lg:min-w-[44px]"
                      onClick={() => onOpen(volume.revision_id, r.page)}
                    >
                      {r.view}
                    </Button>
                  </td>
                  <td className="px-2">{r.floor === null ? '—' : `${r.grid} / ${r.floor}`}</td>
                  <td className="px-2">{r.top_mm}</td>
                  <td className="px-2">{r.thickness_mm}</td>
                  <td className="px-2">{r.holes}</td>
                  <td className="px-2">{fmt.format(r.area_m2)}</td>
                  <td className="px-2">{fmt.format(r.volume_m3)}</td>
                  <td className="px-2">
                    {r.level_source === 'section' && r.section_page ? (
                      <Button
                        compact
                        className="max-lg:min-w-[44px]"
                        onClick={() => onOpen(volume.revision_id, r.section_page!)}
                      >
                        Разрез · стр. {r.section_page}
                      </Button>
                    ) : r.level_source === 'table' ? (
                      'Таблица этажей'
                    ) : r.level_source === 'plan' ? (
                      'Марка плана'
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {excluded.length > 0 && (
        <details>
          <summary className="max-lg:py-[13px] cursor-pointer text-warning">
            Вне расчёта: {excluded.length} · причины
          </summary>
          {excluded.map(([view, reason]) => (
            <p className="my-1" key={view}>
              <Button
                compact
                className="max-lg:min-w-[44px]"
                onClick={() => onOpen(volume.revision_id, Number(view.split('.')[0]))}
              >
                {view}
              </Button>{' '}
              {reason}
            </p>
          ))}
        </details>
      )}
    </div>
  );
}

function state(v: CadMonolithVolumeRead) {
  if (v.status === 'queued') return 'В очереди';
  if (v.status === 'running') return 'Идёт разбор';
  if (v.status === 'failed')
    return v.published_job_id ? 'Повтор не удался · прежний результат' : 'Ошибка разбора';
  if (v.published_job_id) return `В реестре листов: ${v.sheet_count}`;
  if (!v.can_start) return 'Есть полистовой разбор';
  return v.suggested ? 'Предложен по разделу или имени' : 'Другой PDF';
}

export function MonolithVolumes(props: Props) {
  const { projectId } = props;
  const query = useMonolithVolumes(projectId);
  const start = useStartVolumes(projectId);
  const excel = useSlabExport(projectId);
  const canStart = useHasPermission('document.upload');
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [all, setAll] = useState(false);
  if (query.isPending) return <SkeletonRows rows={5} />;
  if (query.isError)
    return <Button onClick={() => void query.refetch()}>Повторить загрузку томов</Button>;
  const volumes = query.data;
  const known = new Set(volumes.filter((v) => !v.can_start).map((v) => v.source_sha256));
  const defaults = new Set<string>();
  for (const v of volumes) {
    if (v.can_start && v.suggested && v.status !== 'failed' && !known.has(v.source_sha256)) {
      defaults.add(v.revision_id);
      known.add(v.source_sha256);
    }
  }
  const marked = (v: CadMonolithVolumeRead) =>
    choices[v.revision_id] ?? (defaults.has(v.revision_id) || Boolean(v.published_job_id));
  const selected = volumes.filter((v) => v.can_start && marked(v));
  const publications: Record<string, string> = {};
  for (const v of volumes) {
    if (v.published_job_id && marked(v)) publications[v.revision_id] = v.published_job_id;
  }
  const exportCount = Object.keys(publications).length;
  const running = volumes.filter((v) => isMonolithJobActive(v.status)).length;
  const shown = volumes.filter((v) => all || v.suggested || !v.can_start || v.status || marked(v));
  return (
    <section className="touch-scope min-h-0 flex-1 overflow-auto p-4 text-sm md:p-6">
      <h1 className="text-lg font-semibold">Монолит · плиты и примыкания</h1>
      <p className="my-2 max-w-4xl text-muted">
        Предварительный расчёт. Типовой план повторяется только по этажам с подтверждёнными
        отметками. Толщину по марке применяем ко всему контуру, отверстия вычитаем по внутренним
        кольцам. Проверьте стыки, повторы и границы зон. Для поэтажных сборок с контурами отдельно
        показаны капители, стены и колонны. Объём по листам — отдельный черновой расчёт: плиты и
        фундаменты с участками, балки, капители, стены и колонны; с базовыми плитами его не
        складывайте. Лестницы и парапеты не считаются.
      </p>
      <div className="my-4 flex flex-wrap items-center gap-3">
        {canStart && (
          <Button
            variant="primary"
            disabled={!selected.length || start.isPending}
            onClick={() => start.mutate(selected)}
          >
            {start.isPending ? 'Запуск…' : `Разобрать новые тома · ${selected.length}`}
          </Button>
        )}
        <Button
          disabled={!exportCount || exportCount > 32 || excel.isPending}
          onClick={() => excel.mutate({ publications })}
        >
          {excel.isPending ? 'Готовим Excel…' : `Excel для проверки · ${exportCount}`}
        </Button>
        <Button compact disabled={query.isFetching} onClick={() => void query.refetch()}>
          Обновить тома
        </Button>
        <label className="flex min-h-[44px] items-center gap-2 lg:min-h-0">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Все PDF
          ({volumes.length})
        </label>
        {running > 0 && <span role="status">В обработке: {running}</span>}
      </div>
      {start.data && start.data.length > 0 && (
        <p role="alert">Не удалось запустить: {start.data.join(', ')}</p>
      )}
      {excel.isError && (
        <p role="alert">Не удалось собрать Excel. Обновите тома и проверьте публикации.</p>
      )}
      {exportCount > 32 && <p role="alert">Выберите до 32 томов для одной книги.</p>}
      {!volumes.length ? (
        <p>Загрузите PDF проекта.</p>
      ) : (
        !shown.length && <p>Проверьте разделы документов или выберите тома из всех PDF.</p>
      )}
      {shown.map((v) => (
        <article className="border-t border-border py-3" key={v.revision_id}>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex min-h-[44px] min-w-0 items-center gap-2 font-medium lg:min-h-0">
              {(v.published_job_id || (v.can_start && canStart)) && (
                <input
                  type="checkbox"
                  checked={marked(v)}
                  disabled={start.isPending || excel.isPending}
                  onChange={(e) => setChoices({ ...choices, [v.revision_id]: e.target.checked })}
                />
              )}
              <span className="break-all">{v.filename}</span>
            </label>
            <span className="text-muted">{state(v)}</span>
          </div>
          {v.published_job_id && <Estimate {...props} volume={v} />}
        </article>
      ))}
    </section>
  );
}
