import { Button, cx } from '@/components/ui';
import { IconReset } from '@/components/ui/icons';

interface IBuildingSectionsProps {
  active: 'model' | 'floors' | 'list' | 'sheets' | 'monolith' | 'mep';
  canShowModel: boolean;
  /** Вкладка сетей: только при открытом флаге расчётов. */
  canShowMep: boolean;
  grid?: string;
  fetching: boolean;
  onChange: (query: string) => void;
  onRefresh: () => void;
}

export const BuildingSections = ({
  active,
  canShowModel,
  canShowMep,
  grid,
  fetching,
  onChange,
  onRefresh,
}: IBuildingSectionsProps) => {
  const sections = [
    { key: 'model', label: '3D-модель', query: 'source=masks', disabled: !canShowModel },
    ...(grid !== undefined
      ? [
          {
            key: 'floors',
            label: 'Поэтажный расчёт',
            query: `source=masks&grid=${encodeURIComponent(grid)}`,
          },
        ]
      : []),
    { key: 'monolith', label: 'Объёмы монолита', query: 'source=monolith' },
    { key: 'list', label: 'Приёмка КР', query: 'source=masks&list=1' },
    { key: 'sheets', label: 'Конструкции по листам', query: 'source=sheets' },
    ...(canShowMep ? [{ key: 'mep', label: 'ВИС (ЭОМ СС)', query: 'source=mep' }] : []),
  ];
  return (
    <nav
      aria-label="Источник здания"
      className="flex shrink-0 items-center gap-2 border-b border-border bg-surface px-3 md:px-4"
    >
      <select
        aria-label="Раздел здания"
        className="h-11 min-w-0 flex-1 bg-surface font-medium text-text lg:hidden"
        value={sections.find((s) => s.key === active)?.query}
        onChange={(e) => onChange(e.target.value)}
      >
        {sections.map((s) => (
          <option key={s.key} value={s.query} disabled={s.disabled}>
            {s.label}
          </option>
        ))}
      </select>
      <div className="hidden items-center gap-5 lg:flex">
        {sections.map((s) => (
          <button
            type="button"
            key={s.key}
            className={cx(
              'h-11 cursor-pointer border-b-2 text-sm font-medium whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-50',
              active === s.key
                ? 'border-accent text-accent'
                : 'border-transparent text-muted hover:text-text',
            )}
            aria-current={active === s.key ? 'page' : undefined}
            disabled={s.disabled}
            onClick={() => onChange(s.query)}
          >
            {s.label}
          </button>
        ))}
      </div>
      {active !== 'monolith' && (
        <Button
          variant="ghost"
          className="ml-auto"
          aria-label="Обновить маски"
          title="Обновить данные и пересчитать по маскам"
          loading={fetching}
          icon={<IconReset />}
          onClick={onRefresh}
        >
          <span className="hidden sm:inline">Обновить</span>
        </Button>
      )}
    </nav>
  );
};
