import { formatElevation } from '@/lib/cad/building3d-geometry';
import { priorities } from '@/lib/cad/review-groups';
import type { LevelSelection, SiteReviewGroup } from '@/lib/cad/site-review-groups';

export function SiteReviewQueue({
  groups,
  onSelect,
}: {
  groups: SiteReviewGroup[];
  onSelect: LevelSelection;
}) {
  if (!groups.length) return null;
  return (
    <details className="border-b border-border p-3 text-xs">
      <summary className="cursor-pointer py-2 text-sm font-medium">
        Очередь проверки · {groups.length} узлов
      </summary>
      <p className="text-muted">
        Сверяйте каждый экземпляр отдельно. Переход к уровню не означает принятия.
      </p>
      {groups.map(({ sample, typical, exceptions }, index) => (
        <details key={index} className="border-t border-border py-2">
          <summary className="cursor-pointer [overflow-wrap:anywhere]">
            <span className="block text-muted">
              {priorities[sample.priority]} · {sample.item.row.grid ?? 'без сетки'}
            </span>
            {sample.cause} · {sample.item.row.label} · вид {sample.item.row.slab_view}
            <span className="block">
              Повторов: {typical.length - 1} · исключений: {exceptions.length}
            </span>
          </summary>
          {[...typical, ...exceptions].map(({ item: { row, id, detail } }, i) => (
            <button
              type="button"
              key={i}
              onClick={() => onSelect(row, id)}
              className="block min-h-[var(--h-ctl)] w-full cursor-pointer py-2 text-left hover:bg-surface-muted"
            >
              <span className="text-accent">
                {i === 0 ? 'Образец' : i < typical.length ? 'Повтор' : 'Исключение'} · {row.label} ·{' '}
                {formatElevation(row.top_mm)} м
              </span>
              <span className="block">
                Плита {row.slab_view} {row.vertical_view && `· вертикали ${row.vertical_view}`}{' '}
                {id && `· опора ${id}`}
              </span>
              <span className="block text-muted">{detail}</span>
              {row.note && <span className="block">{row.note}</span>}
            </button>
          ))}
        </details>
      ))}
    </details>
  );
}
