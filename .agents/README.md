# Инструменты Codex для AI Trading Lab

В рабочей копии ветки `ai-trading-lab` Codex обнаруживает навыки в `.agents/skills/`. Для проверки открой новую сессию в корне репозитория и выполни `/skills` в Codex CLI. В другом чате без доступа к репозиторию навыки проекта могут быть недоступны.

## Инженерные навыки

Из [Agent Skills 0.6.21](https://github.com/addyosmani/agent-skills/tree/702dac3bb2282d8c88c003acb15070e21331cd08/skills) взяты шесть каталогов вместе со справочниками. [Лицензия MIT](skills/LICENSE-agent-skills).

| Навык | Когда пригодится |
|---|---|
| `code-review-and-quality` | Проверка изменений перед слиянием |
| `debugging-and-error-recovery` | Воспроизведение ошибки и проверка исправления |
| `test-driven-development` | Изменение поведения под контролем тестов |
| `security-and-hardening` | Проверка входных данных, зависимостей и границ доступа |
| `context-engineering` | Подготовка контекста и передача задачи между сессиями |
| `incremental-implementation` | Разделение большой правки на проверяемые этапы |

В корневом `AGENTS.md` кратко изложен подход [Ponytail](https://github.com/DietrichGebert/ponytail/tree/c01848810e995f356b91dfcf5d1d24fa8c5dda67). Автоматические обработчики и глобальный плагин не устанавливаются.

## Graphify

Для [Graphify CLI 0.9.134](https://github.com/Graphify-Labs/graphify/tree/64c17f0f08cccbb0ac08a538d5879ddf136c4352) используется собственная инструкция `graphify`. Версии пакетов зафиксированы в [constraints.txt](skills/graphify/constraints.txt). Утилита запускается через uvx отдельно от зависимостей лаборатории. В новой среде при первом вызове нужен доступ к индексу Python-пакетов или заполненный кеш uv. В среде с готовым кешем для работы без сети задай `UV_OFFLINE=1`.

```sh
sh .agents/skills/graphify/scripts/lab.sh version
sh .agents/skills/graphify/scripts/lab.sh build
sh .agents/skills/graphify/scripts/lab.sh def ballot_digest
sh .agents/skills/graphify/scripts/lab.sh query pilot_slots
```

Проверка должна найти определение в `council/validate.py` и таблицу в `results/research/013-cloudflare-pilot/schema.sql`. Первый запуск строит локальный индекс, последующие обновляют его. Файлы данных и отчёты исключены через [правила отбора](../trading_lab/.graphifyignore). Включение SQL нужно для разбора схемы без подключения к базе данных.
