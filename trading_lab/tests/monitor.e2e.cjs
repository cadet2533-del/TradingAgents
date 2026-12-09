const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { copyFile, mkdtemp, readFile, rm, writeFile } = require("node:fs/promises");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const { chromium } = require("playwright");

const reportPath = process.argv[2] ?? "trading_lab/runs/report.json";
const python = process.env.TRADING_LAB_PYTHON ?? ".venv-trading-lab/bin/python";
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const money = (value) => `${number.format(value)} USDT`;
const signed = (value) => `${value > 0 ? "+" : ""}${number.format(value)}`;
const apiRoute = "**/api/report";

async function startMonitor(report) {
  const child = spawn(python, ["-m", "trading_lab", "serve", "--port", "0", "--report", report], {
    stdio: ["ignore", "pipe", "inherit"],
  });
  const lines = readline.createInterface({ input: child.stdout });
  const port = await Promise.race([
    once(lines, "line").then(([line]) => Number(line.match(/:(\d+)$/)?.[1])),
    once(child, "exit").then(([code]) => {
      throw new Error(`Monitor exited during startup (${code})`);
    }),
  ]);
  assert.ok(port);
  return { child, url: `http://127.0.0.1:${port}` };
}

async function startPrefixProxy(upstream) {
  const proxy = http.createServer((request, response) => {
    if (!request.url.startsWith("/lab/")) {
      response.writeHead(404).end();
      return;
    }
    const outgoing = http.get(upstream + request.url.slice(4), (reply) => {
      response.writeHead(reply.statusCode, reply.headers);
      reply.pipe(response);
    });
    outgoing.on("error", () => response.writeHead(502).end());
    response.on("close", () => outgoing.destroy());
  });
  proxy.listen(0, "127.0.0.1");
  await once(proxy, "listening");
  return proxy;
}

async function verifyResults(page, report) {
  const { portfolio, limits } = report;
  await page.locator("#report").waitFor({ state: "visible" });
  const metrics = await page.locator("#metrics .metric strong").allTextContents();
  const pnl = portfolio.final_equity - limits.initial_equity;
  assert.deepEqual(metrics, [
    money(portfolio.final_equity),
    money(portfolio.equity_curve.at(-1).cash),
    `${signed((pnl / limits.initial_equity) * 100)}%`,
    `${signed(pnl)} USDT`,
    money(portfolio.total_fees),
    `${number.format(portfolio.max_drawdown * 100)}%`,
    number.format(portfolio.trades.length),
  ]);
  await page.getByRole("button", { name: "30 дней" }).click();
  assert.equal(await page.getByRole("button", { name: "30 дней" }).getAttribute("aria-pressed"), "true");
  assert.ok((await page.locator("#chart-state").textContent()).includes(money(portfolio.final_equity)));
  assert.ok(
    await page.locator("#chart").evaluate((canvas) => {
      const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
      return pixels.some((channel, index) => index % 4 === 1 && channel === 229 && pixels[index - 1] === 115);
    }),
  );
  const pair = portfolio.trades.at(-1).pair;
  await page.locator("#pair").selectOption(pair);
  const trades = portfolio.trades
    .filter((trade) => trade.pair === pair)
    .slice(-25)
    .reverse();
  assert.deepEqual(
    await page.locator("#trades td:nth-child(4)").allTextContents(),
    trades.map((trade) => number.format(trade.fees)),
  );
  assert.deepEqual(
    await page.locator("#trades td:nth-child(5)").allTextContents(),
    trades.map((trade) => signed(trade.pnl)),
  );
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
}

