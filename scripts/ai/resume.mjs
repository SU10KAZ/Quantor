/** Команда resume: состояние трека, живая сводка git и признаки устаревания. */

import { existsSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fail, git, out, read, rel, root, stateDir, statePath } from './base.mjs';
import { tracks, updatedAt } from './validate.mjs';
import { printWorkers } from './workers.mjs';

const changedFiles = () => {
  const raw = git('status', '--porcelain', '-z', '--untracked-files=all');
  if (raw == null) return null;
  const parts = raw.split('\0');
  const files = [];
  for (let i = 0; i < parts.length; i += 1) {
    if (!parts[i]) continue;
    const code = parts[i].slice(0, 2);
    files.push({ code, path: parts[i].slice(3) });
    // У переименования и копии следом идёт исходный путь.
    if (/[RC]/.test(code)) i += 1;
  }
  return files;
};

/** Незакоммиченные файлы вне docs/ai, изменённые позже limit. */
const newerFiles = (files, limit) => {
  const cdup = git('rev-parse', '--show-cdup')?.trim() ?? '';
  const own = `${git('rev-parse', '--show-prefix')?.trim() ?? ''}docs/ai/`;
  return files
    .map(({ path }) => path)
    .filter((path) => {
      if (path.startsWith(own)) return false;
      try {
        return statSync(resolve(root, cdup, path)).mtimeMs > limit;
      } catch {
        return false;
      }
    });
};

/**
 * Коммиты новее состояния: после последнего коммита файла состояния, а пока он не закоммичен
 * или изменён в дереве — с датой позже limit. Коммиты только по docs/ai не считаются.
 */
const newerCommits = (stateFile, limit) => {
  const saved = git('log', '-1', '--format=%H', '--', stateFile)?.trim();
  const committed = saved && !git('status', '--porcelain', '--', stateFile)?.trim();
  const range = committed ? [`${saved}..HEAD`] : [];
  const paths = ['--', '.', ':(exclude)docs/ai'];
  const log = git('log', '--format=%ct %h %s', ...range, ...paths) ?? '';
  return log
    .split('\n')
    .filter(Boolean)
    .map((line) => line.split(' '))
    .filter(([time]) => committed || Number(time) * 1000 > limit)
    .map(([, ...commit]) => commit.join(' '));
};

const printList = (title, items, max) => {
  if (!items.length) return;
  out(title);
  for (const item of items.slice(0, max)) out(`  ${item}`);
  if (items.length > max) out(`  и ещё ${items.length - max}`);
};

const printNewer = (files, updated, stateFile) => {
  // В строке «Обновлено» нет секунд — вся названная минута считается актуальной.
  const limit = updated.getTime() + 59_999;
  const commits = newerCommits(stateFile, limit);
  const newer = newerFiles(files, limit);
  if (!commits.length && !newer.length) return;
  out('\nВНИМАНИЕ: состояние могло устареть. Новее него:');
  printList('Коммиты:', commits, 5);
  printList('Файлы дерева:', newer, 10);
  out('Это может быть работа другого трека. Своё — сверить и дописать в состояние.');
};

const printGit = (updated, stateFile) => {
  const files = changedFiles();
  if (files == null) return out('\n## Git\nСводка недоступна: нет git или это не репозиторий.');
  const branch = git('branch', '--show-current')?.trim() || '(отсоединённый HEAD)';
  const commit = git('log', '-1', '--format=%h %s')?.trim() || 'коммитов нет';
  out(`\n## Git\nВетка: ${branch}\nHEAD: ${commit}`);
  out(`Незакоммиченные файлы: ${files.length || 'нет'}`);
  for (const file of files.slice(0, 30)) out(`  ${file.code} ${file.path}`);
  if (files.length > 30) out(`  и ещё ${files.length - 30}`);
  out(`Worktree:\n${git('worktree', 'list')?.trimEnd() ?? ''}`);
  if (updated) printNewer(files, updated, stateFile);
};

export const resume = (name) => {
  const available = tracks();
  let track = name;
  if (track === undefined) {
    if (!existsSync(statePath)) return fail(`нет ${rel(statePath)}`);
    const table = read(statePath)
      .split('\n')
      .filter((line) => line.startsWith('|'));
    out(table.join('\n'));
    const active = table.filter((line) => /(?<!\p{L}|не )активен(?!\p{L})/iu.test(line));
    const linked = active.length === 1 && /\]\(state\/([^)#]+)\.md\)/.exec(active[0]);
    if (linked && available.includes(linked[1])) track = linked[1];
  } else if (!available.includes(track)) {
    return fail(`неизвестный трек ${track}. Доступные: ${available.join(', ') || 'нет'}`);
  }
  let updated = null;
  let stateFile = null;
  if (track !== undefined) {
    stateFile = join(stateDir, `${track}.md`);
    const text = read(stateFile);
    updated = updatedAt(text);
    printWorkers(track);
    out(`\n${text.trimEnd()}`);
  }
  printGit(updated, stateFile);
};
