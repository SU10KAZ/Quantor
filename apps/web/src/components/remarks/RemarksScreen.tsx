'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useState, type FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import {
  Button,
  EmptyState,
  ErrorState,
  SegmentedControl,
  SkeletonRows,
  cx,
} from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { cadAccess } from '@/lib/cad/access';
import { cadErrorText } from '@/lib/cad/errors';
import {
  REMARK_FILTERS,
  defaultRemarkFilter,
  matchesRemarkFilter,
  matchesRemarkSearch,
  parseRemarkFilter,
  remarkRef,
  type RemarkFilter,
} from '@/lib/cad/remark-list';
import { useCadProjectRemarks, useExportCadRemarks } from '@/lib/cad/remark-thread-queries';
import { extractCode } from '@/lib/errors';
import { useFeatures, useMeta, useProject } from '@/lib/queries';
import { useSession } from '@/lib/session';

import { RemarkCard } from './RemarkCard';
import { RemarkList } from './RemarkList';

/**
 * Замечания проекта (ADR-0066). Фильтр и выбранное замечание - в адресе, поэтому «назад» работает.
 * Ниже lg карточка занимает место списка и возвращается кнопкой «К списку».
 */

interface IScreenProps {
  readonly projectId: string;
}

const MAIN =
  'min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-5)] md:px-[var(--s-7)] lg:min-h-0 lg:overflow-hidden';

export const RemarksScreen: FC<IScreenProps> = ({ projectId }) => {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const meta = useMeta();
  const access = cadAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const remarks = useCadProjectRemarks(projectId, access === 'open');
  const userId = useSession().data?.user?.id ?? null;
  const exporting = useExportCadRemarks(projectId);
  const [search, setSearch] = useState('');

  if (access === 'pending') {
    return (
      <main className={MAIN}>
        <SkeletonRows rows={6} />
      </main>
    );
  }

  if (access === 'hidden') {
    return (
      <main className={MAIN}>
        <EmptyState title="Страница не найдена" />
      </main>
    );
  }

  const items = remarks.data?.items ?? [];
  const counts = remarks.data?.counts ?? null;
  const filter =
    parseRemarkFilter(params.get('filter')) ?? (counts ? defaultRemarkFilter(counts) : 'open');
  const selected = params.get('remark');
  // Выбранное ищется во всём списке: после действия оно уходит из фильтра, а карточка остаётся.
  const card = items.find((item) => remarkRef(item) === selected) ?? null;
  const visible = items.filter(
    (item) => matchesRemarkFilter(item, filter, userId) && matchesRemarkSearch(item, search),
  );
  const numbers: Readonly<Record<RemarkFilter, number | null>> = {
    open: counts?.open ?? null,
    mine: counts?.mine_open ?? null,
    check: counts?.fixed ?? null,
    closed: counts?.closed ?? null,
  };

  const go = (nextFilter: RemarkFilter, nextRemark: string | null) => {
    const next = new URLSearchParams(params.toString());
    next.set('filter', nextFilter);
    if (nextRemark === null) next.delete('remark');
    else next.set('remark', nextRemark);
    router.push(`${pathname}?${next.toString()}`, { scroll: false });
  };

  return (
    <>
      <TopBar
        crumbs={[
          { label: 'Проекты', href: '/projects' },
          { label: project.data?.name ?? '…', href: `/projects/${projectId}` },
          { label: 'Замечания' },
        ]}
      />
      <main className={MAIN}>
        <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-[var(--s-5)] lg:h-full">
          <div className="flex flex-wrap items-center gap-[var(--s-4)]">
            <SegmentedControl<RemarkFilter>
              label="Фильтр замечаний"
              layout="wrap"
              value={filter}
              onChange={(value) => go(value, null)}
              className="[&>button]:min-h-[var(--h-ctl)] max-md:[&>button]:min-h-[44px]"
              options={REMARK_FILTERS.map(({ value, label }) => ({
                value,
                label: numbers[value] === null ? label : `${label} ${numbers[value]}`,
              }))}
            />
            <ClearableInput
              label="Поиск замечаний"
              placeholder="Текст, лист, исполнитель"
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              onClear={() => setSearch('')}
              wrapperClassName="min-w-0 flex-1 basis-[220px]"
            />
            <Button
              disabled={exporting.isPending || items.length === 0}
              onClick={() => exporting.mutate()}
              className="max-md:h-[44px]"
            >
              Выгрузить в Excel
            </Button>
          </div>
          {exporting.isError && (
            <p role="alert" className="text-xs text-danger">
              Не удалось выгрузить в Excel. {cadErrorText(exporting.error)}
            </p>
          )}

          {remarks.isPending && <SkeletonRows rows={6} />}
          {remarks.isError && (
            <ErrorState
              title="Замечания не загрузились"
              code={extractCode(remarks.error)}
              description={cadErrorText(remarks.error)}
              onRetry={() => void remarks.refetch()}
            />
          )}
          {remarks.data && items.length === 0 && (
            <EmptyState
              title="Замечаний пока нет"
              description="Замечание ставится на листе CAD: отметьте участок в разделе «Замечания»."
            />
          )}
          {items.length > 0 && (
            <div className="grid min-w-0 grid-cols-1 items-start gap-[var(--s-5)] lg:min-h-0 lg:flex-1 lg:grid-cols-2 lg:grid-rows-[minmax(0,1fr)]">
              <div
                className={cx(
                  'min-w-0 lg:h-full lg:overflow-y-auto lg:overscroll-contain',
                  card !== null && 'max-lg:hidden',
                )}
              >
                {visible.length > 0 ? (
                  <RemarkList
                    items={visible}
                    selected={selected}
                    onSelect={(item) => go(filter, remarkRef(item))}
                  />
                ) : (
                  <p className="text-sm text-muted">По этому фильтру замечаний нет.</p>
                )}
              </div>
              <div
                className={cx(
                  'flex min-w-0 flex-col gap-[var(--s-4)] lg:h-full lg:overflow-y-auto lg:overscroll-contain',
                  card === null && 'max-lg:hidden',
                )}
              >
                {card ? (
                  <>
                    <Button
                      onClick={() => go(filter, null)}
                      className="self-start max-md:h-[44px] lg:hidden"
                    >
                      К списку
                    </Button>
                    <RemarkCard key={remarkRef(card)} projectId={projectId} item={card} />
                  </>
                ) : (
                  <p className="text-sm text-muted">Выберите замечание в списке.</p>
                )}
              </div>
            </div>
          )}
        </div>
      </main>
    </>
  );
};
