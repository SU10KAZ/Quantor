'use client';

import { useState } from 'react';

import { useUndergroundWrite } from '@/lib/cad/underground-queries';

import type { SaveSettings } from './UndergroundSettings';
import type { IDrawn, IPartActions, IPlanRequest, Ledger, Part, PartKind } from './types';
import type { partBody } from './underground-draft';
import { undergroundErrorText } from './underground-texts';

export interface IOpenForm {
  readonly kind: PartKind;
  /** Участок, каким его открыли; `null` - новый. */
  readonly original: Part | null;
  readonly drawn: IDrawn | null;
}

export type SavePart = (
  partId: string | null,
  body: NonNullable<ReturnType<typeof partBody>>,
  onError: (error: unknown) => void,
) => void;

interface IEditing {
  readonly form: IOpenForm | null;
  readonly request: IPlanRequest | null;
  readonly pending: boolean;
  /** Отказ решения или удаления: своей формы у них нет. */
  readonly failure: string | null;
  readonly actions: IPartActions;
  readonly setDrawn: (drawn: IDrawn) => void;
  readonly openRequest: (request: IPlanRequest) => void;
  readonly cancelRequest: () => void;
  readonly closeForm: () => void;
  readonly savePart: SavePart;
  readonly saveSettings: SaveSettings;
}

/**
 * Записи страницы: каждая уходит с отпечатком показанной ведомости, поэтому они идут по одной, а
 * форма открыта одна.
 */
export const useUndergroundEditing = (
  projectId: string,
  ledger: Ledger,
  canWrite: boolean,
  handlers: { readonly onOpen: (form: IOpenForm) => void; readonly onSaved: (id: string) => void },
): IEditing => {
  const write = useUndergroundWrite(projectId);
  const [form, setForm] = useState<IOpenForm | null>(null);
  const [request, setRequest] = useState<IPlanRequest | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const seen = ledger.sha256;

  const fail = (error: unknown) => setFailure(undergroundErrorText(error));
  const open = (next: IOpenForm) => {
    setFailure(null);
    setForm(next);
    handlers.onOpen(next);
  };
  const closeForm = () => {
    setForm(null);
    setRequest(null);
  };

  return {
    form,
    request,
    pending: write.isPending,
    failure,
    actions: {
      canWrite,
      pending: write.isPending,
      locked: form !== null || request !== null,
      onDecide: (ids, decision) => {
        setFailure(null);
        write.mutate(
          { type: 'decisions', body: { seen_sha256: seen, part_ids: [...ids], decision } },
          { onError: fail },
        );
      },
      onEdit: (part) =>
        open({
          kind: part.kind,
          original: part,
          drawn: part.sheet === null ? null : { sheet: part.sheet, points: part.points },
        }),
      onDelete: (part) => {
        setFailure(null);
        write.mutate({ type: 'delete', partId: part.id, seenSha256: seen }, { onError: fail });
      },
      onAdd: (kind) => open({ kind, original: null, drawn: null }),
    },
    setDrawn: (drawn) => setForm((current) => (current === null ? null : { ...current, drawn })),
    openRequest: (next) =>
      setRequest({
        ...next,
        onDone: (drawn) => {
          setRequest(null);
          next.onDone(drawn);
        },
      }),
    cancelRequest: () => setRequest(null),
    closeForm,
    savePart: (partId, body, onError) => {
      const known = new Set(ledger.parts.map((part) => part.id));
      write.mutate(
        { type: 'part', partId, body: { ...body, seen_sha256: seen } },
        {
          onSuccess: (next) => {
            closeForm();
            const saved = partId ?? next.parts.find((part) => !known.has(part.id))?.id;
            if (saved !== undefined) handlers.onSaved(saved);
          },
          onError,
        },
      );
    },
    saveSettings: (settings, { onSuccess, onError }) =>
      write.mutate(
        { type: 'settings', body: { ...settings, seen_sha256: seen } },
        { onSuccess: () => onSuccess?.(), onError },
      ),
  };
};
