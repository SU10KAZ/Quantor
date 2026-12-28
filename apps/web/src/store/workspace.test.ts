import { beforeEach, describe, expect, it } from 'vitest';

import { resetSheetPanels, useWorkspaceStore } from './workspace';

beforeEach(() => useWorkspaceStore.setState({ mode: 'sheets', leftTab: 'documents' }));

describe('хранилище рабочей области: режим и левая вкладка', () => {
  it('по умолчанию лист открывается в режиме CAD', () => {
    expect(useWorkspaceStore.getInitialState().mode).toBe('cad');
  });

  it('режим CAD не меняет левую вкладку, и наоборот', () => {
    const store = useWorkspaceStore.getState();
    store.setMode('cad');
    expect(useWorkspaceStore.getState()).toMatchObject({ mode: 'cad', leftTab: 'documents' });

    store.setLeftTab('takeoff');
    expect(useWorkspaceStore.getState()).toMatchObject({ mode: 'cad', leftTab: 'takeoff' });

    store.setMode('sheets');
    expect(useWorkspaceStore.getState()).toMatchObject({ mode: 'sheets', leftTab: 'takeoff' });
  });

  it('setLeftTab("cad") (адрес ?tab=cad) включает режим, вкладку не трогает', () => {
    useWorkspaceStore.getState().setLeftTab('recognition');
    useWorkspaceStore.getState().setLeftTab('cad');
    expect(useWorkspaceStore.getState()).toMatchObject({ mode: 'cad', leftTab: 'recognition' });
  });
});

describe('правая панель листа', () => {
  it('по умолчанию закрыта: лист открывается чертежом', () => {
    expect(useWorkspaceStore.getInitialState()).toMatchObject({
      rightCollapsed: true,
      compactPane: null,
    });
  });

  it('открывается и закрывается; список листов на узком экране закрытие не трогает', () => {
    const store = useWorkspaceStore.getState();
    store.openRight();
    expect(useWorkspaceStore.getState()).toMatchObject({
      rightCollapsed: false,
      compactPane: 'right',
    });
    store.closeRight();
    expect(useWorkspaceStore.getState()).toMatchObject({ rightCollapsed: true, compactPane: null });

    store.setCompactPane('left');
    store.closeRight();
    expect(useWorkspaceStore.getState().compactPane).toBe('left');
  });

  it('ушли со страницы: следующий лист снова открывается планом без панели', () => {
    useWorkspaceStore.setState({
      mode: 'sheets',
      leftTab: 'takeoff',
      rightCollapsed: false,
      tool: 'pan',
      overlayVisible: true,
    });
    resetSheetPanels();
    expect(useWorkspaceStore.getState()).toMatchObject({
      mode: 'cad',
      leftTab: 'documents',
      rightCollapsed: true,
      tool: 'pointer',
      overlayVisible: false,
    });
  });
});
