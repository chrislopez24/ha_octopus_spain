// Run with node --test tests/test_cards.js. No frontend packages or live account required.
const { strict: assert } = require("node:assert");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(join(__dirname, "../custom_components/octopus_spain/www/octopus-invoice-card.js"), "utf8");

function loadCards(overrides = {}) {
  const registry = new Map();
  const context = vm.createContext({
    HTMLElement: class {},
    window: {},
    customElements: {
      get: (name) => registry.get(name),
      define: (name, Card) => {
        assert.ok(!registry.has(name));
        registry.set(name, Card);
      },
    },
    ...overrides,
  });
  const load = () => vm.runInContext(
    "(function () {" + source + "\nreturn { measurementDays, summarize, readingLabel }; })()", context,
  );
  return {
    ...load(), load, cards: context.window.customCards,
    Energy: registry.get("octopus-energy-card"), Invoices: registry.get("octopus-invoice-card"),
  };
}

test("both cards register once and discover matching sensors even after renaming", () => {
  const { load, cards, Energy, Invoices } = loadCards();
  load();
  assert.equal(cards.length, 2);
  const hass = {
    entities: { "sensor.other": { platform: "other" } },
    states: {
      "sensor.other": { attributes: { series: {}, recent_invoices: [] } },
      "sensor.facts": { attributes: { recent_invoices: [] } },
      "sensor.home": { attributes: { series: { daily: [] } } },
    },
  };
  assert.equal(Energy.getStubConfig(hass, ["sensor.other"], ["sensor.home"]).entity, "sensor.home");
  assert.equal(Invoices.getStubConfig(hass).entity, "sensor.facts");
  assert.equal(Invoices.getStubConfig(hass).limit, 12);
  assert.equal(Energy.getStubConfig({ states: {} }).entity, "");
  const entry = cards.find((card) => card.type === "octopus-energy-card");
  assert.equal(entry.getEntitySuggestion(hass, "sensor.home").config.type, "custom:octopus-energy-card");
  assert.equal(entry.getEntitySuggestion(hass, "sensor.facts"), null);
  assert.equal(Energy.getConfigForm().schema[0].selector.entity.filter.integration, "octopus_spain");
  assert.equal(Invoices.getConfigForm().schema.at(-1).selector.number.max, 12);
});

test("card configuration rejects bad entities and out-of-range options", () => {
  const { Energy, Invoices } = loadCards();
  const entity = "sensor.local";
  assert.throws(() => new Energy().setConfig({ entity: "switch.meter" }), /sensor/);
  assert.throws(() => new Energy().setConfig({ entity, days: 30 }), /31/);
  assert.throws(() => new Invoices().setConfig({ entity, limit: 0 }), /12/);
  assert.throws(() => new Invoices().setConfig({ entity, limit: 13 }), /12/);
  assert.throws(() => new Invoices().setConfig({ entity, limit: 1.5 }), /12/);
  new Energy().setConfig({ entity, days: "31" });
  new Invoices().setConfig({ entity, limit: 1 });
});

test("unrelated hass updates do not render either card or leave stale service references", () => {
  const { Energy, Invoices } = loadCards();
  for (const Card of [Energy, Invoices]) {
    const card = new Card();
    const entity = "sensor.local";
    const state = { state: "1", attributes: { series: {}, recent_invoices: [] } };
    let renders = 0;
    card.shadowRoot = { getElementById: () => ({}) };
    card.renderData = () => { renders++; return ""; };
    card.setConfig({ entity });
    for (let i = 0; i < 1000; i++) {
      card.hass = { states: { [entity]: state, "sensor.noise": { state: String(i) } }, revision: i };
    }
    assert.equal(renders, 1);
    assert.equal(card._hass.revision, 999);
    card.hass = { states: { [entity]: { ...state } } };
    assert.equal(renders, 2);
    card.hass = { states: {} };
    assert.equal(renders, 3);
  }
});

