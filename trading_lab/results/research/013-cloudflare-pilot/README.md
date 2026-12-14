# №013 — подготовка квалификации Cloudflare
14.12.2026 UTC. Base 15a4bcb6ec978aa7a7409176d27ad1968419c419. По скриншотам собственника: Workers Free $0, D1 quota 10 databases/5M reads/100k writes per day/5GB; D1 создана, SELECT 1 AS pilot_ok вернул 1 (response 359ms/query 0.13ms). Worker trading-lab-pilot создан стандартным Hello World, production/preview URL выключены по скриншоту, D1 binding DB в Production присутствует. Полный ID привязанной базы не виден; не публикуем ID, URL аккаунта или секреты. Расписание и тестовый код еще не установлены. Независимый биллинг и фактические настройки не проверялись через API. 
Offline: Node v22.16.0, node:sqlite DatabaseSync(':memory:'), имитация D1 API над реальным SQLite, искусственные часы и события. Запуск node test.mjs завершился exit 0. Вывод:
```
PASS 8 blocked inputs: no SQL
PASS HTTP handler no SQL
PASS duplicate does not finalize
PASS interruption stays RESERVED, no retry
PASS deadline and 30-slot bound, 28 DONE / 2 RESERVED
SQL calls in simulated scenario: 61
```
SHA256 локальных проверенных файлов:
1b038dccdf8bff29918ae769a1ef5c964d0e4d7bebd312e4b9b8025c66cbedcb schema.sql
0c5b52e2bcc994020b16242e54bfc885d52b0427e573d15a5a15d39e0335226e worker.mjs
902fb45fdbbd48f8ad384ae01421734a853c4df276816ec47920ec3197313969 test.mjs
Git blob IDs локально и в GitHub f97d742: 3/3 совпали. Документация: https://developers.cloudflare.com/d1/worker-api/return-object/ ; https://developers.cloudflare.com/workers/runtime-apis/handlers/scheduled/ ; https://developers.cloudflare.com/d1/worker-api/prepared-statements/ . 
Порядок: создать только таблицу schema.sql в ранее созданной отдельной пустой тестовой базе. Затем установить worker.mjs, перепроверить binding и отключенные URL, проверить отсутствие активных триггеров. До отдельного согласования окна запуска не задавать PILOT_ENABLED=yes и PILOT_START_UTC, не включать Cron. Старт — будущая целая минута UTC, неизменяемая на время опыта, 30 уникальных минутных слотов, один запуск опыта. Отсутствие флага/даты — отказ без SQL. Нет исходящих fetch, секретов, внешних данных, торговых операций. HTTP handler 404 без записи. RESERVED не повторяется, DONE только после успешной финализации. Состояние после сбоя/пропущенный слот не выдается за успех; после дедлайна новые SQL не начинаются при проверках кода, но уже отправленная операция может завершиться позже. Дубликаты могут расходовать запросы, 30 — предел уникальных слотов, а не физическое число вызовов. Не восстанавливать/откатывать БД и не менять окно для повторного запуска. Cron после опыта требуется удалить вручную; код не удаляет расписание. Данные исключительно искусственные, Time Travel 7 суток допустим для этого теста, не гарантирует необратимое удаление. 
Cloudflare runtime, фактическое время Cron, квота CPU, фактические D1 операции, конкурентные вызовы, биллинг и перезапуски пока NOT RUN; проверка локальной логики не является облачной приемкой. Не проводить намеренные отказы в облаке без отдельного допуска. Не менять регламент, не запускать сбор реальных источников или торговлю. Дополнительные платежи при подготовке не инициировались; расход подписки неизвестен. NO-GO сохраняется.
