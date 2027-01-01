# Architecture Decision Records

Короткие записи о принятых архитектурных решениях. Формат: Контекст → Решение → Последствия →
Отвергнутые альтернативы.

ADR не переписываются задним числом. Если решение меняется — добавляется новая запись,
а старая помечается как заменённая.

| №                                                                             | Решение                                                                                      | Статус                 |
| ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- | ---------------------- |
| [0000](0000-otstuplenie-ot-obshchego-steka.md)                                | Отступление от общего стека каталога Odintsov                                                | Принято                |
| [0001](0001-granicy-monorepozitoriya.md)                                      | Границы монорепозитория                                                                      | Принято                |
| [0002](0002-hranenie-binarnyh-fajlov.md)                                      | Объектное хранилище для бинарных файлов                                                      | Принято                |
| [0003](0003-neizmenyaemye-revizii.md)                                         | Неизменяемые Document + DocumentRevision                                                     | Принято                |
| [0004](0004-arhitektura-prosmotrshchika.md)                                   | Архитектура просмотрщика: base + overlay                                                     | Принято                |
| [0005](0005-abstrakciya-zadanij.md)                                           | Абстракция асинхронных заданий                                                               | Принято                |
| [0006](0006-shlyuz-modelej.md)                                                | Шлюз моделей, нейтральный к провайдеру                                                       | Принято                |
| [0007](0007-import-raspoznannogo-paketa.md)                                   | Импорт распознанного пакета legacy-v1                                                        | Принято                |
| [0008](0008-koordinaty-i-proishozhdenie.md)                                   | Координаты и происхождение данных                                                            | Принято                |
| [0009](0009-python-i-lokalnyj-tuling.md)                                      | Python 3.12 и локальный тулинг                                                               | Принято                |
| [0010](0010-orkestrator-buduschego-konvejera.md)                              | Оркестратор будущего конвейера                                                               | принято                |
| [0011](0011-integraciya-s-tenderhub.md)                                       | Интеграция с TenderHUB                                                                       | принято                |
| [0012](0012-granica-autentifikacii-i-avtorizacii.md)                          | Граница аутентификации и авторизации                                                         | принято, уточнён 0031  |
| [0013](0013-granica-razvyortyvaniya-admin-console.md)                         | Граница развёртывания админ-контура                                                          | принято                |
| [0014](0014-otdelnyj-ispolnitel-zadanij.md)                                   | Отдельный исполнитель заданий                                                                | принято                |
| [0015](0015-sloi-nalozheniya-na-canvas2d.md)                                  | Слои наложения на Canvas2D до замера                                                         | принято                |
| [0016](0016-kanonicheskaya-geometriya-stranicy-pdf.md)                        | Каноническая геометрия страницы PDF на сервере                                               | принято                |
| [0017](0017-chislennaya-granica-hranenie-i-raschyot.md)                       | Численная граница: хранение десятичное, расчёт float64                                       | принято                |
| [0018](0018-kalibrovka-masshtaba-cherteja.md)                                 | Калибровка масштаба: мм на точку PDF, неизменяемо                                            | принято                |
| [0019](0019-takeoff-item-i-measurement.md)                                    | TakeoffItem и Measurement: строка обмера и геометрия                                         | принято                |
| [0020](0020-napravlenie-stage-2b-ai-geometry-lab.md)                          | Направление Stage 2B: AI Geometry Lab вместо Auto Count                                      | принято                |
| [0021](0021-oflajn-eksperiment-ne-proizvodstvennaya-vozmozhnost.md)           | Офлайн-эксперимент не является производственной возможностью                                 | принято                |
| [0022](0022-kandidat-predskazaniya-otdelyon-ot-izmereniya.md)                 | Кандидат предсказания отделён от принятого измерения                                         | принято                |
| [0023](0023-pilotnyj-flag-zakryvaet-vozmozhnost-na-servere.md)                | Пилотный флаг закрывает возможность и в интерфейсе, и на сервере                             | принято                |
| [0024](0024-masshtabirovanie-prosmotrshchika-po-zameru.md)                    | Масштабирование просмотрщика: слои по области, индекс, тайлы — по замеру                     | принято                |
| [0025](0025-rastr-lista-po-vidimoj-chasti-i-sloi-bez-pokadrovoj-otrisovki.md) | Растр листа по видимой части и слои без покадровой перерисовки                               | принято                |
| [0026](0026-validnost-mnogougolnika-i-otverstiya.md)                          | Валидность многоугольника и отверстия: `points` + `holes`, отказ вместо починки              | принято                |
| [0027](0027-mep-gipoteza-p-rd-vor-izolirovannyj-eksperiment.md)               | MEP-гипотеза П → РД → ВОР — изолированный эксперимент                                        | принято, дополнен 0028 |
| [0028](0028-mep-semanticheskoe-raspoznavanie-v-scope.md)                      | MEP: базовое распознавание заморожено, семантическое — в scope                               | принято                |
| [0029](0029-sloi-css-i-granica-sluzhebnyh-klassov.md)                         | Служебные классы в слое components и всегда проигрывают разметке                             | принято                |
| [0030](0030-raschyotnyj-kontur-stadii-p.md)                                   | Расчётный контур стадии П: факты, детерминированный расчёт, сверка с ВОР                     | принято                |
| [0031](0031-lokalnaya-autentifikaciya-s-odobreniem.md)                        | Локальная аутентификация с одобрением администратора                                         | принято                |
| [0032](0032-boevoe-razvyortyvanie-na-selectel.md)                             | Боевое развёртывание на Selectel                                                             | принято                |
| [0033](0033-pozharotushenie-v-raschyotnom-konture.md)                         | Пожаротушение в расчётном контуре стадии П: ВПВ, АУП, сухотрубы, автостоянка                 | принято, уточнён 0034  |
| [0034](0034-avtomaticheskaya-trassirovka-pozharotusheniya.md)                 | Автоматическая трассировка пожаротушения: кандидаты в исполнителе заданий                    | принято                |
| [0035](0035-model-zdaniya-i-versiya-tendera.md)                               | Версия тендера и контур модели здания                                                        | принято                |
| [0041](0041-reestr-stoyakov-iz-ios-v-pilote-cad.md)                           | Реестр стояков из ИОС как вход трасс CAD (cad_mep.v6)                                        | принято                |
| [0042](0042-otdelka-pomeshchenij-v-pilote-cad.md)                             | Отделка помещений по зонам в пилоте CAD                                                      | принято                |
| [0043](0043-soglasovannost-komplekta-i-svyaz-ar-ios.md)                       | Согласованность комплекта: паспорт листа, каркас здания, связь АР ↔ ИОС                      | черновик               |
| [0044](0044-cad-dvizhok-otdelnym-repozitoriem.md)                             | CAD-движок отдельным встраиваемым репозиторием, Quantor берёт его по пину                    | принято                |
| [0045](0045-avtomasshtab-cad-po-razmernym-cepochkam.md)                       | Автомасштаб CAD по размерным цепочкам для листов без калибровки                              | принято                |
| [0046](0046-pereezd-boevogo-stenda-na-suvpn.md)                               | Переезд боевого стенда на сервер suvpn                                                       | принято                |
| [0047](0047-eom-i-ss-etazha-v-pilote-cad.md)                                  | ЭОМ и СС этажа в пилоте CAD: генератор cad_eom по одобренному виду                           | черновик               |
| [0048](0048-fasady-i-okna-v-pilote-cad.md)                                    | Фасады и окна в пилоте CAD: отметки и оси фасада, высоты окон, окна в 3D                     | принято                |
| [0049](0049-profil-oformleniya-proektirovshchika-v-pilote-cad.md)             | Профиль оформления проектировщика в пилоте CAD: образцы на листе вместо подстройки движка    | принято                |
| [0052](0052-ruchnaya-privyazka-korpusa-k-ploshchadke.md)                      | Ручная привязка корпуса к площадке по двум парам точек                                       | принято                |
| [0053](0053-model-zdaniya-iz-ifc-i-podlozhka-chertezha.md)                    | Модель здания из IFC и подложка чертежа на ней: пакет QMP, приём по частям, привязка по осям | черновик               |
| [0054](0054-vhod-ii-chatov-v-mcp-po-oauth.md)                                 | Вход ИИ-чатов (Claude, ChatGPT) в MCP портала по OAuth 2.1                                   | принято                |
| [0055](0055-ii-petlya-obvodki-i-zapolnenie-vor.md)                            | ИИ-петля обводки и автозаполнение ВОР Заказчика в пилоте CAD                                 | черновик               |
| [0056](0056-zamknutaya-sistema-avtouluchsheniya-obvodki.md)                   | Замкнутая система автоулучшения обводки CAD/AI                                               | принято                |
| [0057](0057-avtomaticheskaya-obvodka-bez-ruchnyh-shagov.md)                   | Автоматическая обводка стен без ручных шагов: паспорт, планы, масштаб, протокол по id        | принято                |
| [0058](0058-poetapnaya-baza-i-maskirovanie-monolita.md)                       | Поэтапная координатная база, объектный шаблон и маскирование монолита КР                     | принято                |
| [0061](0061-monolit-po-skhemam-kr-v-konture-cad.md)                           | Монолит по схемам КР в контуре CAD: генератор `cad_monolith`, 3D без генерации IFC           | принято                |
| [0062](0062-obshchaya-baza-dlya-raznyh-nejronok.md)                           | Общая база для разных нейронок: правила, состояние работы, журнал опытов                     | принято                |
| [0063](0063-otbor-listov-v-obyomy-i-perenos-zamechanij.md)                    | Отбор листов в объёмы по разделу, перенос замечаний на новый прогон, право `cad.remark`      | принято                |
| [0064](0064-krovlya-ploshchad-i-sostav.md)                                    | Кровля: участки из движка, решение человека, шаблон состава, строки ВОР                      | принято                |
| [0065](0065-obshchij-plan-i-ego-chasti-v-osyah.md)                            | Общий план этажа и планы его частей «в осях»: участок в объёмах один раз                     | принято                |
| [0066](0066-zamechanie-zhivyot-na-liste.md)                                   | Замечание CAD: исполнитель, переписка и отметка «Исправлено» отдельно от статуса             | принято                |
| [0067](0067-obyomy-na-glavnoj-proekta.md)                                     | Объёмы на главной проекта: итог по кнопке хранится, переход от объёма к листу                | принято                |
| [0068](0068-obyom-monolita-po-maskam-kr.md)                                   | Объём монолита по маскам КР: черновик отдельно от монолита по АР                             | предложено             |
| [0069](0069-rabochaya-oblast-na-telefone.md)                                  | Рабочая область на телефоне и планшете: просмотр и проверка листа ниже 1024 px               | принято                |
| [0070](0070-fragment-lista-na-zamechaniyah.md)                                | Фрагмент листа вокруг места на «Замечаниях»: движок просмотрщика вне рабочей области         | принято                |
| [0071](0071-odna-model-zdaniya-ifc-kak-vygruzka.md)                           | Одна модель здания: модель Quantor, IFC — формат её выгрузки                                 | принято                |
| [0072](0072-gidroizolyaciya-mokryh-pomeshchenij.md)                           | Гидроизоляция мокрых помещений: грани движка, ручной контур в мм кадра                       | принято                |
| [0073](0073-podzemnaya-gidroizolyaciya.md)                                    | Подземная гидроизоляция: обводка и отметки человека, площади сервера                         | принято                |
| [0074](0074-istochnik-monolita-ar-ili-kr.md)                                  | Чей монолит у этажа: сверка АР и КР заданием исполнителя, итоги не меняются                  | предложено             |
| [0075](0075-avtozapusk-raschyota-listov.md)                                   | Расчёт планов АР начинается сам после загрузки: порог, пределы, место в очереди              | предложено             |
| [0077](0077-snimok-modeli-dlya-glavnoj.md)                                    | Главная показывает снимок модели из «Здания»: делает браузер, величин из него нет            | предложено             |
| [0078](0078-oflajn-skilly-i-chernovik-dopushchenij-ifc.md)                    | Офлайн-скиллы и черновик допущений IFC: допущение отдельно от факта, в приёмку не идёт       | предложено             |
| [0079](0079-raschyot-plit-mitc4-i-svetofor-armirovaniya.md)                   | Расчёт плит MITC4 и «светофор армирования»: скрининг и импорт усилий, не расчёт ГИПа         | принято                |
| [0080](0080-kollizii-ar-kr-i-otchyoty-proektirovshchiku.md)                   | Коллизии АР и КР: отказ вместо догадки, решения отдельно от замечаний, отчёты проектировщику | принято                |
| [0081](0081-svyazka-edinoj-modeli-kr-ar-s-vor.md)                             | Единая модель КР и АР в ВОР: монолит один раз, «Разница» только по доказанному               | принято                |
| [0082](0082-avtomaticheskie-fasady-3d-ifc-i-vor.md)                           | Автоматические фасады, 3D, IFC и ВОР                                                         | принято                |
| [0083](0083-model-kr-posle-zagruzki.md)                                       | Модель КР после загрузки и первая проверка здания                                            | предложено             |
| [0084](0084-avtoagenty-i-lokalnye-setki.md)                                   | Проверка новых PDF агентами и отдельные сетки здания                                         | предложено             |
| [0085](0085-spravochnik-norm-eom-i-ss.md)                                     | Справочник норм ЭОМ и СС: карточки правил, реестр документов, тексты норм вне git            | предложено             |
| [0086](0086-listy-istochniki-raschyota.md)                                    | Листы-источники расчёта: что взято с листа тома и в какую строку ушло                        | принято                |
| [0087](0087-izdeliya-kabelnyh-trass-v-raschyote.md)                           | Изделия кабельных трасс в расчёте: справочник, содержимое, крепления, потолок                | принято                |
