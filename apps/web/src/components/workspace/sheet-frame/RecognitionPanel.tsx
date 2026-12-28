'use client';

import type { RegionRead } from '@quantor/api-client';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { IconEye, IconEyeOff } from '@/components/ui/icons';
import { blockType } from '@/lib/format';

interface IRecognitionPanelProps {
  counts: Record<string, number>;
  hiddenTypes: ReadonlySet<string>;
  onToggleType: (type: string) => void;
  regions: readonly RegionRead[];
  search: string;
  onSearch: (value: string) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export const RecognitionPanel: FC<IRecognitionPanelProps> = ({
  counts,
  hiddenTypes,
  onToggleType,
  regions,
  search,
  onSearch,
  selectedId,
  onSelect,
}) => {
  // Распознавание — необязательный слой: у обычного PDF разметки нет и не должно быть.
  // Это не ошибка и не повод требовать распознанный пакет, поэтому вместо пустых
  // фильтров показываем одно честное объяснение.
  if (regions.length === 0) {
    return (
      <p className="px-[var(--s-4)] py-[var(--s-5)] text-xs text-muted">
        Для этого PDF нет импортированной разметки распознавания. Просмотр и ручной обмер работают и
        без неё.
      </p>
    );
  }

  const query = search.trim().toLowerCase();
  const filtered = query
    ? regions.filter(
        (region) =>
          region.external_block_id.toLowerCase().includes(query) ||
          region.block_type.toLowerCase().includes(query),
      )
    : regions;

  return (
    <div className="flex flex-col">
      <p className="px-[var(--s-4)] pt-[var(--s-4)] pb-[var(--s-2)] text-micro tracking-[0.06em] text-muted uppercase">
        Типы областей
      </p>

      <div className="flex flex-col gap-[var(--s-2)] px-[var(--s-4)] pb-[var(--s-4)]">
        {Object.entries(counts).map(([type, count]) => {
          const hidden = hiddenTypes.has(type);
          const Icon = hidden ? IconEyeOff : IconEye;

          return (
            <button
              key={type}
              type="button"
              onClick={() => onToggleType(type)}
              aria-pressed={!hidden}
              className={cx(
                'flex items-center gap-[var(--s-3)] text-xs transition-opacity',
                hidden && 'opacity-45',
              )}
            >
              <span
                aria-hidden="true"
                className="h-[11px] w-[11px] flex-none rounded-[3px] border-[1.5px]"
                style={{
                  borderColor: `var(--region-${type})`,
                  background: `var(--region-${type})`,
                }}
              />
              <span className="flex-1 text-left">{blockType(type)}</span>
              <span className="tabular text-micro text-muted">{count}</span>
              <Icon width={13} height={13} className="text-muted" />
            </button>
          );
        })}
      </div>

      <div className="px-[var(--s-4)] pb-[var(--s-3)]">
        <input
          value={search}
          onChange={(event) => onSearch(event.target.value)}
          placeholder="Поиск по block_id"
          aria-label="Поиск области"
          className="h-[var(--h-ctl-ws)] w-full rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-xs"
        />
      </div>

      <div className="flex flex-col">
        {filtered.map((region) => (
          <button
            key={region.id}
            type="button"
            onClick={() => onSelect(region.id)}
            className={cx(
              'flex h-[var(--h-row-region)] items-center gap-[var(--s-3)] px-[var(--s-4)] text-left text-xs transition-colors',
              region.id === selectedId
                ? 'bg-accent-soft text-text'
                : 'text-muted hover:bg-surface-muted hover:text-text',
            )}
          >
            <span
              aria-hidden="true"
              className="h-[8px] w-[8px] flex-none rounded-[2px]"
              style={{ background: `var(--region-${region.block_type})` }}
            />
            <span className="min-w-0 flex-1 truncate">
              {region.ordinal ? `#${region.ordinal} · ` : ''}
              {blockType(region.block_type)}
            </span>
            <span className="mono flex-none text-micro text-muted">
              {region.external_block_id.slice(0, 10)}
            </span>
          </button>
        ))}

        {filtered.length === 0 && (
          <p className="px-[var(--s-4)] py-[var(--s-3)] text-xs text-muted">
            {regions.length === 0 ? 'На листе нет распознанных областей.' : 'Ничего не найдено.'}
          </p>
        )}
      </div>
    </div>
  );
};
