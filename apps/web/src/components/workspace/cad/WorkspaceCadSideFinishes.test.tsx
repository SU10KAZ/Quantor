import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const panel = vi.hoisted(() => vi.fn());

vi.mock('@/lib/session', () => ({ useHasPermission: () => false }));

vi.mock('@/components/cad/finishes/CadFinishPanel', () => ({
  CadFinishPanel: (props: {
    load: boolean;
    pageIndex: number | null;
    onOpenTab?: (id: 'zones' | 'constructions') => void;
  }) => {
    panel(props);
    return (
      <button type="button" onClick={() => props.onOpenTab?.('zones')}>
        панель отделки
      </button>
    );
  },
}));
vi.mock('@/components/cad/viewer/CadZonesPanel', () => ({
  CadZonesPanel: () => <p>панель зон</p>,
}));
// Сверка зон читает сервер: в тесте раздела «Отделка» она не нужна.
vi.mock('@/components/cad/viewer/CadZonesQuality', () => ({ CadZonesQuality: () => null }));
vi.mock('@/components/cad/CadJobDetail', () => ({ CadJobDetail: () => <p>ход задания</p> }));
vi.mock('@/components/cad/CadResult', () => ({ CadResult: () => <p>результат</p> }));
vi.mock('@/components/cad/viewer/CadFilesSection', () => ({ CadFilesSection: () => <p>файлы</p> }));

import type { IWorkspaceCadSideProps, IWorkspaceCadZones } from './types';
import { WorkspaceCadSide, type IWorkspaceCadSidePipeline } from './WorkspaceCadSide';

const ZONES = { activeId: 'z1', onActivate: vi.fn() } as unknown as IWorkspaceCadZones;
const FINISHES = { projectId: 'p1', revisionId: 'r1', pageIndex: 3, load: true };

const mount = (patch: Partial<IWorkspaceCadSideProps> & IWorkspaceCadSidePipeline = {}) =>
  render(
    <WorkspaceCadSide
      state="none"
      sheetLabel="1"
      loadError={null}
      onRetry={vi.fn()}
      job={null}
      convert={null}
      viewLoading={false}
      viewError={null}
      view={null}
      zones={ZONES}
      finishes={FINISHES}
      {...patch}
    />,
  );

describe('раздел «Отделка» правой панели CAD', () => {
  beforeEach(() => {
    panel.mockClear();
  });

  it('вкладка «Отделка» временно скрыта даже при переданных zones и finishes', () => {
    mount();
    // На проверке у листа без задания остался один «Лист»: показан без вкладок.
    expect(screen.queryByRole('tab')).toBeNull();
    expect(screen.queryByText('панель отделки')).toBeNull();
    expect(screen.getByText('Лист ещё не считали')).toBeInTheDocument();
  });

  it('CadFinishPanel не монтируется и не запрашивает ведомость отделки', () => {
    mount({ sideTab: 'finishes' });
    expect(panel).not.toHaveBeenCalled();
    expect(screen.queryByText('панель отделки')).toBeNull();
  });

  it('без finishes вкладки «Отделка» также нет', () => {
    mount({ finishes: null });
    expect(screen.queryByRole('tab', { name: 'Отделка' })).toBeNull();
  });
});
