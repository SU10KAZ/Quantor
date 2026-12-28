'use client';

import { useEffect, useMemo, useRef, useState, type FC } from 'react';

import type { CadWaterproofingTemplateRead, CadWetManualRoomWrite } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';
import { validContour } from '@/lib/cad/zone-contours';

import type { IWetContour, IWetManual, IWetSeed, WetLost } from './types';
import { OwnerSelect, TemplateSelect, WetField, WetSelect } from './WetFields';
import { defaultTemplate, fittingTemplates, type TemplateChoice } from './wet-rooms';
import {
  CLASS_LABELS,
  SIDE_LABELS,
  WET_CLASSES,
  type RoomOwner,
  type SideKind,
  type WetRoomClass,
} from './wet-texts';

interface IWetManualFormProps {
  manual: IWetManual;
  seed: IWetSeed;
  templates: readonly CadWaterproofingTemplateRead[];
  templatesReady: boolean;
  pending: boolean;
  onSave: (body: Omit<CadWetManualRoomWrite, 'walls_sha256'>) => void;
}

const SIDES: readonly SideKind[] = ['wall', 'door', 'open'];
const KITCHEN: readonly WetRoomClass[] = ['kitchen'];
const ACTION = 'max-md:h-[44px]';
const LOST_TEXTS: Readonly<Record<WetLost, string>> = {
  mark: 'Пометка на листе изменилась: контур сохранится без привязки к ней.',
  room: 'Прежний контур на листе изменился. После сохранения проверьте, не посчитано ли место дважды.',
};

/** Рёбра без завода: у стены отметки нет. */
const edgesOf = (contour: IWetContour): NonNullable<CadWetManualRoomWrite['edges']> =>
  contour.sides.flatMap((kind, index) => (kind === 'wall' ? [] : [{ index, kind }]));

/**
 * Ручная обводка: сначала контур на плане, потом стороны без завода, вид, владелец и состав.
 * Введённое не теряется, пока контур рисуют заново.
 */
export const WetManualForm: FC<IWetManualFormProps> = ({
  manual,
  seed,
  templates,
  templatesReady,
  pending,
  onSave,
}) => {
  const { contour } = manual;
  const [mark, setMark] = useState(seed.mark);
  const [name, setName] = useState(seed.name);
  const [roomClass, setRoomClass] = useState<WetRoomClass | null>(seed.roomClass);
  const [owner, setOwner] = useState<RoomOwner | null>(seed.owner);
  const [choice, setChoice] = useState<{ readonly id: string | null } | null>(null);
  useCadDraft('контур помещения', contour !== null);

  // Обводку начинают из списка ниже, а форма стоит вверху раздела: подвести к ней и к её полям.
  const form = useRef<HTMLFormElement>(null);
  const drawn = contour !== null;
  useEffect(() => {
    void form.current?.scrollIntoView?.({ block: 'start' });
  }, [drawn]);

  const valid = useMemo(() => contour === null || validContour(contour.points), [contour]);
  const fitting = fittingTemplates(templates, roomClass, owner);
  const kept = choice !== null && (choice.id === null || fitting.some((t) => t.id === choice.id));
  const templateId: TemplateChoice = kept ? choice.id : defaultTemplate(fitting);

  return (
    <form
      ref={form}
      aria-label="Обводка помещения"
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-accent p-[var(--s-4)]"
      onSubmit={(event) => {
        event.preventDefault();
        if (contour && roomClass !== null && owner !== null && templateId !== undefined && valid) {
          onSave({
            mark: mark.trim(),
            name: name.trim(),
            contour: contour.points,
            edges: edgesOf(contour),
            room_class: roomClass,
            owner,
            template_id: templateId,
            mark_id: seed.markId,
          });
        }
      }}
    >
      <h3 className="text-sm font-semibold">
        {seed.mark === '' ? 'Обводка помещения' : `Обводка: ${seed.mark}`}
      </h3>
      {manual.lost !== null && (
        <p role="status" className="text-xs text-warning">
          {LOST_TEXTS[manual.lost]}
        </p>
      )}

      {contour === null ? (
        <p role="status" className="text-xs">
          {manual.disabledReason ??
            'Ставьте точки на плане: в каждом углу и по обоим краям двери. Щелчок по первой точке замкнёт контур.'}
        </p>
      ) : (
        <>
          {!valid && (
            <p role="alert" className="text-xs text-danger">
              Линии контура пересекаются: обведите заново.
            </p>
          )}
          <fieldset className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] border-0 p-0">
            <legend className="p-0 text-xs font-semibold">Стороны</legend>
            <p className="text-xs text-muted">
              Отметьте двери и открытые границы: на них гидроизоляция не заводится. Можно щёлкать по
              сторонам на плане.
            </p>
            <div className="grid min-w-0 grid-cols-2 gap-[var(--s-3)]">
              {contour.sides.map((kind, index) => (
                <WetSelect
                  key={index}
                  title={`Сторона ${index + 1}`}
                  value={kind}
                  options={SIDES.map((value) => ({ value, label: SIDE_LABELS[value] }))}
                  disabled={pending}
                  onChange={(next) => {
                    if (next !== '') manual.onSideChange(index, next);
                  }}
                />
              ))}
            </div>
          </fieldset>

          <WetField title="Марка" value={mark} disabled={pending} onChange={setMark} />
          <WetField title="Название" value={name} disabled={pending} onChange={setName} />
          <WetSelect
            title="Вид помещения"
            value={roomClass ?? ''}
            placeholder={roomClass === null ? 'Выберите' : undefined}
            options={(seed.kitchenOnly ? KITCHEN : WET_CLASSES).map((value) => ({
              value,
              label: CLASS_LABELS[value],
            }))}
            disabled={pending}
            onChange={(next) => {
              if (next !== '') setRoomClass(next);
            }}
          />
          <OwnerSelect label="Чьё помещение" value={owner} disabled={pending} onChange={setOwner} />
          {roomClass !== null && owner !== null && templatesReady && (
            <TemplateSelect
              label="Состав"
              fitting={fitting}
              value={templateId}
              disabled={pending}
              onChange={(id) => setChoice({ id })}
            />
          )}
          {seed.replaces !== null && (
            <p className="text-xs text-muted">После сохранения исключите прежний контур.</p>
          )}
        </>
      )}

      <div className="flex flex-wrap gap-[var(--s-2)]">
        {contour !== null && (
          <>
            <Button
              compact
              type="submit"
              variant="primary"
              className={ACTION}
              disabled={
                pending ||
                !valid ||
                !templatesReady ||
                roomClass === null ||
                owner === null ||
                templateId === undefined
              }
            >
              Сохранить
            </Button>
            <Button compact className={ACTION} disabled={pending} onClick={manual.onRedraw}>
              Обвести заново
            </Button>
          </>
        )}
        <Button
          compact
          variant="ghost"
          className={ACTION}
          disabled={pending}
          onClick={manual.onCancel}
        >
          Отмена
        </Button>
      </div>
    </form>
  );
};
