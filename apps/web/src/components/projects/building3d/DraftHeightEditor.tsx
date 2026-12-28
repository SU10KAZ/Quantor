'use client';

import {
  editCadDraftHeights,
  type CadBuildingMasksRead,
  type CadDraftHeightEdit,
  type CadDraftHeightsRead,
  type CadDraftLevelHeightRead,
  type CadSiteDraftRead,
  type CadSiteLevelRead,
  type CadSiteViewRead,
} from '@quantor/api-client';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { Button } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { cadErrorText } from '@/lib/cad/errors';
import { siteKey } from '@/lib/cad/mask-site';
import { extractCode, extractMessage } from '@/lib/errors';
import { unwrap } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';

import { modelSelect } from './model-select';

interface Props {
  projectId: string;
  draft: CadSiteDraftRead;
  row: CadSiteLevelRead;
  state: CadDraftLevelHeightRead;
  heights: CadDraftHeightsRead;
  onRebuild: () => void;
  /** Есть несохранённый ввод; при закрытии формы - `false`. */
  onDirtyChange?: (dirty: boolean) => void;
}

type Parts = CadSiteViewRead['verticals_m'];

/** Номера относятся к контурам исходного вида, а не к отсортированным мешам 3D. */
function PartPicker({
  parts,
  selected,
  toggle,
  state,
}: {
  parts: Parts;
  selected: number[];
  toggle: (index: number) => void;
  state: CadDraftLevelHeightRead;
}) {
  let left = Infinity,
    bottom = Infinity,
    right = -Infinity,
    top = -Infinity;
  for (const part of parts) {
    for (const [x, y] of part[0] ?? []) {
      left = Math.min(left, x);
      right = Math.max(right, x);
      bottom = Math.min(bottom, y);
      top = Math.max(top, y);
    }
  }
  const pad = Math.max(right - left, top - bottom) * 0.03;
  return (
    <div className="space-y-1">
      <svg
        className="h-48 w-full rounded border border-border bg-bg"
        aria-label="Контуры стен и колонн"
        viewBox={`${left - pad} ${-top - pad} ${right - left + 2 * pad} ${top - bottom + 2 * pad}`}
      >
        {parts.map((part, i) => (
          <path
            key={i}
            d={part.map((ring) => `M${ring.map(([x, y]) => `${x} ${-y}`).join('L')}Z`).join(' ')}
            fillRule="evenodd"
            className={
              selected.includes(i)
                ? 'cursor-pointer text-accent'
                : 'cursor-pointer text-muted hover:text-accent'
            }
            fill="currentColor"
            stroke="currentColor"
            strokeWidth={selected.includes(i) ? 4 : 1.5}
            vectorEffect="non-scaling-stroke"
            onClick={() => toggle(i)}
          >
            <title>Контур {i + 1}</title>
          </path>
        ))}
      </svg>
      <div className="grid max-h-32 grid-cols-2 gap-1 overflow-y-auto">
        {parts.map((_, i) => (
          <label key={i} className="flex min-h-8 cursor-pointer items-center gap-1 max-md:min-h-11">
            <input type="checkbox" checked={selected.includes(i)} onChange={() => toggle(i)} />№
            {i + 1} · {state.parts_mm[String(i)] ?? state.height_mm ?? '—'}
          </label>
        ))}
      </div>
      Выбрано: {selected.length} из {parts.length}
    </div>
  );
}

