# Воспроизведение исследования новостей

[Протокол](PROTOCOL.md) · [Отчёт и артефакты](../results/news)

В корне репозитория подготовить Python 3.12 с `numpy==2.2.6`, `pandas==2.3.3`, `scipy==1.15.3`, `scikit-learn==1.7.2`. Для сверки опубликованных результатов сеть не нужна.

```sh
python -m unittest trading_lab.news.test_news trading_lab.selloff.test_selloff -v
python -m trading_lab.news.verify trading_lab/results/news
```

Полный повтор использует закреплённые манифесты новостей из `trading_lab/results/news/archive` и официальные USD-M архивы BTC и ETH до декабря 2026 года. Чтение публикаций завершено на этапе архива, запрашивать текущие версии статей для сравнения не нужно.

```sh
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 python -m trading_lab.news.compare --out trading_lab/runs/news-reproduction
```

Сборщик отдельных частей `python -m trading_lab.news.archive SHARD DIR` использовался до расчёта. Номера частей от 0 до 11. Контрольные суммы исходных пакетов и часов публикации сохранены в Git. Различия при новой загрузке возможны, если источник заменил архивный пакет. В опубликованном наборе есть только разрешённые для исходного анализа годы. `verify` проверяет хеши манифеста, привязку к 1 784 исходным эпизодам, отсечение будущих публикаций, единый состав прогнозов, вероятности, Brier, интервалы и денежную сверку всех шести портфелей.

## Аудит от 12 декабря 2026 года

[Правила](EXTENSION.md) · [Результаты сверки и ограничения дополнительных источников](../results/news/audit/README.md)

Для сверки первичного сравнения, классов, цен открытия, архивных признаков и денежных потоков не требуется сеть. Тесты сверяют также опубликованные таблицы дополнительных источников. Выполнять из корня проекта без оптимизации Python.

```sh
python -m unittest trading_lab.news.test_news trading_lab.selloff.test_selloff trading_lab.news.test_audit -v
python -m trading_lab.news.audit --out trading_lab/runs/news-audit-check
(cd trading_lab/results/news/audit && sha256sum -c SHA256SUMS)
```

Полная сборка дополнительной хронологии использует бесплатные публичные репозитории и чтение API GitHub. Требуются Git, Python 3.12 и дополнительно `pyarrow==19.0.1`. Кэш содержит данные сторонних архивов. Не добавлять его в Git. Сценарий читает файлы через Git без запуска стороннего кода. Указанные в модуле версии должны быть достижимы в локальных клонах. Сборку сохранять отдельно от опубликованного результата.

```sh
cache=trading_lab/runs/news-audit-inputs
out=trading_lab/runs/news-audit-rebuilt
mkdir -p "$cache" "$out"
git clone --bare --single-branch --no-tags https://github.com/stiles/trump-truth-social-archive.git "$cache/social.git"
git clone --bare --single-branch --no-tags https://github.com/binance/binance-spot-api-docs.git "$cache/exchange.git"
python -m trading_lab.news.supplement "$cache" feeds --out "$out"
python -m trading_lab.news.supplement "$cache" exchange --out "$out"
python -m trading_lab.news.supplement "$cache" social --out "$out"
python -m trading_lab.news.audit --cache "$cache" --out "$out"
```

Страницы API со списками закрытых запросов на слияние могут измениться. Сопоставлять по SHA коммита, номеру и серверному времени слияния в `exchange.csv`. Хеши полученных страниц приведены в `exchange.json`. Для RSS проверяются хеши всех используемых файлов Parquet. Снимки соцсети перечислены по коммитам. `timeline.csv` связывается с `episodes.csv` по `decision_utc`. Календарные контроли вне распродаж остаются в [publication_controls.csv](../results/news/publication_controls.csv).
