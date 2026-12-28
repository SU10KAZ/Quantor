'use client';

import { useEffect, useRef, type FC, type ReactNode } from 'react';

import type { CadWetRoomRead } from '@quantor/api-client';

import { StatusBadge, cx } from '@/components/ui';

import { formatArea, roomLabel } from './wet-texts';

interface IWetRowProps {
  title: string;
  /** Величина справа; `null` - показывать нечего. */
  value: string | null;
  state: ReactNode;
  problems?: readonly string[];
  selected: boolean;
  onSelect: () => void;
  children?: ReactNode;
}

/**
 * Строка списка: щелчок показывает место на плане и раскрывает карточку. Выбрали на плане - список
 * подъезжает к строке сам.
 */
export const WetRow: FC<IWetRowProps> = ({
  title,
  value,
  state,
  problems = [],
  selected,
  onSelect,
  children,
}) => {
  const item = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (selected) void item.current?.scrollIntoView?.({ block: 'nearest' });
  }, [selected]);

  return (
    <li
      ref={item}
      aria-label={title}
      className={cx(
        'flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border p-[var(--s-3)]',
        selected ? 'border-accent' : 'border-border',
      )}
    >
      <button
        type="button"
        aria-pressed={selected}
        aria-label={`Показать на плане: ${title}`}
        onClick={onSelect}
        className="flex min-h-[28px] w-full min-w-0 flex-wrap items-center justify-between gap-x-[var(--s-3)] gap-y-[var(--s-1)] text-left max-md:min-h-[44px]"
      >
        <span className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{title}</span>
        <span className="flex items-center gap-[var(--s-3)] text-xs">
          {value !== null && <span className="whitespace-nowrap">{value}</span>}
          {state}
        </span>
      </button>
      {problems.map((text) => (
        <p key={text} className="text-xs text-warning [overflow-wrap:anywhere]">
          {text}
        </p>
      ))}
      {children}
    </li>
  );
};

const stateOf = (room: CadWetRoomRead): ReactNode => {
  if (room.conflict) return <StatusBadge tone="danger">дважды</StatusBadge>;
  if (room.previous !== null) return <StatusBadge tone="warning">изменилось</StatusBadge>;
  if (room.decision === 'excluded') return <StatusBadge tone="neutral">исключено</StatusBadge>;
  if (room.decision === null) return <StatusBadge tone="warning">не проверено</StatusBadge>;
  if (room.template_id === null && room.room_class !== 'disputed') {
    return <StatusBadge tone="warning">без состава</StatusBadge>;
  }
  return <StatusBadge tone="success">принято</StatusBadge>;
};

interface IWetRoomRowProps extends Pick<IWetRowProps, 'problems' | 'selected' | 'onSelect'> {
  room: CadWetRoomRead;
  children?: ReactNode;
}

/** Помещение: пол (а у принятого - вместе с заводом на стены) и состояние решения. */
export const WetRoomRow: FC<IWetRoomRowProps> = ({ room, ...row }) => (
  <WetRow
    title={roomLabel(room)}
    value={formatArea(room.total_m2 ?? room.area_m2)}
    state={stateOf(room)}
    {...row}
  />
);
