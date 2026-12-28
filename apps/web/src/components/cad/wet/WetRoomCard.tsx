'use client';

import { useState, type FC } from 'react';

import type { CadWetRoomRead } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { formatNumber } from '@/lib/cad/view-format';

import type { IWetActions, IWetManual } from './types';
import { WetConfirm } from './WetConfirm';
import { OwnerSelect, TemplateSelect, WetSelect } from './WetFields';
import { acceptBody, defaultTemplate, fittingTemplates, type TemplateChoice } from './wet-rooms';
import {
  CLASS_LABELS,
  NOT_DEFINED,
  OWNER_LABELS,
  WET_CLASSES,
  formatArea,
  formatLength,
  isWetClass,
  roomLabel,
  type RoomOwner,
  type WetRoomClass,
} from './wet-texts';

interface IWetRoomCardProps {
  room: CadWetRoomRead;
  /** Кухня, у которой зона не нашлась: обводят её зону, а не всё помещение. */
  kitchenZone: boolean;
  actions: IWetActions;
  manual: IWetManual;
}

const ACTION = 'max-md:h-[44px]';

const openingsText = ({ openings }: CadWetRoomRead): string => {
  if (openings.length === 0) return 'не найдены';
  const widths = (kind: 'door' | 'gap') =>
    openings
      .filter((opening) => opening.kind === kind)
      .map(({ width_mm }) => formatNumber(width_mm / 1000, 2, 'м'));
  const doors = widths('door');
  const gaps = widths('gap');
  return [
    ...(doors.length > 0 ? [`двери ${doors.join(', ')}`] : []),
    ...(gaps.length > 0 ? [`без двери ${gaps.join(', ')}`] : []),
  ].join('; ');
};

const upstandText = (room: CadWetRoomRead): string =>
  room.upstand_mm === null
    ? NOT_DEFINED
    : room.upstand_mm === 0
      ? 'на стены не заводится'
      : `${formatNumber(room.upstand_mm, 0, 'мм')} · ${formatArea(room.upstand_m2)}`;

/** Величины помещения. Считает их сервер; чего нет - «не определено». */
const RoomNumbers: FC<{ room: CadWetRoomRead }> = ({ room }) => {
  const rows: readonly (readonly [string, string])[] = [
    ['Пол', formatArea(room.area_m2)],
    ...(room.expl_area_m2 === null
      ? []
      : ([['Площадь в проекте', formatArea(room.expl_area_m2)]] as const)),
    ['Периметр', formatLength(room.perimeter_m)],
    ['Проёмы', openingsText(room)],
    ...(room.open_edges.length === 0
      ? []
      : ([
          [
            'Граница без стены',
            room.open_edges
              .map(({ length_mm }) => formatNumber(length_mm / 1000, 2, 'м'))
              .join(', '),
          ],
        ] as const)),
    ['Длина завода', formatLength(room.upstand_length_m)],
    ...(room.decision === 'accepted' && room.template_id !== null
      ? ([
          ['Завод на стены', upstandText(room)],
          ['Всего', formatArea(room.total_m2)],
        ] as const)
      : []),
  ];
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-[var(--s-4)] gap-y-[var(--s-1)] text-xs">
      {rows.map(([title, value]) => (
        <div key={title} className="contents">
          <dt className="text-muted">{title}</dt>
          <dd className="m-0 text-right [overflow-wrap:anywhere]">{value}</dd>
        </div>
      ))}
    </dl>
  );
};

const wetOrNull = (value: CadWetRoomRead['room_class'] | undefined): WetRoomClass | null =>
  value !== undefined && isWetClass(value) ? value : null;

/**
 * Карточка помещения: величины, вид, владелец и состав одним решением. У изменившегося помещения
 * поля заполнены прежним решением - человек подтверждает его заново.
 */
