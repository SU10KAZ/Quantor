'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { NEW_PARAM, NEW_REMARK } from '@/components/workspace/useNewRemarkLink';
import { findNextReviewHref, reviewDocumentIds } from '@/lib/cad/next-review';
import { useCadSummary } from '@/lib/cad/queue-queries';
import { errorMessage, extractCode } from '@/lib/errors';
import { latestOpenableRevision } from '@/lib/openability';
import { projectOpenTarget } from '@/lib/project-open-target';
import { CAD_REMARK_PERMISSION } from '@/lib/cad/remark-thread-queries';
import { useProjectDocuments, useProjectRevisions } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { useMounted } from '@/lib/use-mounted';

/**
 * Замечание ставится на листе: кнопка открывает следующий непроверенный (то же правило, что на
 * главной проекта) с разделом замечаний; `new` раскрывает его панель на телефоне. Проверять нечего -
 * самый свежий открываемый документ.
 */
export const NewRemarkButton: FC<{ projectId: string; primary?: boolean }> = ({
  projectId,
  primary = true,
}) => {
  const canRemark = useHasPermission(CAD_REMARK_PERMISSION);
  const router = useRouter();
  const alive = useMounted();
  const client = useQueryClient();
  const summary = useCadSummary(projectId, true);
  const documents = useProjectDocuments(projectId);
  const items = documents.data?.items ?? [];
  const revisions = useProjectRevisions(
    projectId,
    items.map((document) => document.id),
  );
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const revisionsOf = (documentId: string) => revisions.byDocument.get(documentId)?.items ?? [];
  const waiting = reviewDocumentIds(
    summary.data ?? { documents: [] },
    items.map((document) => document.id),
  ).flatMap((id) => {
    const document = items.find((item) => item.id === id);
    const revision = document ? latestOpenableRevision(document, revisionsOf(id)) : null;
    return revision ? [revision.id] : [];
  });
  const latest = projectOpenTarget(items, revisionsOf)?.revision.id;
  const revisionIds = waiting.length > 0 ? waiting : latest ? [latest] : [];
  const nothing = revisionIds.length === 0;

  const open = async (): Promise<void> => {
    setPending(true);
    setFailure(null);
    try {
      const href = await findNextReviewHref(client, projectId, revisionIds);
      // Пока лист искали, человек мог уйти в другой раздел: уводить его оттуда нельзя.
      if (href && alive.current) router.push(`${href}&side=remarks&${NEW_PARAM}=${NEW_REMARK}`);
    } catch (error) {
      setFailure(errorMessage(extractCode(error)));
    } finally {
      setPending(false);
    }
  };

  if (!canRemark) return null;

  return (
    <>
      <Button
        variant={primary ? 'primary' : 'default'}
        disabled={pending || nothing || summary.isPending}
        title={nothing ? 'Нет листа, который можно открыть' : undefined}
        onClick={() => void open()}
        className="max-lg:h-[44px]"
      >
        Новое на листе
      </Button>
      {failure !== null && (
        <p role="alert" className="w-full text-xs text-danger">
          Не удалось открыть лист: {failure}
        </p>
      )}
    </>
  );
};
