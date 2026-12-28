import type { CadVolumeViewRead } from '@quantor/api-client';
import { useState } from 'react';

import { ClearableInput } from '@/components/ui/ClearableInput';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { priorities } from '@/lib/cad/review-groups';
import type { LevelSelection, SiteReviewGroup } from '@/lib/cad/site-review-groups';

import { SiteReviewSheet } from './SiteReviewSheet';

type Finding = SiteReviewGroup['sample'];
interface IQueueProps {
  groups: SiteReviewGroup[];
  onSelect: LevelSelection;
  onOpen: (page: number, revision?: string) => void;
  origins?: ReadonlyMap<string, CadVolumeViewRead>;
  source: {
    projectId?: string;
    revision: string;
    job: string;
    masks: string;
    inputs?: string;
    trial: boolean;
  };
}
const steps: Record<string, string> = {
  grid: 'Сопоставьте марки и расстояния хотя бы по трём осям. Укажите корпус, направление осей и масштаб.',
  level: 'Сопоставьте план и уровень в 3D. Укажите пропущенный лист, этаж или неверную привязку.',
  slab: 'На плане и в узле найдите толщину плиты. Запишите толщину в мм, границы участка и проёмы.',
  vertical:
    'Проверьте, пересекает ли разрез контур. Запишите оси, низ и верх стены или колонны в мм. Учитывайте нижнюю грань плиты и промежуточные опоры.',
  support:
    'Сверьте контур опоры с плитой сверху и снизу. Укажите недостающий участок контакта или вырез.',
};
function guide({ item, priority }: Finding) {
  if (priority === 6)
    return 'Проверьте один экземпляр по плану и разрезу. Отдельно запишите отличия повторов.';
  if (priority === 5)
    return 'Проверьте замечание по исходному листу. Укажите вид, оси и ожидаемую геометрию.';
  if (priority === 1 && item.row.height_evidence)
    return 'На разрезе найдите отметку следующего перекрытия. Запишите отдельно верх плиты и её толщину в мм.';
  return steps[item.type] ?? steps.level;
}
const keyOf = ({ item: { row, id, type }, cause, variant }: Finding) =>
  JSON.stringify([
    row.grid,
    row.zone,
    row.slab_view,
    row.top_mm,
    row.vertical_view,
    id,
    type,
    cause,
    variant,
  ]);
const action =
  'min-h-11 cursor-pointer rounded-md border border-border px-3 py-2 text-left text-accent hover:bg-surface-muted';