export const WetRoomCard: FC<IWetRoomCardProps> = ({ room, kitchenZone, actions, manual }) => {
  const { canWrite, canDecide, pending, templates, templatesReady } = actions;
  const label = roomLabel(room);
  const previous = room.previous;
  const [roomClass, setRoomClass] = useState<WetRoomClass | null>(
    () => wetOrNull(previous?.room_class) ?? wetOrNull(room.room_class),
  );
  const [owner, setOwner] = useState<RoomOwner | null>(previous?.owner ?? room.owner);
  const [choice, setChoice] = useState<{ readonly id: string | null } | null>(null);

  const accepted = room.decision === 'accepted';
  const fitting = fittingTemplates(templates, roomClass, owner);
  const kept = choice !== null && (choice.id === null || fitting.some((t) => t.id === choice.id));
  const sameKind = roomClass === room.room_class && owner === room.owner;
  const templateId: TemplateChoice = kept
    ? choice.id
    : accepted && sameKind && room.template_id === null
      ? null
      : defaultTemplate(
          fitting,
          room.template_id ?? previous?.template_id ?? room.suggested_template_id,
        );
  const dirty = !accepted || !sameKind || templateId !== room.template_id;
  const measured = room.area_m2 !== null && room.upstand_length_m !== null;

  if (!canWrite) {
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
        <RoomNumbers room={room} />
        <p className="text-xs text-muted [overflow-wrap:anywhere]">
          {CLASS_LABELS[room.room_class]} ·{' '}
          {room.owner === null ? 'чьё — не определено' : OWNER_LABELS[room.owner]}
          {accepted && ` · состав: ${room.template_name ?? 'не задан'}`}
        </p>
      </div>
    );
  }

  const drawSeed = {
    mark: room.mark,
    name: room.name,
    roomClass: kitchenZone ? 'kitchen' : roomClass,
    owner,
    markId: null,
    kitchenOnly: false,
    // Сама кухня в счёт не идёт: исключать её ради зоны не нужно.
    replaces: kitchenZone ? null : room.id,
  } as const;

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
      <RoomNumbers room={room} />

      <WetSelect
        title="Вид помещения"
        label={`Вид: ${label}`}
        value={roomClass ?? ''}
        placeholder={roomClass === null ? 'Выберите' : undefined}
        options={WET_CLASSES.map((value) => ({ value, label: CLASS_LABELS[value] }))}
        disabled={pending || !canDecide}
        onChange={(next) => {
          if (next !== '') setRoomClass(next);
        }}
      />
      <OwnerSelect
        label={`Чьё: ${label}`}
        value={owner}
        disabled={pending || !canDecide}
        onChange={setOwner}
      />
      {roomClass !== null && owner !== null && templatesReady && (
        <>
          <TemplateSelect
            label={`Состав: ${label}`}
            fitting={fitting}
            value={templateId}
            disabled={pending || !canDecide}
            onChange={(id) => setChoice({ id })}
          />
          {fitting.length === 0 && (
            <div className="flex min-w-0 flex-wrap items-center gap-[var(--s-2)] text-xs text-muted">
              Подходящего состава нет.
              <Button
                compact
                variant="ghost"
                className={ACTION}
                disabled={pending}
                onClick={() => actions.onNewTemplate(roomClass, owner)}
              >
                Создать состав
              </Button>
            </div>
          )}
        </>
      )}

      <div className="flex flex-wrap items-center gap-[var(--s-2)]">
        {dirty && (
          <Button
            compact
            variant="primary"
            aria-label={`${accepted ? 'Сохранить' : 'Принять'}: ${label}`}
            className={ACTION}
            disabled={
              pending ||
              !canDecide ||
              !templatesReady ||
              !measured ||
              roomClass === null ||
              owner === null ||
              templateId === undefined
            }
            onClick={() => {
              if (roomClass !== null && owner !== null && templateId !== undefined) {
                actions.onAccept([acceptBody(room.id, roomClass, owner, templateId)]);
              }
            }}
          >
            {accepted ? 'Сохранить' : 'Принять'}
          </Button>
        )}
        {room.kind !== 'manual' && room.decision !== 'excluded' && (
          <Button
            compact
            aria-label={`Исключить: ${label}`}
            className={ACTION}
            disabled={pending || !canDecide}
            onClick={() => actions.onExclude(room.id)}
          >
            Исключить
          </Button>
        )}
        {room.kind !== 'manual' &&
          (room.decision !== null || room.conflict || previous !== null) && (
            <Button
              compact
              variant="ghost"
              aria-label={`Снять решение: ${label}`}
              className={ACTION}
              disabled={pending || !canDecide}
              onClick={() => actions.onClear(room.id)}
            >
              Снять решение
            </Button>
          )}
        {room.kind === 'manual' && (
          <WetConfirm
            action="Удалить контур"
            label={`Удалить контур: ${label}`}
            question="Удалить обведённое помещение?"
            disabled={pending}
            onConfirm={() => actions.onClear(room.id)}
          />
        )}
        {room.kind !== 'manual' && (room.status === 'check' || kitchenZone || !measured) && (
          <Button
            compact
            variant="ghost"
            aria-label={`Обвести вручную: ${label}`}
            className={ACTION}
            disabled={pending || manual.disabledReason !== null || manual.seed !== null}
            onClick={() => manual.onStart(drawSeed)}
          >
            {kitchenZone ? 'Обвести зону' : 'Обвести вручную'}
          </Button>
        )}
      </div>
    </div>
  );
};