test("calendar windows preserve gaps, zeroes and dates across a Madrid clock change", () => {
  const { measurementDays, summarize, readingLabel } = loadCards();
  const attrs = {
    series: { daily: [
      { date: "2026-03-30", kwh: 0, cost_eur: 0 },
      { date: "2026-03-28", kwh: 2, cost_eur: 0.25 },
      { date: "2026-03-28", kwh: 3, cost_eur: 0.55 },
      { date: "2026-04-31", kwh: 100 },
      { date: "2026-04-02", kwh: -5 },
      { date: "2026-04-01", kwh: Infinity },
    ] },
    hourly_period_series: { daily: [
      { date: "2026-03-28", punta_kwh: 2, llano_kwh: 2, valle_kwh: 1 },
    ] },
  };
  const rows = measurementDays(attrs, 7);
  assert.equal(rows.length, 7);
  assert.equal(rows[0].stamp, Date.UTC(2026, 2, 24));
  assert.equal(rows[5].stamp, Date.UTC(2026, 2, 29));
  assert.equal(readingLabel(rows[5], false), "Sin lectura");
  assert.equal(rows[6].kwh, 0);
  assert.match(readingLabel(rows[6], false), /0 kWh · 0,00/);
  const result = summarize(rows);
  assert.equal(result.count, 2);
  assert.equal(result.kwh, 5);
  assert.equal(result.cost, 0.8);
  assert.equal(result.estimated, false);
  assert.equal(result.splitCount, 1);
  assert.deepEqual([...result.parts], [2, 2, 1]);
  assert.equal(measurementDays(attrs, 31)[0].stamp, Date.UTC(2026, 1, 28));
  assert.equal(measurementDays(null, 7).length, 0);
});

test("costs never mix API and estimates or present missing values as free energy", () => {
  const { measurementDays, summarize, readingLabel } = loadCards();
  const attrs = {
    series: { daily: [
      { date: "2026-04-01", kwh: 8, cost_eur: 1.85 },
      { date: "2026-04-02", kwh: 6, cost_eur: null },
    ] },
    hourly_period_series: { daily: [
      { date: "2026-04-01", punta_kwh: 2, llano_kwh: 1, valle_kwh: 1 },
    ] },
    estimated_cost_series_by_date: { "2026-04-01": 1.5 },
  };
  const partial = measurementDays(attrs, 7);
  assert.equal(partial.at(-2).parts, null);
  attrs.hourly_period_series.daily[0].punta_kwh = 5.999;
  assert.ok(measurementDays(attrs, 7).at(-2).parts);
  attrs.hourly_period_series.daily[0].punta_kwh = 5.998;
  assert.equal(measurementDays(attrs, 7).at(-2).parts, null);
  assert.equal(summarize(partial).cost, null);
  assert.match(readingLabel(partial.at(-1), false), /Sin coste/);
  attrs.estimated_cost_series_by_date["2026-04-02"] = 1;
  const estimates = summarize(measurementDays(attrs, 7));
  assert.equal(estimates.estimated, true);
  assert.equal(estimates.cost, 2.5);
  attrs.series.daily[1].cost_eur = 1.25;
  const official = summarize(measurementDays(attrs, 7));
  assert.equal(official.estimated, false);
  assert.equal(official.cost, 3.1);
});

test("invoice download uses a signed local path, with authenticated fallback on expiry", async () => {
  const path = "/api/octopus_spain/invoice/012345abcdef";
  let signedRequests = 0;
  const { Invoices } = loadCards({
    fetch: async (url, options) => {
      assert.equal(url, path + "?authSig=demo");
      assert.equal(options.cache, "no-store");
      return { status: ++signedRequests === 1 ? 200 : 401 };
    },
  });
  const card = new Invoices();
  let requests = 0;
  card._hass = {
    callWS: async (args) => {
      assert.equal(args.type, "auth/sign_path");
      assert.equal(args.path, path);
      return { path: path + "?authSig=demo" };
    },
    fetchWithAuth: async (url) => {
      requests++;
      assert.equal(url, path);
      return { status: 200 };
    },
  };
  assert.equal((await card.fetchInvoice(path)).status, 200);
  assert.equal(requests, 0);
  assert.equal((await card.fetchInvoice(path)).status, 200);
  assert.equal(signedRequests, 2);
  assert.equal(requests, 1);
  card._hass.callWS = async () => ({ path: "https://example.invalid/never-fetched" });
  assert.equal((await card.fetchInvoice(path)).status, 200);
  assert.equal(requests, 2);
  card._hass = {};
  await assert.rejects(() => card.fetchInvoice(path), /autenticación/);
});

