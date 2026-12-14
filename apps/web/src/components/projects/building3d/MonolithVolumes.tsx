'use client';

import type { CadMonolithVolumeRead } from '@quantor/api-client';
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

interface Props {
  projectId: string;
  onOpen: (revision: string, page: number) => void;
}

const fmt = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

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
  return (
    <div className="my-2 space-y-2">
      <p className="font-medium">
        {data.subtotal_m3 === null ? 'Объём не определён' : `${fmt.format(data.subtotal_m3)} м³`}
        {' · '}
        {data.mode === 'floor_assembly' ? 'По этажам' : 'По отдельным планам'}
      </p>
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
                    <Button compact onClick={() => onOpen(volume.revision_id, r.page)}>
                      {r.view}
                    </Button>
                  </td>
                  <td className="px-2">{r.floor === null ? '—' : `${r.grid} / ${r.floor}`}</td>
                  <td className="px-2">{r.top_mm}</td>
                  <td className="px-2">{r.thickness_mm}</td>
                  <td className="px-2">{r.holes}</td>
                  <td className="px-2">{fmt.format(r.area_m2)}</td>
                  <td className="px-2">{fmt.format(r.volume_m3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {excluded.length > 0 && (
        <details>
          <summary className="cursor-pointer text-warning">
            Вне расчёта: {excluded.length} · причины
          </summary>
          {excluded.map(([view, reason]) => (
            <p className="my-1" key={view}>
              <Button
                compact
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
    <section className="min-h-0 flex-1 overflow-auto p-4 text-sm md:p-6">
      <h1 className="text-lg font-semibold">Монолит · базовые плиты</h1>
      <p className="my-2 max-w-4xl text-muted">
        Предварительный расчёт. Для отдельных планов считаем один экземпляр с постоянной толщиной по
        марке. Отверстия вычитаются по внутренним кольцам. Проверьте стыки, повторы и границы зон.
        Стены, колонны, фундаменты, балки, капители, лестницы и парапеты в объём не входят.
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
        <label>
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
            <label className="flex min-w-0 items-center gap-2 font-medium">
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
