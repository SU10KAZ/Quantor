const WORKSPACE_PATH = /^\/projects\/[^/]+\/workspace\/?$/;

/** Рабочая область листа: на узком экране у неё свои кнопки внизу, общие элементы портала мешают. */
export const isWorkspacePath = (pathname: string | null): boolean =>
  pathname !== null && WORKSPACE_PATH.test(pathname);
