'use client';

import {
  deleteCadVorDocument,
  importCadVorFromRevision,
  type CadVorDocumentRead,
} from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';

import { vorErrorText, vorKeys } from '@/lib/cad/vor-queries';
import { errorMessage } from '@/lib/errors';
import { queryKeys, unwrap } from '@/lib/queries';
import { extensionOf, uploadFile, UploadError } from '@/lib/upload';

/**
 * Загрузка и замена ВОР Заказчика одним действием: файл с диска становится документом проекта, из
 * его версии сервер разбирает ВОР и переносит связи прежнего на совпавшие позиции; прежний ВОР
 * удаляется последним, поэтому отказ на любом шаге оставляет его на месте.
 */

export type VorSourceChoice =
  /** `documentId` - книга с этим именем в проекте уже есть: файл станет её новой версией. */
  | { readonly kind: 'file'; readonly file: File; readonly documentId?: string }
  | { readonly kind: 'revision'; readonly revisionId: string };

export type VorLoadState =
  | { readonly stage: 'idle' }
  /** Доля отправленного; `null` - размер неизвестен. */
  | { readonly stage: 'sending'; readonly fraction: number | null }
  | { readonly stage: 'reading' }
  | { readonly stage: 'failed'; readonly text: string }
  | {
      readonly stage: 'done';
      readonly document: CadVorDocumentRead;
      /** Новый ВОР действует, но прежний удалить не удалось. */
      readonly previousKept: boolean;
    };

/** Предел сервера: книга больше не разбирается, поэтому и не отправляется. */
export const MAX_VOR_BYTES = 20 * 1024 * 1024;

export const isVorBook = (fileName: string): boolean => extensionOf(fileName) === 'xlsx';

const failureText = (error: unknown): string =>
  error instanceof UploadError ? errorMessage(error.code, error.message) : vorErrorText(error);

export const useLoadVor = (projectId: string) => {
  const client = useQueryClient();
  const [state, setState] = useState<VorLoadState>({ stage: 'idle' });
  const controller = useRef<AbortController | null>(null);

  const load = async (choice: VorSourceChoice, replaceIds: readonly string[]): Promise<void> => {
    try {
      let revisionId: string;
      if (choice.kind === 'file') {
        setState({ stage: 'sending', fraction: 0 });
        controller.current = new AbortController();
        const uploaded = await uploadFile({
          projectId,
          file: choice.file,
          documentId: choice.documentId,
          signal: controller.current.signal,
          onProgress: ({ fraction }) => setState({ stage: 'sending', fraction }),
        });
        revisionId = uploaded.revision.id;
        void client.invalidateQueries({ queryKey: queryKeys.project(projectId) });
      } else {
        revisionId = choice.revisionId;
      }
      setState({ stage: 'reading' });
      const document = unwrap(
        await importCadVorFromRevision({
          throwOnError: true,
          path: { project_id: projectId },
          body: { revision_id: revisionId },
        }),
      );
      let previousKept = false;
      for (const id of replaceIds) {
        // Новый ВОР уже текущий: неудалённый прежний ни на что не влияет и уйдёт при новой замене.
        await deleteCadVorDocument({
          throwOnError: true,
          path: { project_id: projectId, document_id: id },
        }).catch(() => {
          previousKept = true;
        });
      }
      setState({ stage: 'done', document, previousKept });
    } catch (error) {
      setState(
        error instanceof DOMException && error.name === 'AbortError'
          ? { stage: 'idle' }
          : { stage: 'failed', text: failureText(error) },
      );
    } finally {
      controller.current = null;
      void client.invalidateQueries({ queryKey: vorKeys.all(projectId) });
    }
  };

  return {
    state,
    load,
    /** Прервать можно только отправку файла: разбор на сервере идёт до конца. */
    cancel: () => controller.current?.abort(),
    reset: () => setState({ stage: 'idle' }),
  };
};
