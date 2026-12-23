#!/usr/bin/env node
/**
 * Общая база для разных нейронок (docs/ai): состояние работы и журнал опытов.
 * Пример: node scripts/ai.mjs resume kr-masks
 */
import { fail, out, warn } from './ai/base.mjs';
import { exp } from './ai/exp.mjs';
import { resume } from './ai/resume.mjs';
import { check } from './ai/validate.mjs';

const HELP = `Общая база нейронок (docs/ai).

  resume [track]            состояние трека и живая сводка git
  check                     проверить базу
  exp add [--file run.json] дописать прогон (из файла или stdin)
  exp report                пересобрать experiments/REPORT.md
  exp list                  задачи и число прогонов
  help                      эта справка`;

const [command, ...args] = process.argv.slice(2);
if (command === 'resume') resume(args[0]);
else if (command === 'check') check();
else if (command === 'exp') exp(args);
else if (command === undefined || command === 'help') out(HELP);
else {
  fail(`неизвестная команда ${command}`);
  warn(HELP);
}
