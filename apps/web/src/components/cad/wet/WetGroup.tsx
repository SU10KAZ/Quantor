'use client';

import { useState, type FC } from 'react';

import type { CadWetSheetRead } from '@quantor/api-client';

import { Button } from '@/components/ui';

import type { IWetActions, IWetManual } from './types';
import { OwnerSelect, TemplateSelect } from './WetFields';
import { WetRoomCard } from './WetRoomCard';
import { WetRoomRow } from './WetRoomRow';
import {
  MAX_BATCH,
  acceptBody,
  batchToAccept,
  batchWithoutTemplate,
  defaultTemplate,
  fittingTemplates,
  type IWetGroup,
  type TemplateChoice,
} from './wet-rooms';
import {
  CLASS_LABELS,
  OWNER_LABELS,
  isWetClass,
  roomProblems,
  roomsCount,
  type RoomOwner,
} from './wet-texts';

interface IWetGroupProps {
  group: IWetGroup;
  sheet: Pick<CadWetSheetRead, 'rooms' | 'warnings'>;
  activeId: string | null;
  onSelect: (id: string | null) => void;
  actions: IWetActions;
  manual: IWetManual;
}

/** Больше `MAX_BATCH` за один раз сервер не берёт: «Принять 200 из 260», остальные - вторым заходом. */
const batchCount = (count: number): string =>
  count > MAX_BATCH ? `${MAX_BATCH} из ${count}` : String(count);

const acceptText = (count: number, bare: boolean): string => {
  if (bare) return `Принять без состава: ${batchCount(count)}`;
  return count > MAX_BATCH ? `Принять ${batchCount(count)}` : `Принять все: ${count}`;
};

/**
 * Помещения одного вида и владельца. Пачкой принимаются только те, к которым нет замечаний;
 * владелец и состав уходят на сервер явно, такими, как их видит человек.
 */
export const WetGroup: FC<IWetGroupProps> = ({
  group,
  sheet,
  activeId,
  onSelect,
  actions,
  manual,
}) => {
  const { canWrite, canDecide, pending, templates, templatesReady } = actions;
  const [open, setOpen] = useState(false);
  const [pickedOwner, setPickedOwner] = useState<RoomOwner | null>(null);
  const [choice, setChoice] = useState<{ readonly id: string | null } | null>(null);

  const active = group.rooms.some((room) => room.id === activeId);
  const expanded = open || active;
  const title = `${CLASS_LABELS[group.roomClass]} · ${
    group.owner === null ? 'чьи — не определено' : OWNER_LABELS[group.owner]
  }`;

  const roomClass =
    isWetClass(group.roomClass) && group.roomClass !== 'disputed' ? group.roomClass : null;
  const owner = group.owner ?? pickedOwner;
  const fresh = batchToAccept(group.rooms);
  const bare = batchWithoutTemplate(group.rooms);
  const fitting = fittingTemplates(templates, roomClass, owner);
  const kept = choice !== null && (choice.id === null || fitting.some((t) => t.id === choice.id));
  const templateId: TemplateChoice = kept ? choice.id : defaultTemplate(fitting);
  // Без состава их уже приняли: задавать нечего, пока подходящего состава нет.
  const batch = canWrite && roomClass !== null && (fresh.length > 0 || bare.length > 0);
  const ready = canDecide && templatesReady && !pending && templateId !== undefined;

  const send = (rooms: typeof fresh) => {
    if (roomClass === null || owner === null || templateId === undefined) return;
    actions.onAccept(
      rooms.slice(0, MAX_BATCH).map((room) => acceptBody(room.id, roomClass, owner, templateId)),
    );
  };

  return (
    <section
      aria-label={title}
      className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => {
          setOpen(!expanded);
          if (expanded && active) onSelect(null);
        }}
        className="flex min-h-[28px] w-full min-w-0 items-center justify-between gap-[var(--s-3)] text-left max-md:min-h-[44px]"
      >
        <span className="flex min-w-0 flex-col">
          <span className="text-sm font-semibold [overflow-wrap:anywhere]">{title}</span>
          <span className="text-xs text-muted">
            {roomsCount(group.rooms.length)}
            {fresh.length > 0 && ` · не проверено ${fresh.length}`}
            {bare.length > 0 && ` · без состава ${bare.length}`}
          </span>
        </span>
        <span aria-hidden="true" className="shrink-0 text-muted">
          {expanded ? '−' : '+'}
        </span>
      </button>

      {batch && (
        <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
          {group.owner === null && (
            <OwnerSelect
              label={`Чьи помещения: ${title}`}
              value={pickedOwner}
              disabled={pending || !canDecide}
              onChange={setPickedOwner}
            />
          )}
          {owner !== null && templatesReady && fitting.length > 0 && (
            <TemplateSelect
              label={`Состав: ${title}`}
              fitting={fitting}
              value={templateId}
              disabled={pending || !canDecide}
              onChange={(id) => setChoice({ id })}
            />
          )}
          {owner !== null && templatesReady && fitting.length === 0 && (
            <p className="text-xs text-muted">
              Подходящего состава нет: помещения без состава в итог не войдут.
            </p>
          )}
          <div className="flex flex-wrap gap-[var(--s-2)]">
            {fresh.length > 0 && (
              <Button
                compact
                variant="primary"
                className="max-md:h-[44px]"
                disabled={!ready || owner === null}
                onClick={() => send(fresh)}
              >
                {acceptText(fresh.length, owner !== null && templatesReady && templateId === null)}
              </Button>
            )}
            {bare.length > 0 && typeof templateId === 'string' && (
              <Button
                compact
                className="max-md:h-[44px]"
                disabled={!ready || owner === null}
                onClick={() => send(bare)}
              >
                {`Задать состав: ${batchCount(bare.length)}`}
              </Button>
            )}
            {owner !== null && templatesReady && fitting.length === 0 && (
              <Button
                compact
                className="max-md:h-[44px]"
                disabled={pending}
                onClick={() => actions.onNewTemplate(roomClass, owner)}
              >
                Создать состав
              </Button>
            )}
          </div>
        </div>
      )}

      {expanded && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">
          {group.rooms.map((room) => (
            <WetRoomRow
              key={room.id}
              room={room}
              problems={room.id === activeId ? roomProblems(room, sheet) : []}
              selected={room.id === activeId}
              onSelect={() => onSelect(room.id === activeId ? null : room.id)}
            >
              {room.id === activeId && (
                <WetRoomCard
                  // Решение записали - поля начинаются с него.
                  key={`${room.decision}:${room.room_class}:${room.owner}:${room.template_id}`}
                  room={room}
                  kitchenZone={false}
                  actions={actions}
                  manual={manual}
                />
              )}
            </WetRoomRow>
          ))}
        </ul>
      )}
    </section>
  );
};
