const byId = (id) => document.getElementById(id);
const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const dates = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const times = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "UTC",
});
const amount = (value) => numbers.format(value);
const money = (value) => `${amount(value)} USDT`;
const percent = (value) => `${amount(value * 100)}%`;
const signed = (value) => `${value > 0 ? "+" : ""}${amount(value)}`;
const reasons = {
  stop: "Стоп",
  gap_stop: "Стоп с гэпом",
  model_exit: "Сигнал модели",
  daily_limit: "Дневной лимит",
  max_drawdown: "Лимит просадки",
  end_of_range: "Конец периода",
};

const state = { report: null, days: 0, pointer: null };
const chart = byId("chart");

function element(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function definitions(rows) {
  const list = element("dl", "");
  list.append(
    ...rows.map(([key, value]) => {
      const row = element("div", "");
      row.append(element("dt", key), element("dd", value));
      return row;
    }),
  );
  return list;
}

function renderTrades() {
  const pair = byId("pair").value;
  const trades = state.report.portfolio.trades.filter((trade) => !pair || trade.pair === pair);
  byId("trade-count").textContent = `${trades.length} сделок · последние 25`;
  const rows = trades
    .slice(-25)
    .reverse()
    .map((trade) => {
      const row = element("tr", "");
      row.append(
        element("td", trade.pair),
        element("td", times.format(new Date(trade.closed))),
        element("td", amount(trade.planned_loss)),
        element("td", signed(trade.pnl), trade.pnl < 0 ? "negative" : "positive"),
        element("td", reasons[trade.reason]),
      );
      return row;
    });
  const empty = element("tr", "");
  const cell = element("td", "В выбранной выборке нет сделок.");
  cell.colSpan = 5;
  empty.append(cell);
  byId("trades").replaceChildren(...(rows.length ? rows : [empty]));
}

function draw() {
  if (!state.report) return;
  const curve = state.report.portfolio.equity_curve;
  const points = state.days ? curve.slice(-state.days * 24) : curve;
  const start = points[0];
  const end = points.at(-1);
  const { width, height } = chart.getBoundingClientRect();
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  chart.width = width * scale;
  chart.height = height * scale;
  const ctx = chart.getContext("2d");
  ctx.scale(scale, scale);
  const left = 64;
  const right = width - 12;
  const top = 14;
  const bottom = height - 31;
  const values = points.map((point) => point.equity);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const padding = Math.max((max - min) * 0.1, 5);
  const x = (i) => left + ((right - left) * i) / Math.max(points.length - 1, 1);
  const y = (equity) => bottom - ((equity - min + padding) / (max - min + 2 * padding)) * (bottom - top);

  ctx.font = "11px system-ui, sans-serif";
  ctx.fillStyle = "#a4b1bf";
  ctx.strokeStyle = "#283340";
  ctx.textAlign = "right";
  for (let i = 0; i <= 4; i++) {
    const rate = i / 4;
    const mark = top + rate * (bottom - top);
    ctx.fillText(amount(Math.round(max + padding - rate * (max - min + 2 * padding))), left - 8, mark + 4);
    ctx.beginPath();
    ctx.moveTo(left, mark);
    ctx.lineTo(right, mark);
    ctx.stroke();
  }
  ctx.textAlign = "left";
  ctx.fillText(dates.format(new Date(start.time)), left, height - 6);
  ctx.textAlign = "right";
  ctx.fillText(dates.format(new Date(end.time)), right, height - 6);

  ctx.beginPath();
  points.forEach((point, index) => {
    if (index === 0) ctx.moveTo(x(index), y(point.equity));
    else ctx.lineTo(x(index), y(point.equity));
  });
  ctx.strokeStyle = "#73e5b4";
  ctx.lineWidth = 1.6;
  ctx.stroke();

  const index =
    state.pointer === null
      ? points.length - 1
      : Math.round(Math.max(0, Math.min(1, (state.pointer - left) / (right - left))) * (points.length - 1));
  const point = points[index];
  ctx.fillStyle = "#73e5b4";
  ctx.beginPath();
  ctx.arc(x(index), y(point.equity), 3.5, 0, 2 * Math.PI);
  ctx.fill();
  byId("chart-state").textContent =
    `${dates.format(new Date(point.time))} · ${times.format(new Date(point.time)).split(", ").at(-1)} UTC · ${money(point.equity)} · позиций ${point.open_positions}`;
}

function render(report) {
  const { portfolio, limits, freqtrade } = report;
  byId("period").textContent =
    `${report.start} — ${report.end_exclusive} (конец исключён, UTC) · ${report.pairs.join(" · ")}`;
  const pnl = portfolio.final_equity - limits.initial_equity;
  byId("metrics").replaceChildren(
    ...[
      ["Итоговый капитал", money(portfolio.final_equity), ""],
      ["Результат", `${signed(pnl)} USDT`, pnl < 0 ? "negative" : "positive"],
      ["Макс. просадка", percent(portfolio.max_drawdown), ""],
      ["Закрытые сделки", amount(portfolio.trades.length), ""],
    ].map(([label, value, color]) => {
      const metric = element("div", "", "metric");
      metric.append(element("span", label), element("strong", value, color));
      return metric;
    }),
  );
  byId("limits").replaceChildren(
    definitions([
      ["Риск на сделку", percent(limits.risk_per_trade)],
      ["Дневной лимит", percent(limits.daily_loss)],
      ["Лимит просадки", percent(limits.max_drawdown)],
      ["Худший день", percent(portfolio.worst_day)],
      ["Режим", "Спот · без плеча"],
    ]),
  );
  const last = portfolio.equity_curve.at(-1);
  byId("risk-state").textContent = last.drawdown_lock
    ? "Симуляция остановлена по просадке"
    : last.daily_lock
      ? "Дневная блокировка"
      : "На конец прогона блокировок нет";
  byId("events").replaceChildren(
    ...portfolio.risk_events
      .slice(-5)
      .reverse()
      .map((event) =>
        element(
          "p",
          `${times.format(new Date(event.time))} UTC · ${reasons[event.reason]} · ${money(event.equity)}`,
          "event",
        ),
      ),
  );
  const baseline = byId("baseline");
  baseline.replaceChildren(
    ...definitions([
      ["Сделки", amount(freqtrade.total_trades)],
      ["Итоговый капитал", money(freqtrade.final_balance)],
      ["P&L", `${signed(freqtrade.profit_total_abs)} USDT`],
      ["Просадка Freqtrade", percent(freqtrade.max_drawdown_account)],
    ]).children,
  );
  const select = byId("pair");
  const selection = select.value;
  select.replaceChildren(new Option("Все пары", ""), ...report.pairs.map((pair) => new Option(pair, pair)));
  if (report.pairs.includes(selection)) select.value = selection;
  byId("source").textContent =
    `${report.source.name} · ${report.timeframe} · ревизия ${report.source.revision.slice(0, 12)} · локальная тестовая модель`;
  byId("report").hidden = false;
  renderTrades();
  draw();
}

async function refresh() {
  const error = byId("error");
  try {
    const response = await fetch("/api/report", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    state.report = data;
    render(data);
    error.hidden = true;
  } catch (failure) {
    error.textContent = failure.message || "Отчёт недоступен.";
    error.hidden = false;
    if (!state.report) byId("period").textContent = "Отчёт недоступен";
  }
}

byId("pair").addEventListener("change", renderTrades);
byId("refresh").addEventListener("click", refresh);
document.querySelectorAll("[data-days]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-days]").forEach((other) => {
      other.setAttribute("aria-pressed", String(other === button));
    });
    state.days = Number(button.dataset.days);
    draw();
  });
});
chart.addEventListener("pointermove", (event) => {
  state.pointer = event.offsetX;
  draw();
});
chart.addEventListener("pointerleave", () => {
  state.pointer = null;
  draw();
});
new ResizeObserver(draw).observe(chart.parentElement);
refresh();
setInterval(refresh, 60_000);
