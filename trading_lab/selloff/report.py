"""Reconcile the ledgers and render the complete Russian research report."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from .episodes import CLASSES, GROUPS, classify
from .statistics import forecasts


def check(rows, stat, book):
    assert len(rows) == stat["n"] == sum(v["n"] for v in stat["base"].values())
    stamps = [pd.Timestamp(r["utc"]).timestamp() for r in rows]
    assert all(b - a >= 6 * 3600 for a, b in zip(stamps, stamps[1:]))
    for r in rows:
        np.testing.assert_allclose(r["basket_bp"], (r["btc_bp"] + r["eth_bp"]) / 2)
        assert r["label"] == classify(r["basket_bp"])
    for f, groups in GROUPS.items():
        for g in groups:
            sub = [r for r in rows if r[f] == g]
            obs = stat["levels"][f][g]
            assert len(sub) == obs["n"]
            for k in CLASSES:
                assert obs["classes"][k]["n"] == sum(r["label"] == k for r in sub)
    for mode in ("base", "stress"):
        p = book[mode]
        assert p["legs"] == 2 * p["baskets"] == 2 * len(p["ledger"])
        np.testing.assert_allclose(
            p["final"], 10000 + sum(r["pnl"] for r in p["ledger"])
        )
        np.testing.assert_allclose(
            p["net_usdt"], p["gross_usdt"] - sum(p["costs_usdt"].values())
        )
        assert len({r["utc"] for r in p["ledger"]}) == p["baskets"]


def render(folder):
    historical = json.loads((folder / "history.json").read_text())
    recent = json.loads((folder / "control.json").read_text())
    rows = [
        json.loads(line)
        for line in (folder / "historical-episodes.jsonl").read_text().splitlines()
    ]
    stat = historical["periods"]["all"]
    check(rows, stat, historical)

    def fmt(x, d=1):
        return "—" if x is None else f"{x:,.{d}f}".replace(",", " ").replace(".", ",")

    def pp(x):
        return fmt(x * 100) if x is not None else "—"

    groups = {
        "under2": "Объём <2×",
        "2_to_4": "Объём 2–<4×",
        "at_least4": "Объём ≥4×",
        "sellers": "Преобладают продажи",
        "mixed": "Смешанный поток",
        "buyers": "Преобладают покупки",
        "BTC_first": "Первым BTC",
        "ETH_first": "Первым ETH",
        "same_minute": "В одну минуту",
        "only_BTC": "Порог прошёл только BTC",
        "only_ETH": "Порог прошёл только ETH",
        "neither": "Порог не прошёл ни один",
    }
    out = [
        "# Можно ли распознать исход совместной распродажи BTC и ETH?",
        "",
        "**Торговый допуск отсутствует.** На исторических эпизодах объём, перевес агрессивных покупок или продаж и порядок начала снижения не дали воспроизводимого чистого преимущества. Ниже зафиксированы все исходы и отдельное применение единственного правила на новом окне.",
        "",
        "## Наблюдения",
        "",
        f"Из {historical['funnel']['original_state0_rows']} исходных отметок ранее обнаруженного состояния 0 получено {historical['funnel']['joint_half_hours']} получасовых отметок, где оба актива уже снижались. После объединения одновременных наблюдений и отбора первых отметок после шестичасовой паузы осталось {len(rows)} эпизода в {stat['occupied_weeks']} календарных неделях (январь 2023 — ноябрь 2026). Разные эпизоды могут зависеть от общих рыночных шоков.",
        "",
        "Границы трёх **конечных** исходов за 30 минут — ±16 б.п. для корзины из равных номиналов BTC и ETH. Между границами исход назван затишьем. В этом классе возможен внутрипериодный скачок с возвратом. Первая цена — открытие через минуту после решения. Один актив в корзине может двигаться против другого.",
        "",
        "| До решения | Эпизоды | Отскок, % | Падение, % | Затишье, % | Δ к базе, п.п. (отскок / падение / затишье) |",
        "|---|---:|---:|---:|---:|---|",
        "| Все эпизоды | "
        + str(len(rows))
        + " | "
        + " | ".join(pp(stat["base"][k]["probability"]) for k in CLASSES)
        + " | 0 / 0 / 0 |",
    ]
    for f, vs in GROUPS.items():
        for g in vs:
            v = stat["levels"][f][g]
            out.append(
                "| "
                + " | ".join(
                    [groups[g], str(v["n"])]
                    + [pp(v["classes"][k]["probability"]) for k in CLASSES]
                    + [" / ".join(pp(v["classes"][k]["delta"]) for k in CLASSES)]
                )
                + " |"
            )
    b = historical["brier_2025_to_2026_11"]
    best = min(
        v["by_q"]
        for g in stat["levels"].values()
        for level in g.values()
        for v in level["classes"].values()
    )
    out += [
        "",
        "Объём сравнивается с предыдущими сутками, дисбаланс — среднее двух значений `2 × доля покупок taker − 1` за последнюю закрытую пятиминутку. Перевес требует модуля ≥0,20. Лидер определяется по первому минутному закрытию на один заранее известный ATR ниже начала получаса. Внутри одной минуты порядок неизвестен.",
        "",
        f"Минимальное q после BY по 36 контрастам равно {fmt(best, 3)}. Недельные интервалы, обе ноги по отдельности и разбивка по годам доступны в [численном отчёте](history.json). При обучении вероятностей на 2023–24 и оценке на 2025–ноябре 2026 ошибка Brier составила {fmt(b['base'], 4)} для постоянного прогноза, {fmt(b['volume'], 4)} для объёма, {fmt(b['flow'], 4)} для потока и {fmt(b['leader'], 4)} для лидера. Меньшее значение лучше. Окно для этой оценки ранее использовалось проектом.",
        "",
        "## Проверка правила и учёт расходов",
        "",
        "Покупка обеих ног при дисбалансе ≥+0,20, продажа при ≤−0,20, иначе HOLD. На каждую ногу выделяется 15% NAV. Выход через 30 минут либо по стопу 1%, предусмотрены ограничения потерь. Учтены 5 б.п. комиссии на сторону, сценарные полуспред 1 б.п. и проскальзывание 2 б.п., точные времена и ставки funding с минутным открытием как приближением номинала. Стресс удваивает расходы и добавляет минуту задержки. Максимальная просадка измеряется по минутным ликвидационным оценкам. [Правило в Git до открытия контроля](https://github.com/cadet2533-del/TradingAgents/blob/47c3cac/trading_lab/selloff/FROZEN_RULE.md).",
        "",
    ]
    measured = recent["status"] == "MEASURED"
    windows = [("Исследовательская история", historical)]
    if measured:
        rs = recent["summary"]
        check(recent["episodes"], rs, recent)
        cf = forecasts([r for r in rows if r["utc"] < "2025"], recent["episodes"])
        assert cf == recent["brier"]
        windows.append(("Новый декабрьский отрезок", recent))
        out += [
            f"**Новый контроль.** С {recent['start']} до {recent['sources']['end_exclusive']} UTC (конец исключён), {rs['n']} разнесённых эпизодов в {rs['occupied_weeks']} календарных неделях. Отскок / падение / затишье: "
            + " / ".join(str(rs["base"][k]["n"]) for k in CLASSES)
            + ". Это отдельное применение с исходными 10 000 USDT. Исторический портфель остался остановленным.",
            "",
        ]
    elif recent["status"] == "PARTIAL":
        import hashlib

        partial = recent["partial"]
        cert = partial["episodes"]
        rs = partial["summary"]
        src = recent["sources"]
        iso = json.loads((folder / "isolated.json").read_text())
        assert (
            iso["source_sha256"]
            == hashlib.sha256((folder / "control.json").read_bytes()).hexdigest()
        )
        assert len(cert) == rs["n"] == len(iso["events"])
        assert set(r["utc"] for r in cert) == set(r["utc"] for r in iso["events"])
        assert all(
            classify((r["btc_bp"] + r["eth_bp"]) / 2) == r["label"] for r in cert
        )
        out += [
            f"**Новый независимый контроль — частичный.** С {recent['start']} до {src['end_exclusive']} UTC (конец исключён) доступны {sum(len(day) for day in src['days'])} официальных суточных архивов. Архивы обоих контрактов за {src.get('first_unavailable_day', '—')} получить целиком не удалось. Число эпизодов, начало которых доказуемо при любом значении недостающего funding, — {len(cert)}. Число дополнительных отметок с неопределённым статусом — {partial['possible_extra_timestamps']}. Эти отметки могут относиться к одной и той же распродаже.",
            "",
            "Для такой проверки сравнивались расстояния до замороженных центров по всему допустимому диапазону входного признака funding от −5 до +5 стандартных отклонений. Начало эпизода засчитывалось, только когда распродажа обязательна и ни в одном варианте за предыдущие шесть часов не могло быть более ранней отметки. Внешний источник Coin Metrics вернул 403, официальный запрос ставок — 451, архивы funding на момент проверки — 404. Рыночные исходы посчитаны по проверенным SHA-256 минутным свечам. Сертифицированное подмножество смещено в сторону наиболее отчётливых сигналов.",
            "",
        ]
        for r, v in zip(cert, iso["events"], strict=True):
            assert r["utc"] == v["utc"]
            b = v["base"]
            assert b["funding"] is None
            np.testing.assert_allclose(
                b["pnl_before_funding"],
                b["price_pnl"] - b["fees"] - b["spread"] - b["slippage"],
            )
            np.testing.assert_allclose(
                10000 + b["pnl_before_funding"], b["balance_before_funding"]
            )
            out += [
                f"{r['utc']} — BTC {fmt(r['btc_bp'] / 100, 2)}%, ETH {fmt(r['eth_bp'] / 100, 2)}%, корзина {fmt(r['basket_bp'] / 100, 2)}%. Порядок пересечения порога — {groups[r['leader']].lower()}. Дисбаланс {fmt(r['imbalance'], 3)}. В отдельной симуляции с 10 000 USDT после комиссии, спреда и проскальзывания баланс до сверки funding составил {fmt(b['balance_before_funding'], 2)} USDT, P&L {fmt(b['pnl_before_funding'], 2)} USDT, максимальная просадка до funding {fmt(b['drawdown_before_funding_pct'], 3)}%.",
                "",
            ]
        out += [
            "Полный независимый портфель с фактическим funding и его максимальная просадка не установлены. Изолированная сделка не восстанавливает недостающие сигналы. [Отдельная сверка затрат](isolated.json).",
            "",
        ]
    else:
        out += [
            "**Новый контроль — BLOCKED.** "
            + recent["reason"]
            + ". Число полностью оценённых независимых эпизодов — 0. Чистый результат и просадка на таком контроле не измерены.",
            "",
        ]
    out += [
        "| Период и сценарий | Корзины | До расходов, USDT | Комиссии | Спред | Проскальзывание | Funding (расход) | Чистый P&L, USDT | Баланс, USDT | Макс. просадка |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, rep in windows:
        for mode, scenario in [("base", "база"), ("stress", "стресс")]:
            p = rep[mode]
            cost = p["costs_usdt"]
            out.append(
                "| "
                + " | ".join(
                    [label + ", " + scenario, str(p["baskets"])]
                    + [
                        fmt(v, 2)
                        for v in [
                            p["gross_usdt"],
                            cost["fees"],
                            cost["spread"],
                            cost["slippage"],
                            cost["funding"],
                            p["net_usdt"],
                            p["final"],
                        ]
                    ]
                    + [fmt(p["max_drawdown_pct"], 3) + "%"]
                )
                + " |"
            )
    out += [
        "",
        "Без сделок осталось бы 10 000 USDT при нулевой просадке. Историческое правило достигло порога остановки. Новый декабрьский отрезок короче требований G1 и G3 даже при полном покрытии. Положительный результат на нескольких эпизодах также не даёт основания для виртуальной эксплуатации. Окна 2027–2028 закрыты. Бюджет 0 ₽.",
        "",
        "[Исходные исторические эпизоды](historical-episodes.jsonl) · [Независимый контроль, контрольные суммы и журнал сделок](control.json) · [Протокол и границы](../../selloff/PROTOCOL.md) · [CI истории](https://github.com/cadet2533-del/TradingAgents/actions/runs/"
        + str(historical["ci"])
        + ") · [CI контроля](https://github.com/cadet2533-del/TradingAgents/actions/runs/"
        + str(recent["ci"])
        + ")",
        "",
    ]
    (folder / "README.md").write_text("\n".join(out))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    render(p.parse_args().folder)