export function DraftHeightEditor({
  projectId,
  draft,
  row,
  state,
  heights,
  onRebuild,
  onDirtyChange,
}: Props) {
  const client = useQueryClient();
  const canEdit = useHasPermission('project.update');
  const [picked, setPicked] = useState(false);
  const [indices, setIndices] = useState<number[]>([]);
  const [height, setHeight] = useState('');
  const [depth, setDepth] = useState(String(state.thickness_mm ?? ''));
  const [source, setSource] = useState('');
  const dirty =
    height !== '' ||
    source !== '' ||
    depth !== String(state.thickness_mm ?? '') ||
    (picked && indices.length > 0);
  useEffect(() => {
    onDirtyChange?.(dirty);
    return () => onDirtyChange?.(false);
  }, [dirty, onDirtyChange]);
  const key = siteKey(row);
  const queryKey = ['cad-building3d', projectId, 'masks'];
  const parts = row.vertical_view ? (draft.site.views[row.vertical_view]?.verticals_m ?? []) : [];
  const save = useMutation({
    mutationFn: async (body: CadDraftHeightEdit) =>
      unwrap(
        await editCadDraftHeights({
          throwOnError: true,
          path: { project_id: projectId },
          body,
        }),
      ),
    onSuccess: async (data) => {
      await client.cancelQueries({ queryKey });
      client.setQueryData<CadBuildingMasksRead>(queryKey, (old) => {
        const current = old?.draft_heights?.[draft.key];
        if (!old || current?.inputs_sha256 !== data.inputs_sha256 || current.version > data.version)
          return old;
        return { ...old, draft_heights: { ...old.draft_heights, [draft.key]: data } };
      });
      onRebuild();
    },
  });
  const body = {
    inputs_sha256: heights.inputs_sha256,
    previous_version: heights.version,
    job_id: draft.site.job_id,
    level: key,
  };
  const changeDepth = !picked && !!depth && Number(depth) !== state.thickness_mm;
  const candidate = state.suggested_mm;
  const nextDepth =
    state.next_thickness_mm ??
    (candidate && state.next_top_mm !== null ? state.next_top_mm - row.top_mm - candidate : null);
  const alternatives = row.height_evidence?.clear_mm ?? [];
  const assigned = Object.keys(state.parts_mm).length;
  const conflict = extractCode(save.error) === 'CAD_RESULT_NOT_READY';
  return (
    <section
      aria-label="Высоты пробной сборки"
      className="space-y-2 border-b border-border p-3 text-xs"
    >
      <h4 className="text-sm font-semibold">Высоты и плита · мм</h4>
      {!!parts.length && (
        <p>
          Стены и колонны:{' '}
          {state.height_mm ?? (candidate ? `${candidate} мм · пробная высота` : 'не задано')}
          {state.manual ? ' · вручную' : state.height_mm ? ' · по сборке' : ''}
          {!!assigned && ` · отдельных правок: ${assigned}`}
        </p>
      )}
      {state.suggested_thickness_mm && (
        <p className="text-warning">
          Пробная толщина плиты: {state.suggested_thickness_mm} мм. На планах ниже и выше толщина
          совпадает, шаг этажей проверен по ведомости и разрезам.
        </p>
      )}
      {candidate !== null && state.next_top_mm !== null && nextDepth !== null && (
        <p>
          До низа следующей плиты: {state.next_top_mm} − {row.top_mm} − {nextDepth} ={' '}
          <strong>{candidate} мм</strong>.{' '}
          {state.next_thickness_mm === null && 'Толщина следующей плиты пробная.'}
        </p>
      )}
      {state.next_label && nextDepth === null && (
        <p className="text-warning">Для расчёта задайте толщину на уровне «{state.next_label}».</p>
      )}
      {row.height_evidence && (candidate === null || alternatives.length > 1) && (
        <p className="text-warning">
          {alternatives.length
            ? `Высоты по разрезам: ${alternatives.join(' / ')} мм.`
            : 'Отметки требуют сверки с ведомостью и разрезом.'}{' '}
          См. «Проверка и источники».
        </p>
      )}
      {state.height_mm === null && candidate !== null && (
        <p className="text-warning">
          Только гипотеза. Проверьте по разрезу, какие конструкции доходят до этой плиты.
        </p>
      )}
      {state.source && <p className="break-words">Последняя правка: {state.source}</p>}
      {!canEdit ? (
        <p>
          Толщина плиты: {state.thickness_mm ?? 'не задана'}. Для правок нужны права редактора
          проекта.
        </p>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({
              ...body,
              action: 'apply',
              height_mm: height ? Number(height) : null,
              thickness_mm: changeDepth ? Number(depth) : null,
              parts: picked ? indices : null,
              source,
            });
          }}
        >
          <fieldset disabled={save.isPending} className="min-w-0 space-y-2">
            {!!parts.length && (
              <select
                aria-label="Область правки"
                className={`${modelSelect} w-full`}
                value={picked ? 'parts' : 'all'}
                onChange={(e) => {
                  setPicked(e.target.value === 'parts');
                  setHeight('');
                }}
              >
                <option value="all">Весь этаж</option>
                <option value="parts" disabled={!state.thickness_mm}>
                  Выбранные конструкции
                </option>
              </select>
            )}
            {picked && (
              <PartPicker
                parts={parts}
                selected={indices}
                state={state}
                toggle={(i) =>
                  setIndices((prev) =>
                    prev.includes(i) ? prev.filter((n) => n !== i) : [...prev, i],
                  )
                }
              />
            )}
            {!picked && (
              <div className="grid gap-1">
                <span>Толщина плиты этого уровня, мм</span>
                <ClearableInput
                  label="Толщина плиты этого уровня, мм"
                  onClear={() => setDepth('')}
                  type="number"
                  inputMode="numeric"
                  min={1}
                  max={10000}
                  required
                  value={depth}
                  placeholder="Не определена"
                  onChange={(e) => setDepth(e.target.value)}
                />
                <span className="text-muted">Влияет на высоту этажа ниже.</span>
              </div>
            )}
            {!picked && state.suggested_thickness_mm && (
              <Button
                compact
                type="button"
                onClick={() => setDepth(String(state.suggested_thickness_mm))}
              >
                Подставить толщину {state.suggested_thickness_mm} мм
              </Button>
            )}
            {!!parts.length && (
              <>
                <div className="grid gap-1">
                  <span>Высота стен и колонн, мм</span>
                  <ClearableInput
                    label="Высота стен и колонн, мм"
                    onClear={() => setHeight('')}
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={state.next_thickness_mm ? (candidate ?? 100000) : 100000}
                    required={picked}
                    value={height}
                    placeholder={picked ? 'Укажите высоту' : String(state.height_mm ?? 'Не задана')}
                    onChange={(e) => setHeight(e.target.value)}
                  />
                </div>
                {candidate !== null && (
                  <Button compact type="button" onClick={() => setHeight(String(candidate))}>
                    Подставить {candidate} мм
                  </Button>
                )}
                {!picked && assigned > 0 && height && (
                  <p className="text-warning">Общая высота заменит правки отдельных контуров.</p>
                )}
                {!state.thickness_mm && (
                  <p>Для выбора отдельных контуров сначала сохраните толщину плиты.</p>
                )}
              </>
            )}
            <ClearableInput
              label="Источник правки"
              onClear={() => setSource('')}
              placeholder="Источник, например разрез А–А"
              value={source}
              maxLength={256}
              onChange={(e) => setSource(e.target.value)}
            />
            <p className="text-muted">
              Правка видна команде только в пробной сборке. В объёмы не входит.
            </p>
            <div className="flex flex-wrap gap-1">
              <Button
                variant="primary"
                type="submit"
                disabled={(!height && !changeDepth) || (picked && indices.length === 0) || conflict}
              >
                Перестроить
              </Button>
              {state.can_undo && (
                <Button
                  type="button"
                  disabled={conflict}
                  onClick={() => save.mutate({ ...body, action: 'undo' })}
                >
                  Отменить правку
                </Button>
              )}
            </div>
          </fieldset>
          {save.isError && (
            <p role="alert" className="mt-2 text-danger">
              {extractMessage(save.error) || cadErrorText(save.error)}
            </p>
          )}
          {conflict && (
            <Button type="button" onClick={() => void client.invalidateQueries({ queryKey })}>
              Обновить модель
            </Button>
          )}
        </form>
      )}
    </section>
  );
}
