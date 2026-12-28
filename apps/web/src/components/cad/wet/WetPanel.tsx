'use client';

import { useState, type FC } from 'react';

import type { CadWetManualRoomWrite, CadWetSheetRead } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { wetErrorText } from '@/lib/cad/errors';
import {
  useCreateCadWetManual,
  useDeleteCadWetLost,
  useDeleteCadWetRoom,
  usePutCadWetDecisions,
  useWaterproofingTemplates,
} from '@/lib/cad/wet-queries';
import { extractCode } from '@/lib/errors';
import { useHasPermission } from '@/lib/session';

import type { IWetActions, IWorkspaceCadWet } from './types';
import { WetChecks } from './WetChecks';
import { WetConfirm } from './WetConfirm';
import { WetGroup } from './WetGroup';
import { WetManualForm } from './WetManualForm';
import { WetTemplates, type WetTemplateEditing } from './WetTemplates';
import { WetTotals } from './WetTotals';
import { groupRooms, openItems } from './wet-rooms';
import { explAbsentText, STATUS_TEXTS, warningTexts } from './wet-texts';

type ISheetProps = Omit<IWorkspaceCadWet, 'data' | 'loadError'> & {
  readonly data: CadWetSheetRead;
};

/**
 * Раздел «Мокрые помещения» (ADR-0072): итог листа, что проверить, группы для принятия пачкой и
 * составы проекта. Контур и длину завода даёт движок, решение и состав - человек, величины считает
 * сервер.
 */
