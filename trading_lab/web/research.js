const byId = (id) => document.getElementById(id);
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const rate = (value) => `${number.format(value * 100)}%`;
const reason = {
  broad_trend: "широкий тренд",
  mixed_trend: "смешанный тренд",
  weak_trend: "слабый тренд",
  high_risk: "высокий риск",
  acceptable_risk: "допустимый риск",
  uncertain: "неопределённость",
};
const voteLabel = (vote) => (vote === "ALLOW" ? "Допуск" : "Блокировка");
const vote = (agent) =>
  agent.vote
    ? `${voteLabel(agent.vote.decision)} · ${reason[agent.vote.reason]}`
    : `Ошибка · ${agent.status}`;

function row(values) {
  const item = document.createElement("tr");
  for (const value of values) {
    const cell = document.createElement("td");
    cell.textContent = value;
    item.append(cell);
  }
  return item;
}

function render(result, journal) {
  const ai = result.strategies.find((item) => item.id === "ai");
  const comparator = result.strategies.find((item) => item.id === "ema_fixed");
  const date = result.control_boundaries;
  byId("period").textContent = `${date[0]} — ${date.at(-1)} (конец исключён, UTC)`;
  byId("metrics").replaceChildren(
    ...[
      ["TradingAgents", rate(ai.control_return)],
      ["Фиксированный EMA", rate(comparator.control_return)],
      ["Сделки ИИ", number.format(ai.control_trades)],
      ["Допущенные месяцы", `${result.agent_model.allows} / ${result.agent_model.checkpoints}`],
    ].map(([label, value]) => {
      const card = document.createElement("div");
      card.className = "metric";
      const caption = document.createElement("span");
      caption.textContent = label;
      const metric = document.createElement("strong");
      metric.textContent = value;
      card.append(caption, metric);
      return card;
    }),
  );
  byId("rankings").replaceChildren(
    ...result.strategies.map((item) =>
      row([
        item.rank ?? "—",
        item.name,
        rate(item.train_return_2025),
        rate(item.control_return),
        rate(item.stress_return),
        rate(item.final_control_return),
        rate(item.control_max_drawdown),
        item.control_trades,
        item.disabled_folds,
      ]),
    ),
  );
  const disabled = result.strategies
    .flatMap((strategy) =>
      strategy.folds
        .filter((fold) => fold.control.disabled)
        .map(({ control: { disabled } }) => ({ strategy: strategy.name, ...disabled })),
    )
    .sort((a, b) => a.time.localeCompare(b.time));
  byId("disabled").replaceChildren(
    ...disabled.map((event) =>
      row([
        event.time.replace("T", " ").slice(0, 16),
        event.strategy,
        event.closed_trades,
        number.format(event.net_pnl_last_12),
      ]),
    ),
  );
  byId("model").textContent =
    `${result.agent_model.name} · ${journal.length} месячных снимков · локальный CPU`;
  byId("decisions").replaceChildren(
    ...journal.map((record) =>
      row([record.as_of.slice(0, 10), ...record.agents.map(vote), voteLabel(record.decision)]),
    ),
  );
  byId("research").hidden = false;
}

async function load() {
  const status = byId("status");
  status.textContent = "Загрузка результатов…";
  try {
    const signal = AbortSignal.timeout(8_000);
    const [report, journal] = await Promise.all([
      fetch("./api/research", { signal }),
      fetch("./api/agent-decisions", { signal }),
    ]);
    if (!report.ok || !journal.ok) throw new Error("Сервер не нашёл результаты исследования.");
    const decisions = (await journal.text())
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line));
    render(await report.json(), decisions);
    status.hidden = true;
  } catch (failure) {
    status.textContent = `${failure.message} Обновите страницу для повторной загрузки.`;
  }
}
load();
