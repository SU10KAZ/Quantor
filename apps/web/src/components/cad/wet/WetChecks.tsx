'use client';

import { useState, type FC } from 'react';

import type { CadWetSheetRead } from '@quantor/api-client';

import { Button, StatusBadge } from '@/components/ui';

import { WetMissing } from './WetMissing';
import type { IWetActions, IWetManual, IWetSeed } from './types';
import { WetRoomCard } from './WetRoomCard';
import { WetRoomRow, WetRow } from './WetRoomRow';
import { disputedExpl, disputedMarks, needsCheck, openItems, skippedItems } from './wet-rooms';
import { formatArea, isWetClass, roomLabel, roomProblems, unplacedText } from './wet-texts';

interface IWetChecksProps {
  sheet: CadWetSheetRead;
  activeId: string | null;
  onSelect: (id: string | null) => void;
  actions: IWetActions;
  manual: IWetManual;
}

const LIST = 'm-0 flex list-none flex-col gap-[var(--s-3)] p-0';
const EMPTY_SEED: IWetSeed = {
  mark: '',
  name: '',
  roomClass: null,
  owner: null,
  markId: null,
  kitchenOnly: false,
  replaces: null,
};
const ACTION = 'max-md:h-[44px]';

/** Что нельзя принять пачкой: помещения с замечаниями и всё, у чего контур не нашёлся. */
export const WetChecks: FC<IWetChecksProps> = ({ sheet, activeId, onSelect, actions, manual }) => {
  const [showSkipped, setShowSkipped] = useState(false);
  const rooms = sheet.rooms.filter(needsCheck);
  const marks = openItems(sheet.unplaced);
  const missing = openItems(sheet.expl_unplaced);
  const skipped = [...skippedItems(sheet.unplaced), ...skippedItems(sheet.expl_unplaced)];
  const disputed = [...disputedMarks(sheet.unplaced), ...disputedExpl(sheet.expl_unplaced)];
  const { canWrite, canDecide, pending } = actions;
  const total = rooms.length + marks.length + missing.length;
  const zoneMissing = (roomId: string) =>
    sheet.warnings.some(
      ({ code, room_ids }) => code === 'kitchen_zone_missing' && room_ids.includes(roomId),
    );
  const cannotDraw = pending || manual.disabledReason !== null || manual.seed !== null;

  if (total + skipped.length + disputed.length === 0 && !canWrite) return null;
  return (
    <section
      aria-label="Проверить"
      className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
    >
      {total > 0 && <h3 className="text-sm font-semibold">Проверить: {total}</h3>}

      {rooms.length > 0 && (
        <ul aria-label="Помещения с замечаниями" className={LIST}>
          {rooms.map((room) => {
            const selected = room.id === activeId;
            return (
              <WetRoomRow
                key={room.id}
                room={room}
                problems={roomProblems(room, sheet)}
                selected={selected}
                onSelect={() => onSelect(selected ? null : room.id)}
              >
                {selected && (
                  <WetRoomCard
                    key={`${room.decision}:${room.room_class}:${room.owner}:${room.template_id}`}
                    room={room}
                    kitchenZone={zoneMissing(room.id)}
                    actions={actions}
                    manual={manual}
                  />
                )}
              </WetRoomRow>
            );
          })}
        </ul>
      )}

      {marks.length > 0 && (
        <ul aria-label="Помещения без контура" className={LIST}>
          {marks.map((item) => {
            const { id } = item;
            const label = roomLabel(item);
            return (
              <WetRow
                key={id}
                title={label}
                value={
                  item.expl_area_m2 === null ? null : `в проекте ${formatArea(item.expl_area_m2)}`
                }
                state={<StatusBadge tone="warning">нет контура</StatusBadge>}
                problems={[unplacedText(item)]}
                selected={id === activeId}
                onSelect={() => onSelect(id === activeId ? null : id)}
              >
                {canWrite && (
                  <div className="flex flex-wrap gap-[var(--s-2)]">
                    <Button
                      compact
                      aria-label={`Обвести: ${label}`}
                      className={ACTION}
                      disabled={cannotDraw}
                      onClick={() =>
                        manual.onStart({
                          mark: item.mark,
                          name: item.name,
                          // Кухня вне счёта: обводят её зону у мойки и плиты.
                          roomClass: item.whole_kitchen
                            ? 'kitchen'
                            : isWetClass(item.room_class)
                              ? item.room_class
                              : null,
                          owner: item.owner,
                          markId: id,
                          kitchenOnly: item.whole_kitchen,
                          replaces: null,
                        })
                      }
                    >
                      Обвести
                    </Button>
                    <Button
                      compact
                      variant="ghost"
                      aria-label={`Не считать: ${label}`}
                      className={ACTION}
                      disabled={pending || !canDecide}
                      onClick={() => actions.onExclude(id)}
                    >
                      Не считать
                    </Button>
                  </div>
                )}
              </WetRow>
            );
          })}
        </ul>
      )}

      {missing.length > 0 && (
        <WetMissing items={missing} actions={actions} manual={manual} cannotDraw={cannotDraw} />
      )}

      {skipped.length > 0 && (
        <button
          type="button"
          aria-expanded={showSkipped}
          onClick={() => setShowSkipped(!showSkipped)}
          className="flex min-h-[28px] w-full items-center justify-between gap-[var(--s-3)] text-left text-xs text-muted max-md:min-h-[44px]"
        >
          Не считаем: {skipped.length}
          <span aria-hidden="true">{showSkipped ? '−' : '+'}</span>
        </button>
      )}
      {showSkipped && skipped.length > 0 && (
        <ul aria-label="Не считаем" className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0">
          {skipped.map((item) => {
            const label = roomLabel(item);
            return (
              <li
                key={item.id}
                className="flex min-w-0 items-center justify-between gap-[var(--s-3)] text-xs text-muted"
              >
                <span className="min-w-0 [overflow-wrap:anywhere]">{label}</span>
                {canWrite && (
                  <Button
                    compact
                    variant="ghost"
                    aria-label={`Вернуть: ${label}`}
                    className={ACTION}
                    disabled={pending || !canDecide}
                    onClick={() => actions.onClear(item.id)}
                  >
                    Вернуть
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {disputed.length > 0 && (
        <p className="text-xs text-muted [overflow-wrap:anywhere]">
          Спорные без контура, в итог не идут: {disputed.map(roomLabel).join('; ')}.
        </p>
      )}

      {canWrite && manual.seed === null && (
        <div className="flex min-w-0 flex-col gap-[var(--s-1)]">
          <Button
            compact
            className={`self-start ${ACTION}`}
            disabled={cannotDraw}
            onClick={() => manual.onStart(EMPTY_SEED)}
          >
            Обвести помещение
          </Button>
          {manual.disabledReason !== null && (
            <p className="text-xs text-muted">{manual.disabledReason}</p>
          )}
        </div>
      )}
    </section>
  );
};