const WetSheet: FC<ISheetProps> = ({ data, onReload, params, activeId, onSelect, manual }) => {
  const canWrite = useHasPermission('document.upload');
  const templates = useWaterproofingTemplates(params.projectId);
  const put = usePutCadWetDecisions();
  const create = useCreateCadWetManual();
  const clear = useDeleteCadWetRoom();
  const lost = useDeleteCadWetLost();
  const [editing, setEditing] = useState<WetTemplateEditing | null>(null);
  const [failure, setFailure] = useState<{ text: string; outdated: boolean } | null>(null);

  const pending = put.isPending || create.isPending || clear.isPending || lost.isPending;
  const computed = data.status === 'ok' || data.status === 'partial';
  // План этажа, на котором помещения не нашлись: движок назвал лист «не планом», сервер - нет.
  const settled = !data.warnings.some(({ code }) => code === 'rooms_not_computed');
  const wallsSha256 = data.walls_sha256;
  const fail = {
    onError: (error: unknown) =>
      setFailure({
        text: wetErrorText(error),
        outdated: extractCode(error) === 'CAD_WET_OUTDATED',
      }),
  };
  const run = (write: () => void) => {
    setFailure(null);
    write();
  };

  const actions: IWetActions = {
    canWrite,
    canDecide: !data.warnings.some(({ code }) => code === 'frame_missing'),
    pending,
    templates: templates.data ?? [],
    templatesReady: templates.data !== undefined,
    onAccept: (decisions) =>
      run(() =>
        put.mutate(
          { params, body: { walls_sha256: wallsSha256, decisions: [...decisions] } },
          fail,
        ),
      ),
    onExclude: (roomId) =>
      run(() =>
        put.mutate(
          {
            params,
            body: {
              walls_sha256: wallsSha256,
              decisions: [{ room_id: roomId, decision: 'excluded' }],
            },
          },
          fail,
        ),
      ),
    onClear: (roomId) => run(() => clear.mutate({ params, roomId, wallsSha256 }, fail)),
    onNewTemplate: (roomClass, owner) => setEditing({ id: null, preset: { roomClass, owner } }),
  };
  const saveManual = (body: Omit<CadWetManualRoomWrite, 'walls_sha256'>) => {
    const replaces = manual.seed?.replaces ?? null;
    run(() =>
      create.mutate(
        { params, body: { ...body, walls_sha256: wallsSha256 } },
        {
          ...fail,
          onSuccess: () => {
            manual.onCancel();
            // Прежний контур надо исключить: его карточка открывается сама.
            if (replaces !== null) onSelect(replaces);
          },
        },
      ),
    );
  };

  const warnings = warningTexts(data);
  const nothing =
    computed &&
    settled &&
    data.rooms.length === 0 &&
    openItems(data.unplaced).length + openItems(data.expl_unplaced).length === 0;

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-5)]">
      <div className="flex min-w-0 flex-col gap-[var(--s-1)] text-xs">
        {!settled ? (
          <p className="text-sm font-medium">{data.message ?? STATUS_TEXTS.missing}</p>
        ) : (
          <>
            {data.status !== null && data.status !== 'ok' && (
              <p className="text-sm font-medium">{STATUS_TEXTS[data.status]}</p>
            )}
            {/* При посчитанных помещениях это сводка движка по всем, а на экране только мокрые. */}
            {!computed && data.message !== null && (
              <p className="text-muted [overflow-wrap:anywhere]">{data.message}</p>
            )}
          </>
        )}
        {nothing && <p className="text-muted">Мокрых помещений на листе нет.</p>}
        {warnings.map((text) => (
          <p key={text} className="text-warning [overflow-wrap:anywhere]">
            {text}
          </p>
        ))}
        {data.expl_absent_rows > 0 && (
          <p className="text-muted [overflow-wrap:anywhere]">
            {explAbsentText(data.expl_absent_rows)}
          </p>
        )}
      </div>

      {failure !== null && (
        <div role="alert" className="flex min-w-0 flex-col gap-[var(--s-2)] text-xs text-danger">
          <span className="[overflow-wrap:anywhere]">{failure.text}</span>
          {failure.outdated && (
            <Button
              compact
              className="self-start max-md:h-[44px]"
              onClick={() => {
                setFailure(null);
                onReload();
              }}
            >
              Обновить
            </Button>
          )}
        </div>
      )}

      {canWrite && manual.seed !== null && (
        <WetManualForm
          manual={manual}
          seed={manual.seed}
          templates={actions.templates}
          templatesReady={actions.templatesReady}
          pending={pending}
          onSave={saveManual}
        />
      )}

      {data.rooms.length > 0 && <WetTotals sheet={data} />}

      {data.lost_decisions > 0 && (
        <div className="flex min-w-0 flex-col items-start gap-[var(--s-2)] text-xs">
          <p className="text-warning">
            Решений, для которых помещение больше не найдено: {data.lost_decisions}
          </p>
          {canWrite && computed && (
            <WetConfirm
              action="Удалить"
              label="Удалить решения без помещения"
              question="Удалить эти решения?"
              disabled={pending}
              onConfirm={() => run(() => lost.mutate({ params, wallsSha256 }, fail))}
            />
          )}
        </div>
      )}

      {(computed || data.rooms.length > 0) && (
        <WetChecks
          sheet={data}
          activeId={activeId}
          onSelect={onSelect}
          actions={actions}
          manual={manual}
        />
      )}

      {groupRooms(data.rooms).map((group) => (
        <WetGroup
          key={group.key}
          group={group}
          sheet={data}
          activeId={activeId}
          onSelect={onSelect}
          actions={actions}
          manual={manual}
        />
      ))}

      {data.rooms.length > 0 && (
        <p className="text-micro text-muted">
          На плане: сплошная линия — завод на стены, пунктир — двери и открытые границы.
        </p>
      )}

      <WetTemplates
        projectId={params.projectId}
        canWrite={canWrite}
        editing={editing}
        onEdit={setEditing}
      />
    </div>
  );
};

/** Ведомость не прочиталась - причина и повтор, а не пустой раздел. */
export const WetPanel: FC<IWorkspaceCadWet> = ({ data, loadError, ...rest }) =>
  data === null ? (
    <div role="alert" className="flex min-w-0 flex-col gap-[var(--s-2)] text-xs text-danger">
      <span>Не удалось загрузить мокрые помещения. {loadError}</span>
      <Button compact className="self-start max-md:h-[44px]" onClick={rest.onReload}>
        Повторить
      </Button>
    </div>
  ) : (
    <WetSheet data={data} {...rest} />
  );
