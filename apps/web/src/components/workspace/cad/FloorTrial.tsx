'use client';

import {
  reviewCadFloorTrial,
  type CadFloorCheckRead,
  type ReadCadFloorCheckData,
} from '@quantor/api-client';
import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';

import { Button } from '@/components/ui';
import { useHasPermission } from '@/lib/session';

interface ITrialProps {
  projectId: string;
  query: ReadCadFloorCheckData['query'];
  data: CadFloorCheckRead;
  candidate: boolean;
  onRun: () => void;
  onToggle: () => void;
  refresh: () => void;
}

const message = {
  shared_view: 'План общий для нескольких этажей. Отдельная правка заблокирована.',
  conflict: 'Сначала проверьте противоречие с текстом или разрезом.',
  no_change: 'Точных дублей одного класса и подходящих краевых выступов нет.',
  rejected: 'Проба отклонена: качество ухудшилось или нет улучшения.',
  review: 'Вариант для проверки инженером. Решение сохраняется отдельно от контуров и объёмов.',
};

const fraction = new Intl.NumberFormat('ru-RU', { maximumSignificantDigits: 8 });
const metric = (n: number | null | undefined) => (n == null ? '—' : fraction.format(n));

export function FloorTrial({
  projectId,
  query,
  data,
  candidate,
  onRun,
  onToggle,
  refresh,
}: ITrialProps) {
  const { trial } = data;
  const [comment, setComment] = useState('');
  const canEdit = useHasPermission('project.update');
  const save = useMutation({
    mutationFn: async (approved: boolean) => {
      if (!trial?.candidate_sha256) throw new Error('Нет кандидата');
      const { revision_id, publication_id, inputs_sha256, grid, floor, direction } = query;
      return reviewCadFloorTrial({
        path: { project_id: projectId },
        throwOnError: true,
        body: {
          revision_id,
          publication_id,
          inputs_sha256,
          grid,
          floor,
          direction,
          candidate_sha256: trial.candidate_sha256,
          approved,
          comment: comment.trim(),
          previous_version: trial.decision?.version ?? 0,
        },
      });
    },
    onSuccess: refresh,
  });
  if (!trial)
    return (
      <div className="space-y-2 border-t border-border pt-3">
        <p>
          Проверить на копии точные дубли и выходы стен и колонн до 1 мм с потерей площади не более
          0,1 %. Сверить с доступными соседними этажами.
        </p>
        <Button compact onClick={onRun}>
          Проверить пробную правку
        </Button>
      </div>
    );
  return (
    <div className="space-y-2 border-t border-border pt-3 tabular-nums">
      <h4 className="font-semibold">Пробная пересборка</h4>
      <p>{message[trial.status]}</p>
      {trial.outside_count !== null && (
        <>
          <p>
            Снято дублей: {trial.removed_ids.length} · подрезано: {trial.trimmed_ids.length}
          </p>
          <p>
            Выходы: {data.outside_count} → {trial.outside_count} ·{' '}
            {metric(data.layers.find((l) => l.kind === 'outside')?.area_m2)} →{' '}
            {metric(trial.outside_m2)} м²
          </p>
          {(['below', 'above'] as const).map((direction) => {
            const direct = query.direction === direction;
            const before = direct ? data.vertical_iou : trial.opposite_iou_before;
            const after = direct ? trial.vertical_iou : trial.opposite_iou_after;
            return (
              <p key={direction}>
                Совпадение стен и колонн {direction === 'above' ? 'сверху' : 'снизу'}:{' '}
                {before === null ? 'нет сравнения' : `${metric(before)} → ${metric(after)}`}
              </p>
            );
          })}
          <details>
            <summary className="cursor-pointer">Изменённые элементы</summary>
            {trial.removed_ids.length > 0 && <p>Дубли: {trial.removed_ids.join(', ')}</p>}
            {trial.trimmed_ids.length > 0 && <p>Подрезаны: {trial.trimmed_ids.join(', ')}</p>}
          </details>
        </>
      )}
      {trial.status === 'review' && (
        <>
          <Button compact aria-pressed={candidate} onClick={onToggle}>
            {candidate ? 'Показать исходный план' : 'Показать кандидата'}
          </Button>
          {trial.decision && (
            <p>
              Решение №{trial.decision.version}:{' '}
              {trial.decision.approved ? 'одобрено' : 'отклонено'} · {trial.decision.comment}
            </p>
          )}
          {candidate && canEdit && (
            <>
              <textarea
                aria-label="Обоснование решения"
                className="w-full rounded border border-border p-2"
                maxLength={1000}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Обоснование решения"
              />
              <div className="flex flex-wrap gap-2">
                {[true, false].map((approve) => (
                  <Button
                    compact
                    key={String(approve)}
                    disabled={save.isPending || !comment.trim()}
                    onClick={() => save.mutate(approve)}
                  >
                    {approve ? 'Одобрить пробу' : 'Отклонить'}
                  </Button>
                ))}
              </div>
              {save.isError && (
                <p role="alert">
                  Решение не записано. Проверьте права и{' '}
                  <button type="button" className="underline" onClick={refresh}>
                    обновите проверку
                  </button>
                  .
                </p>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
