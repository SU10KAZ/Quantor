'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { Suspense, useRef, useState, ViewTransition } from 'react';

import { CreateProjectDialog } from '@/components/projects/CreateProjectDialog';
import { TenderHubDialog } from '@/components/projects/TenderHubDialog';
import { ProjectsGridSkeleton } from '@/components/projects/ProjectsGrid';
import { LibraryResults, type LibraryTab } from '@/components/projects/LibraryResults';
import { IfcPreview } from '@/components/projects/IfcPreview';
import { AccountMenu } from '@/components/shell/AccountMenu';
import { QuantorMark } from '@/components/shell/QuantorMark';
import {
  Button,
  ThemeToggle,
  EmptyState,
  ErrorState,
  SearchInput,
  SegmentedControl,
} from '@/components/ui';
import { DOCUMENTS_FORMS, PROJECTS_FORMS, countOf } from '@/lib/format';
import { useHasPermission } from '@/lib/session';
import { useFeatures, useProjects, type ProjectsParams } from '@/lib/queries';

/**
 * Список проектов — точка входа в портал.
 *
 * Поиск и сортировка живут в состоянии страницы, а не в URL: пока это единственный
 * список, и разделяемая ссылка на отфильтрованный вид никому не нужна. Как только
 * появится второй такой экран, параметры переедут в строку адреса.
 */