const field = 'w-full min-h-11 rounded-md border border-border bg-surface px-2 text-base';
const outcomes = {
  pending: 'К проверке',
  same: 'Совпало',
  change: 'Нужна правка',
  missing: 'Нет данных',
};
type Entry = { result: keyof typeof outcomes; note: string };
const blank: Entry = { result: 'pending', note: '' };
export function SiteReviewQueue({ groups, onSelect, onOpen, origins, source }: IQueueProps) {
  const [entries, setEntries] = useState<Record<string, Entry>>({});
  const [selected, setSelected] = useState('');
  const [pages, setPages] = useState<Record<string, number>>({});
  const [filter, setFilter] = useState('all');
  const [topic, setTopic] = useState('all');
  if (!groups.length) return null;
  const entry = (f: Finding) => entries[keyOf(f)] ?? blank;
  const change = (f: Finding, value: Entry) =>
    setEntries((prev) => ({ ...prev, [keyOf(f)]: value }));
  const status = (f: Finding) => (entry(f).note.trim() ? entry(f).result : 'pending');
  const all = groups.flatMap((g) => [...g.typical, ...g.exceptions]);
  const count = all.filter((f) => status(f) !== 'pending').length;
  function links(f: Finding) {
    const row = f.item.row;
    const pages = new Map<string, { page: number; revision?: string; label: string }>();
    function add(view: string) {
      const origin = origins?.get(view);
      if (origins && !origin) return;
      const page = Number((origin?.view ?? view).split('.')[0]);
      if (!Number.isSafeInteger(page) || page < 1) return;
      pages.set(JSON.stringify([origin?.revision_id, page]), {
        page,
        revision: origin?.revision_id,
        label: 'План',
      });
    }
    add(row.slab_view);
    if (row.vertical_view) add(row.vertical_view);
    // Для сборного вида без явной ревизии разреза ссылка может открыть другой том.
    if (!origins)
      for (const page of row.height_evidence?.pages ?? []) {
        if (Number.isSafeInteger(page) && page > 0)
          pages.set('s' + page, { page, label: 'Разрез' });
      }
    return [...pages.values()];
  }
  function save() {
    const tasks = all.map((f) => ({
      cause: f.cause,
      category: f.item.type,
      detail: f.item.detail,
      action: guide(f),
      level: f.item.row,
      support: f.item.id,
      pages: links(f),
      reviewedPage: links(f)[pages[keyOf(f)] ?? 0] ?? null,
      result: status(f),
      note: entry(f).note.trim(),
      accepted: false,
    }));
    const blob = new Blob(
      [JSON.stringify({ schema: 'quantor.review.notes.v1', source, tasks }, null, 2)],
      { type: 'application/json' },
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'quantor-review.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  const visible = (f: Finding) =>
    (topic === 'all' || String(f.priority) === topic) && (filter === 'all' || status(f) === filter);
  return (
    <details className="border-b border-border p-3 text-xs [overflow-wrap:anywhere]">
      <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium">
        Что проверить вручную · {all.length - count} из {all.length}
      </summary>
      <p className="mb-2 text-muted">
        Выберите узел и нажмите «Лист и 3D». Сверьте замечание под листом и запишите решение.
        Сверяйте повторы отдельно. Записи действуют до смены сборки или закрытия экрана. Выгрузите
        их перед уходом. Они не меняют модель и ВОР.
      </p>
      <div className="grid gap-2">
        <select
          aria-label="Вид проверки"
          className={field}
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
        >
          <option value="all">Все причины</option>
          {priorities.map(
            (title, i) =>
              all.some((f) => f.priority === i) && (
                <option key={i} value={i}>
                  {title}
                </option>
              ),
          )}
        </select>
        <select
          aria-label="Показать по результату"
          className={field}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="all">Все результаты</option>
          {Object.entries(outcomes).map(([v, l]) => (
            <option key={v} value={v}>
              {l} · {all.filter((f) => status(f) === v).length}
            </option>
          ))}
        </select>
        <button type="button" className={action} onClick={save}>
          Скачать журнал зоны · JSON
        </button>
        <p aria-live="polite">
          Показано {all.filter(visible).length} · записано {count} из {all.length}
        </p>
      </div>
      {groups.map(({ sample, typical, exceptions }) => {
        const members = [...typical, ...exceptions];
        if (!members.some(visible)) return null;
        return (
          <details key={keyOf(sample)} className="border-t border-border py-2">
            <summary className="min-h-11 cursor-pointer py-2">
              <span className="block text-muted">
                {priorities[sample.priority]} · {sample.item.row.grid ?? 'без сетки'}
              </span>
              {sample.cause} · {members.filter(visible).length} из {members.length}
            </summary>

            {members.map((f, i) => {
              if (!visible(f)) return null;
              const { row, id, detail } = f.item;
              const current = entry(f);
              return (
                <div key={keyOf(f)} className="grid gap-2 border-b border-border py-3">
                  <button
                    type="button"
                    aria-expanded={selected === keyOf(f)}
                    className={action}
                    onClick={() => {
                      setSelected(selected === keyOf(f) ? '' : keyOf(f));
                      onSelect(row, id);
                    }}
                  >
                    {i === 0 ? 'Образец' : i < typical.length ? 'Повтор' : 'Исключение'} ·{' '}
                    {row.label} · {formatElevation(row.top_mm)} м · Лист и 3D
                  </button>
                  {selected === keyOf(f) && (
                    <>
                      <h4 className="text-sm font-semibold">1. Лист</h4>
                      <SiteReviewSheet
                        pages={links(f)}
                        revision={source.revision}
                        index={pages[keyOf(f)] ?? 0}
                        onChange={(i) => {
                          if (i === (pages[keyOf(f)] ?? 0)) return;
                          setPages((prev) => ({ ...prev, [keyOf(f)]: i }));
                          if (status(f) !== 'pending')
                            change(f, { note: current.note, result: 'pending' });
                        }}
                        onOpen={onOpen}
                      />
                      <h4 className="text-sm font-semibold">2. Замечание</h4>
                      <div className="rounded-md bg-surface-muted p-3 text-sm">
                        <strong>{f.cause}</strong>
                        <p>{guide(f)}</p>
                      </div>
                      <span>
                        Плита {row.slab_view}{' '}
                        {row.vertical_view && ' · вертикали ' + row.vertical_view}{' '}
                        {id && ' · опора ' + id}
                      </span>
                      <span className="text-muted">{detail}</span>
                      {row.note && <span>{row.note}</span>}
                      {origins && row.height_evidence && (
                        <span>Уточните том разреза по штампу.</span>
                      )}
                      <h4 className="text-sm font-semibold">3. Решение</h4>
                      <span className="text-muted">
                        Укажите основание и выберите результат для этого экземпляра.
                      </span>
                      <ClearableInput
                        className={field}
                        label="Лист, оси и результат"
                        placeholder="Лист, оси и результат"
                        maxLength={500}
                        value={current.note}
                        onClear={() => change(f, blank)}
                        onChange={(e) => change(f, { note: e.target.value, result: 'pending' })}
                      />
                      <select
                        aria-label="Результат сверки"
                        className={field}
                        value={status(f)}
                        disabled={!current.note.trim()}
                        onChange={(e) =>
                          change(f, { ...current, result: e.target.value as Entry['result'] })
                        }
                      >
                        {Object.entries(outcomes).map(([v, l]) => (
                          <option value={v} key={v}>
                            {l}
                          </option>
                        ))}
                      </select>
                    </>
                  )}
                </div>
              );
            })}
          </details>
        );
      })}
    </details>
  );
}