test("one PDF click is enough and error documents are never saved", async () => {
  const saved = [];
  const revoked = [];
  const { Invoices } = loadCards({
    document: {
      createElement: () => ({ click() { saved.push(this.download); }, remove() {} }),
      body: { appendChild() {} },
    },
    URL: {
      createObjectURL: () => "blob:local",
      revokeObjectURL: (url) => revoked.push(url),
    },
    setTimeout: (callback) => callback(),
  });
  const card = new Invoices();
  const feedback = {};
  const button = { isConnected: true, setAttribute() {}, querySelector: () => ({ setAttribute() {} }) };
  card._pending = new Set();
  card.$ = () => feedback;
  const invoice = { invoice_id_hash: "012345abcdef" };
  const pdfHeaders = {
    "Content-Type": "application/pdf; charset=binary",
    "Content-Disposition": 'attachment; filename="factura_demo.pdf"',
  };
  let fetches = 0;
  card.fetchInvoice = async () => {
    fetches++;
    return new Response("%PDF-1.6", { headers: pdfHeaders });
  };
  await Promise.all([card.downloadInvoice(invoice, button), card.downloadInvoice(invoice, button)]);
  assert.equal(fetches, 1);
  assert.deepEqual(saved, ["factura_demo.pdf"]);
  assert.deepEqual(revoked, ["blob:local"]);
  for (const response of [
    new Response("html", { headers: pdfHeaders }),
    new Response("%PDF", { headers: { "Content-Type": "text/plain" } }),
    new Response(null, { status: 502 }),
  ]) {
    card.fetchInvoice = async () => response;
    await card.downloadInvoice(invoice, button);
    assert.match(feedback.textContent, /PDF|502/);
    assert.equal(card._pending.size, 0);
  }
  assert.equal(saved.length, 1);
});

test("invoice errors belong to the current sensor state, including late failures", async () => {
  const { Invoices } = loadCards();
  const card = new Invoices();
  const elements = { body: { replaceChildren() {} }, title: {}, refresh: {}, status: {}, count: {}, feedback: {} };
  card.shadowRoot = { getElementById: (id) => elements[id] };
  card._pending = new Set();
  card.fetchInvoice = async () => new Response(null, { status: 502 });
  const button = { isConnected: true, setAttribute() {}, querySelector: () => ({ setAttribute() {} }) };
  const download = () => card.downloadInvoice({ invoice_id_hash: "012345abcdef" }, button);
  const entity = "sensor.facts";
  const state = { state: "0", attributes: { recent_invoices: [] } };
  card.setConfig({ entity });
  card.hass = { states: { [entity]: state } };
  await download();
  card.hass = { states: { [entity]: state, "sensor.noise": { state: "2" } } };
  assert.match(elements.feedback.textContent, /502/);
  card.hass = { states: { [entity]: { ...state, attributes: { ...state.attributes, stale: true } } } };
  assert.equal(elements.feedback.textContent, "");
  const late = download();
  card.hass = { states: { [entity]: { state: "unavailable" } } };
  await late;
  assert.equal(elements.feedback.textContent, "");
  assert.match(elements.status.textContent, /no está disponible/);
});

test("refresh is single-flight and targets only the configured entity", async () => {
  const { Invoices } = loadCards();
  const card = new Invoices();
  const attrs = new Map();
  const refresh = { id: "refresh", setAttribute: (k, v) => attrs.set(k, v), getAttribute: (k) => attrs.get(k) };
  card.$ = () => refresh;
  card.setConfig({ entity: "sensor.renamed" });
  let calls = 0;
  card._hass = { callService: async (domain, name, options) => {
    calls++;
    assert.equal(domain + "." + name, "homeassistant.update_entity");
    assert.equal(options.entity_id, "sensor.renamed");
  } };
  await Promise.all([card.refreshInvoices(), card.refreshInvoices()]);
  assert.equal(calls, 1);
  assert.equal(attrs.get("aria-busy"), "false");
  assert.equal(refresh.textContent, "");
});