async function verifyErrors(page, url, target, report) {
  await page.goto(url);
  await page.locator("#error").waitFor({ state: "visible" });
  assert.match(await page.locator("#error").textContent(), /Отчёт ещё не создан/);
  assert.equal(await page.locator("#load-status").isVisible(), false);
  assert.equal(await page.locator("#report").isVisible(), false);

  await copyFile(reportPath, target);
  await page.getByRole("button", { name: "Обновить отчёт" }).click();
  await verifyResults(page, report);
  const metrics = await page.locator("#metrics").textContent();
  const cases = [
    [(route) => route.abort("connectionreset"), /Сетевой запрос не выполнен/],
    [
      (route) => route.fulfill({ status: 502, contentType: "text/html", body: "<h1>Proxy error</h1>" }),
      /502 без JSON/,
    ],
    [
      (route) => route.fulfill({ status: 200, contentType: "application/json", body: "{" }),
      /повреждённый JSON/,
    ],
    [(route) => route.fulfill({ status: 200, json: { mode: "historical_replay" } }), /неверный формат/],
  ];
  for (const [fail, expected] of cases) {
    await page.route(apiRoute, fail, { times: 1 });
    await page.getByRole("button", { name: "Обновить отчёт" }).click();
    await page.locator("#error").waitFor({ state: "visible" });
    assert.match(await page.locator("#error").textContent(), expected);
    assert.match(await page.locator("#error").textContent(), /последний загруженный отчёт/);
    assert.equal(await page.locator("#metrics").textContent(), metrics);
  }

  await page.clock.install();
  await page.route(apiRoute, () => {}, { times: 1 });
  await Promise.all([
    page.waitForRequest(apiRoute),
    page.getByRole("button", { name: "Обновить отчёт" }).click(),
  ]);
  await page.clock.fastForward(8_100);
  await page.locator("#error").waitFor({ state: "visible" });
  assert.match(await page.locator("#error").textContent(), /за 8 секунд/);
  assert.equal(await page.locator("#load-status").isVisible(), false);
  await page.getByRole("button", { name: "Обновить отчёт" }).click();
  await page.locator("#error").waitFor({ state: "hidden" });
  await verifyResults(page, report);
}

async function main() {
  const bytes = await readFile(reportPath, "utf8");
  const report = JSON.parse(bytes);
  const temp = await mkdtemp(path.join(os.tmpdir(), "trading-lab-monitor-"));
  const target = path.join(temp, "report.json");
  const args = process.env.CHROMIUM_BIN ? { executablePath: process.env.CHROMIUM_BIN } : {};
  let monitor;
  let proxy;
  let browser;
  try {
    monitor = await startMonitor(target);
    proxy = await startPrefixProxy(monitor.url);
    const prefix = `http://127.0.0.1:${proxy.address().port}/lab/`;
    browser = await chromium.launch(args);
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await verifyErrors(page, prefix, target, report);
    const api = await page.request.get(`${monitor.url}/api/report`);
    assert.equal(api.status(), 200);
    assert.equal(await api.text(), bytes);
    await page.getByRole("link", { name: "Рейтинг стратегий" }).click();
    await page.locator("#research").waitFor({ state: "visible" });
    const researchResponse = await page.request.get(`${prefix}api/research`);
    const research = await researchResponse.json();
    assert.equal(await page.locator("#rankings tr").count(), research.strategies.length);
    assert.equal(await page.locator("#decisions tr").count(), research.agent_model.checkpoints);
    assert.equal(
      await page.locator("#disabled tr").count(),
      research.strategies.reduce((sum, strategy) => sum + strategy.disabled_folds, 0),
    );
    assert.equal(
      await page.locator("#metrics .metric strong").nth(2).textContent(),
      number.format(research.strategies.find((strategy) => strategy.id === "ai").control_trades),
    );
    assert.deepEqual(errors, []);
    await page.close();

    const previousFormat = structuredClone(report);
    delete previousFormat.portfolio.total_fees;
    for (const trade of previousFormat.portfolio.trades) delete trade.fees;
    await writeFile(target, JSON.stringify(previousFormat));
    const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await mobile.goto(monitor.url);
    await verifyResults(mobile, report);
    await mobile.route("**/app.js", (route) => route.abort("failed"));
    await mobile.reload();
    await mobile.locator("#script-fallback").waitFor({ state: "visible" });
    assert.equal(await mobile.locator("#load-status").isVisible(), false);
    assert.equal(
      await mobile.getByRole("link", { name: "откройте отчёт в JSON" }).getAttribute("href"),
      "./api/report",
    );
    console.log(
      "Monitor verified: root and prefixed routes, actual trades/fees/equity, errors and recovery.",
    );
  } finally {
    await browser?.close();
    proxy?.close();
    monitor?.child.kill();
    await rm(temp, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
