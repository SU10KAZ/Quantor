'use client';

import { createProject } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useId, useRef, useState } from 'react';

import { classifyFiles, FileDropzone, type PickedFile } from '@/components/projects/FileDropzone';
import { useUploadQueue } from '@/components/projects/UploadQueue';
import { UploadQueueList } from '@/components/projects/UploadQueueList';
import { Button, Dialog, DialogActions, ErrorState } from '@/components/ui';
import { errorMessage, extractCode } from '@/lib/errors';
import { useHasPermission } from '@/lib/session';

/**
 * Создание проекта и загрузка первых файлов.
 *
 * Один шаг вместо мастера: полей всего два — имя и файлы, — и разбивать это на страницы
 * значило бы делать вид, что работа сложнее, чем есть.
 *
 * Проект создаётся до отправки файлов: загрузка идёт в уже существующий проект, и при
 * отказе на середине пользователь не теряет введённое имя и не остаётся с висящими файлами.
 */

interface ICreateProjectDialogProps {
  initialFiles?: readonly File[];
  open: boolean;
  onClose: () => void;
}

export const CreateProjectDialog = ({
  open,
  onClose,
  initialFiles = [],
}: ICreateProjectDialogProps) => {
  const router = useRouter();
  const queryClient = useQueryClient();
  const nameId = useId();
  const canUpload = useHasPermission('document.upload');
  const [projectId, setProjectId] = useState<string | null>(null);
  const submitting = useRef(false);

  const [name, setName] = useState(() => initialFiles[0]?.name.replace(/\.pdf$/i, '') ?? '');
  const [files, setFiles] = useState<readonly PickedFile[]>(() => classifyFiles([...initialFiles]));
  const [creating, setCreating] = useState(false);
  const [failure, setFailure] = useState<{ code: string; text: string } | null>(null);

  const queue = useUploadQueue();

  const accepted = canUpload ? files.filter((item) => item.accepted) : [];
  const rejected = files.length - accepted.length;
  const busy = creating || queue.running;
  const canSubmit =
    name.trim().length > 0 && !busy && (!canUpload || files.length === 0 || accepted.length > 0);
  const openProject = (id: string) => router.replace(`/projects/${id}`);

  const submit = async () => {
    if (!canSubmit || submitting.current) return;
    submitting.current = true;
    setFailure(null);
    setCreating(true);
    let id = projectId;

    try {
      if (!id) {
        const response = await createProject({ throwOnError: true, body: { name: name.trim() } });
        if (!response.data?.id) throw new Error('Сервер не вернул идентификатор проекта');
        id = response.data.id;
        setProjectId(id);
      }

      // Проект уже создан. При повторе отправляем только оставшиеся файлы в тот же проект.
      const complete =
        accepted.length === 0 ||
        (await queue.start({
          projectId: id,
          files: accepted.map((item) => item.file),
          keepDone: true,
          onFileDone: (file) => setFiles((current) => current.filter((item) => item.file !== file)),
        }));
      await queryClient.invalidateQueries({ queryKey: ['projects'] });
      if (complete) openProject(id);
    } catch (error) {
      const code = extractCode(error);
      setFailure({ code, text: errorMessage(code) });
    } finally {
      submitting.current = false;
      setCreating(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={projectId ? 'Проект создан' : 'Новый проект'}
      description={
        !canUpload
          ? 'Файлы сможет добавить участник с правом загрузки.'
          : !projectId
            ? 'Добавьте чертежи. После загрузки откроется обзор проекта.'
            : busy
              ? 'Загружаем файлы…'
              : accepted.length > 0
                ? 'Не все файлы загружены. Повторите загрузку или откройте проект.'
                : 'Откройте проект, чтобы продолжить.'
      }
      // Окно живёт в разметке постоянно, поэтому введённое имя и прошлую очередь
      // нужно обнулить явно: иначе они встретят пользователя при следующем открытии.
      onExited={() => {
        setProjectId(null);
        setName('');
        setFiles([]);
        setFailure(null);
        queue.reset();
      }}
      footer={
        <>
          {queue.running ? (
            <Button variant="danger" onClick={queue.cancel}>
              Отменить загрузку
            </Button>
          ) : projectId ? (
            <div className="ml-auto flex flex-wrap justify-end gap-[var(--s-4)]">
              <Button
                variant={accepted.length > 0 ? 'default' : 'primary'}
                disabled={busy}
                onClick={() => openProject(projectId)}
              >
                Открыть проект
              </Button>
              {accepted.length > 0 && (
                <Button variant="primary" onClick={() => void submit()} disabled={!canSubmit}>
                  Повторить загрузку
                </Button>
              )}
            </div>
          ) : (
            <DialogActions>
              <Button onClick={onClose} disabled={busy}>
                Отмена
              </Button>
              <Button
                variant="primary"
                onClick={() => void submit()}
                disabled={!canSubmit}
                loading={busy}
                loadingLabel="Создаём…"
              >
                Создать проект
              </Button>
            </DialogActions>
          )}
        </>
      }
    >
      <label className="flex flex-col gap-[var(--s-3)]">
        <span className="text-sm">Название проекта</span>
        <input
          autoFocus
          id={nameId}
          value={name}
          disabled={busy || projectId !== null}
          onChange={(event) => setName(event.target.value)}
          placeholder="Например: ЖК «Северный», корпус 3 — АР"
          className="h-[var(--h-ctl)] rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-5)] text-[16px] text-text placeholder:text-muted disabled:opacity-60"
        />
      </label>

      {canUpload && (
        <FileDropzone
          files={files}
          disabled={busy}
          onAdd={(added) => setFiles((current) => [...current, ...classifyFiles(added)])}
          onRemove={(index) => setFiles((current) => current.filter((_, i) => i !== index))}
        />
      )}

      {canUpload && rejected > 0 && (
        <p className="text-xs text-danger">
          {rejected === 1 ? 'Один файл не будет загружен' : `${rejected} файла не будут загружены`}:
          портал принимает только перечисленные типы.
        </p>
      )}

      <UploadQueueList items={queue.items} />

      {failure && (
        <ErrorState
          title={projectId ? 'Не удалось завершить загрузку' : 'Проект не создан'}
          code={failure.code}
          description={failure.text}
        />
      )}
    </Dialog>
  );
};
