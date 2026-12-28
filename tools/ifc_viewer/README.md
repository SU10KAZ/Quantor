# Просмотр IFC

Изолированное окно просмотра локального файла или готовой выгрузки Quantor. Файл разбирается через web-ifc в Worker, геометрия рисуется через Three.js. Нет отправки выбранного файла, записи на сервер, расчёта объёмов или импорта в проект. Страница apps/web/public/ifc.html включает модуль WebAssembly, скрипты, уведомления о лицензиях и синтетический образец. Загружается только при открытии просмотра. Требуется WebGL 2.

Сборка из tools/ifc_viewer при изменении исходников

```sh
npm ci
npm run build
cp 'Quantor IFC.html' ../../apps/web/public/ifc.html
```

Контроль из apps/web

```sh
./node_modules/.bin/vitest run src/components/projects/IfcPreview.test.tsx src/components/projects/building3d/BuildingIfcExport.test.tsx
```

Для ручной проверки откройте «Проекты» → «Открыть IFC» → «Открыть пример». В образце 504 элемента, на этаже 84. Проверьте общий вид, вид сверху, выбор стены и обе темы. Файлы IFCZIP необходимо предварительно распаковать.