const ProjectsPage = () => {
  const router = useRouter();
  // Открытый диалог живёт в адресе: на него можно дать ссылку, и /projects/new ведёт сюда же.
  const searchParams = useSearchParams();
  const create = useHasPermission('project.create');
  const upload = useHasPermission('document.upload');
  const tender = useHasPermission('tender_import.create_project');
  const creating = create && searchParams.get('create') === '1';
  // Источник тоже в адресе: на окно выбора тендера можно дать ссылку.
  const picking = tender && searchParams.get('tenderhub') === '1';

  const features = useFeatures();

  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<ProjectsParams['sort']>('recent');

  const [offset, setOffset] = useState(0);
  const [choice, setChoice] = useState<LibraryTab>('all');
  const [rows, setRows] = useState(true);
  const [drag, setDrag] = useState(false);
  const [picked, setPicked] = useState<File[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const cad = features['cad.export'] === true;
  const ifc = cad && features['cad.ifc_export'] === true;
  const tab = !cad || (choice === 'ifc' && !ifc) ? 'all' : choice;
  // Для IFC сервер отдаёт последнюю выгрузку отдельно по каждому проекту.
  const pageSize = tab === 'ifc' ? 10 : 50;
  const params: ProjectsParams = { search, sort, limit: pageSize, offset };
  const { data, isPending, isError, error, refetch } = useProjects(params);
  const start = (files: File[]) => {
    setPicked(files);
    router.push('/projects?create=1');
  };
  const go = (id: LibraryTab) => {
    setChoice(id);
    setOffset(0);
  };
  const tabs: { key: LibraryTab; label: string; path: string }[] = [
    {
      key: 'all',
      label: 'Мои проекты',
      path: 'M2 7a2 2 0 0 1 2-2h6l2 3h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z M2 11h20',
    },
    {
      key: 'review',
      label: 'На проверке',
      path: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 12l3 3 6-7',
    },
    { key: 'ifc', label: 'Готовые IFC', path: 'M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5M12 12v10' },
  ];
  return (
    <>
      <div className="q-library">
        <aside className="q-rail">
          <Link
            className="q-brand"
            href="/projects"
            aria-label="Quantor — к списку проектов"
            onClick={() => {
              go('all');
              setSearch('');
            }}
          >
            <QuantorMark />
            Quantor
          </Link>
          <div role="group" aria-label="Библиотека">
            {tabs
              .filter((t) => t.key === 'all' || (t.key === 'review' ? cad : ifc))
              .map((t) => (
                <button
                  key={t.key}
                  type="button"
                  aria-pressed={t.key === tab}
                  onClick={() => go(t.key)}
                >
                  <svg
                    width="17"
                    height="17"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.7"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    aria-hidden="true"
                  >
                    <path d={t.path} />
                  </svg>
                  {t.label}
                </button>
              ))}
          </div>
        </aside>
        <main className="q-content touch-scope">
          <header className="q-tools">
            <SearchInput
              label="Поиск по названию"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setOffset(0);
              }}
              onClear={() => {
                setSearch('');
                setOffset(0);
              }}
              className="min-w-0 flex-1 max-w-[470px]"
            />
            <div className="q-actions">
              <IfcPreview />
              <ThemeToggle />
              <AccountMenu />
            </div>
          </header>
          <div className="q-heading">
            <h1 aria-label={tab === 'all' ? 'Проекты' : undefined}>
              {tabs.find((t) => t.key === tab)?.label}
            </h1>
            <div className="q-flex">
              {tender && features['integrations.tenderhub'] === true && (
                <Button onClick={() => router.push('/projects?tenderhub=1')}>Из TenderHUB</Button>
              )}
              {create && (
                <Button
                  variant={tab === 'all' && !search ? 'default' : 'primary'}
                  onClick={() => start([])}
                >
                  + Создать проект
                </Button>
              )}
            </div>
          </div>
          {!create && searchParams.get('create') === '1' && (
            <p role="status">
              Для создания проекта нужны права инженера. Вы можете открыть доступный проект ниже.
            </p>
          )}
          {create && upload && tab === 'all' && !search && offset === 0 && (
            <section
              aria-label="Новый проект из PDF"
              className={'q-hero' + (drag ? ' q-over' : '')}
              onDragOver={(event) => {
                event.preventDefault();
                setDrag(true);
              }}
              onDragLeave={() => setDrag(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDrag(false);
                const list = Array.from(event.dataTransfer.files);
                if (list.length) start(list);
              }}
            >
              <div>
                <h2>{ifc ? 'Из PDF в 3D-модель' : cad ? 'Из чертежей в 3D' : 'Чертежи проекта'}</h2>
                <p>
                  {ifc
                    ? 'Добавьте распознанные чертежи, проверьте здание и получите IFC.'
                    : cad
                      ? 'Загрузите проектную документацию, проверьте листы и откройте модель здания.'
                      : 'Загрузите чертежи PDF или пакет распознавания в новый проект.'}
                </p>
                <div className="q-flex">
                  <Button variant="primary" onClick={() => input.current?.click()}>
                    <svg
                      width="16"
                      height="16"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M12 15V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
                    </svg>
                    Загрузить PDF
                  </Button>
                  <span className="hidden text-sm text-muted sm:inline">
                    или перетащите файлы сюда
                  </span>
                </div>
                <input
                  ref={input}
                  hidden
                  type="file"
                  accept=".pdf,application/pdf"
                  multiple
                  aria-label="Выбрать PDF"
                  onChange={(e) => {
                    const list = Array.from(e.target.files ?? []);
                    e.target.value = '';
                    if (list.length) start(list);
                  }}
                />
              </div>
            </section>
          )}
          <div className="q-line">
            <p>
              {data
                ? tab !== 'all' || data.total > data.items.length
                  ? countOf(data.total, PROJECTS_FORMS)
                  : summaryLine(data.total, documentTotal(data.items))
                : null}
            </p>
            <div className="q-flex">
              <SortToggle
                value={sort}
                onChange={(s) => {
                  setSort(s);
                  setOffset(0);
                }}
              />
              {tab !== 'ifc' && (
                <div className="q-switch">
                  {['Список', 'Карточки'].map((name, i) => (
                    <button
                      type="button"
                      key={name}
                      onClick={() => setRows(i === 0)}
                      title={name}
                      aria-label={name}
                      aria-pressed={rows === (i === 0)}
                    >
                      <svg
                        width="16"
                        height="16"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path
                          d={
                            i === 0
                              ? 'M4 5h16M4 12h16M4 19h16'
                              : 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z'
                          }
                        />
                      </svg>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
          {isPending && <ProjectsGridSkeleton />}
          {isError && (
            <ErrorState
              title="Не удалось загрузить проекты"
              description={
                error instanceof Error ? 'Проверьте подключение и повторите попытку.' : undefined
              }
              onRetry={() => void refetch()}
            />
          )}
          {data && data.items.length === 0 && !isError && (
            <EmptyState
              title={search ? 'Ничего не найдено' : 'Проектов пока нет'}
              description={
                search
                  ? 'Попробуйте изменить запрос — поиск идёт по названию проекта.'
                  : !create
                    ? 'В этом рабочем пространстве пока нет доступных проектов.'
                    : 'Создайте проект и загрузите распознанный пакет или PDF проектной документации.'
              }
            />
          )}
          {data && !isError && data.items.length > 0 && (
            <LibraryResults tab={tab} projects={data.items} rows={rows} />
          )}
          {data && (offset > 0 || data.total > pageSize) && (
            <div className="q-line">
              <Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - pageSize))}>
                Назад
              </Button>
              <span>
                Проекты {offset + 1}–{offset + data.items.length} из {data.total}
              </span>
              <Button
                disabled={offset + pageSize >= data.total}
                onClick={() => setOffset(offset + pageSize)}
              >
                Далее
              </Button>
            </div>
          )}
        </main>
      </div>
      <CreateProjectDialog
        key={creating ? 'create' : 'closed'}
        open={creating}
        initialFiles={creating ? picked : []}
        onClose={() => {
          setPicked([]);
          router.push('/projects');
        }}
      />
      <TenderHubDialog open={picking} onClose={() => router.push('/projects')} />
    </>
  );
};

const summaryLine = (projects: number, documents: number): string =>
  projects === 0
    ? 'Все проекты'
    : `${countOf(projects, PROJECTS_FORMS)} · ${countOf(documents, DOCUMENTS_FORMS)}`;

const documentTotal = (items: readonly { document_count: number }[] | undefined): number =>
  (items ?? []).reduce((sum, item) => sum + item.document_count, 0);

interface ISortToggleProps {
  value: ProjectsParams['sort'];
  onChange: (value: ProjectsParams['sort']) => void;
}

const SORT_OPTIONS = [
  { value: 'recent', label: 'По изменению' },
  { value: 'name', label: 'По названию' },
] as const;

/**
 * Порядок списка.
 *
 * Без рамки и дорожки: выбранный сегмент виден акцентом (6,4:1 к фону), и обводить
 * группу контуром незачем — на тёмной теме он читался как белый прямоугольник.
 */
const SortToggle = ({ value, onChange }: ISortToggleProps) => (
  <SegmentedControl
    label="Сортировка"
    value={value === 'name' ? 'name' : 'recent'}
    options={SORT_OPTIONS}
    onChange={onChange}
  />
);

/**
 * useSearchParams требует границы приостановки: без неё маршрут не может быть
 * предрендерен статически.
 */
const ProjectsRoute = () => (
  <Suspense fallback={null}>
    {/* Направление перехода задают ссылки: вглубь — влево, назад — вправо.
        default: 'none' оставляет без движения переходы без типа — возврат
        кнопкой браузера и обновление данных. */}
    <ViewTransition
      enter={{ 'nav-forward': 'nav-forward', 'nav-back': 'nav-back', default: 'none' }}
      exit={{ 'nav-forward': 'nav-forward', 'nav-back': 'nav-back', default: 'none' }}
      default="none"
    >
      <ProjectsPage />
    </ViewTransition>
  </Suspense>
);

export default ProjectsRoute;
