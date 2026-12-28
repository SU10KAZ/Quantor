# Треки проекта

Портал автоматизированного подсчёта строительных объёмов по проектной документации.
Трек «Модель здания» (версия тендера, разбор PDF, JSON для Revit) — [ADR-0035](../../adr/0035-model-zdaniya-i-versiya-tendera.md)
и [план](../../building-model/00-plan.md); его исключения из запретов `AGENTS.md` действуют только внутри контура за флагом
`model.auto`, и этот флаг закрыт до условий ADR-0035.
Пилот CAD PDF→DXF (3D DXF для AutoCAD вместо Revit) — [ADR-0036](../../adr/0036-pilot-cad-v-boyu-i-3d-dxf.md): флаг
`cad.export` на одно пространство, отдельный сервис `quantor-cad-worker`; PyMuPDF, Shapely и Pillow — только в его образе.
Подсчёт кладки и монолита в пилоте CAD и сверка с ВОР Заказчика — [ADR-0038](../../adr/0038-podschyot-kladki-i-monolita-v-pilote-cad.md):
контур «Конструкции CAD» за `cad.export`, скрипт `tools/cad_walls` в исполнителе CAD, не обмер и не calc.
Монолит по схемам КР — [ADR-0061](../../adr/0061-monolit-po-skhemam-kr-v-konture-cad.md): генератор `cad_monolith`,
контур «Конструкции CAD» за `cad.export`, 3D — от модели Quantor.
Модель здания одна — модель Quantor, IFC — формат её выгрузки, входящие IFC — слой для сравнения
([ADR-0071](../../adr/0071-odna-model-zdaniya-ifc-kak-vygruzka.md)); ветку IFC → QMP не развивать.
Работа ведётся по пакету промтов `_prompts/stage2b_ai_geometry_qwen/` строго по порядку,
по одному промту за раз. Параллельно идёт изолированный MEP-эксперимент по пакету
`_prompts/mep_p_to_rd_v3/` (правила — [docs/ai/rules/mep.md](mep.md)). Третий трек — расчётный контур стадии П
по пакету `_prompts/calc_portal_stage_p/`, по одному промту, STOP после каждого
([ADR-0030](../../adr/0030-raschyotnyj-kontur-stadii-p.md), правила — [docs/ai/rules/calc.md](calc.md)).
Параллельно ему — пожаротушение в контуре calc по пакету `_prompts/calc_fire_stage_p/` (F00–F13), так же
по одному промту ([ADR-0033](../../adr/0033-pozharotushenie-v-raschyotnom-konture.md),
[ADR-0034](../../adr/0034-avtomaticheskaya-trassirovka-pozharotusheniya.md), правила — [docs/ai/rules/fire.md](fire.md)).
Ручной пилот `_prompts/faststart_manual_pilot/`: P00–P02 закрыты, P03–P08 — на паузе (решение владельца
2026-09-28).
