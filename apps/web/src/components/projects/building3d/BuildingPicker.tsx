import type { CadBuildingMasksRead } from '@quantor/api-client';
import type { FC } from 'react';

import { modelSelect } from './model-select';

interface IBuildingPickerProps {
  readonly masks: Pick<CadBuildingMasksRead, 'assemblies' | 'drafts' | 'site'>;
  /** Корпус связки томов из адреса; один том - `null`. */
  readonly assembly: string | null;
  readonly onAssembly: (grid: string | null) => void;
  /** Показана сборка объекта, у неё бывают черновики. */
  readonly hasSite: boolean;
  readonly draft: string | null;
  readonly onDraft: (key: string | null) => void;
}

/** Из чего собрана модель по листам КР: связка томов и черновик сборки. */
export const BuildingPicker: FC<IBuildingPickerProps> = ({
  masks,
  assembly,
  onAssembly,
  hasSite,
  draft,
  onDraft,
}) => {
  const assemblies = masks.assemblies ?? [];
  const drafts = masks.drafts ?? [];
  return (
    <>
      {assemblies.length > 0 && (
        <select
          aria-label="Источники"
          className={`${modelSelect} w-full`}
          value={assembly ?? ''}
          onChange={(event) => onAssembly(event.target.value || null)}
        >
          <option value="">Один том</option>
          {assemblies.map(({ grid, levels }) => (
            <option key={grid} value={grid}>
              Несколько томов, корпус {grid}, {levels.length} ур.
            </option>
          ))}
        </select>
      )}
      {hasSite && assembly === null && drafts.length > 0 && (
        <select
          aria-label="Сборка"
          className={`${modelSelect} w-full`}
          value={draft ?? ''}
          onChange={(event) => onDraft(event.target.value || null)}
        >
          {masks.site && <option value="">Общая модель</option>}
          {drafts.map(({ key, title }) => (
            <option key={key} value={key}>
              {title}
            </option>
          ))}
        </select>
      )}
    </>
  );
};
