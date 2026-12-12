// Both cards share the original resource URL so existing dashboards only load one module.
const euros = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR" });
const energy = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 3 });
const shortDate = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short", timeZone: "UTC" });
const fullDate = new Intl.DateTimeFormat("es-ES", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
const periods = ["Punta", "Llano", "Valle"];

function parseDate(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) && new Date(stamp).toISOString().startsWith(value) ? stamp : null;
}

function dateRange(start, end) {
  return start !== null && end !== null && end >= start
    ? fullDate.formatRange(start, end) : "";
}

function configForm(label, option, optionLabel) {
  return {
    schema: [
      {
        name: "entity", required: true,
        selector: { entity: { filter: { integration: "octopus_spain", domain: "sensor" } } },
      },
      { name: "title", selector: { text: {} } },
      option,
    ],
    computeLabel: ({ name }) => ({ entity: label, title: "Título", [option.name]: optionLabel })[name],
  };
}

const commonStyles = `
  :host {
    display: block;
    min-width: 0;
    --muted: var(--secondary-text-color, #596570);
    --accent: var(--primary-color, #007fa6);
    --line: var(--divider-color, #87939d44);
  }
  ha-card {
    display: block;
    container-type: inline-size;
    padding: 16px;
    color: var(--primary-text-color, #172732);
    font-variant-numeric: tabular-nums;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  [hidden] { display: none !important; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  h2 { margin: 0; font-size: 1.0625rem; font-weight: 600; }
  .secondary, #status, #feedback { color: var(--muted); font-size: .8125rem; }
  #status, #feedback:not(:empty) { margin-top: 12px; }
  button {
    background: transparent;
    border: 0;
    border-radius: 8px;
    font: inherit;
    color: inherit;
    padding: 0;
    min-width: 0;
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
  }
  button:disabled, button[aria-disabled=true] { cursor: default; }
  button:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
  button:active:not(:disabled) { background: var(--divider-color); }
  @media (hover: hover) {
    button:hover:not(:disabled, [aria-disabled=true]) {
      background-color: var(--secondary-background-color, #8193a41c);
    }
  }
  .icon { display: grid; place-items: center; width: 44px; height: 44px; flex: none; }
  .icon:disabled { color: var(--disabled-text-color, var(--muted)); }
  ha-icon { --mdc-icon-size: 21px; }
`;

class OctopusCard extends HTMLElement {
  static matches(hass, id) {
    const platform = hass?.entities?.[id]?.platform;
    return id.startsWith("sensor.") && (!platform || platform === "octopus_spain")
      && hass?.states?.[id]?.attributes?.[this.attribute] != null;
  }

  static getStubConfig(hass, entities, fallback) {
    const matches = (id) => this.matches(hass, id);
    const ids = entities ?? Object.keys(hass?.states ?? {});
    const entity = ids.find(matches) ?? fallback?.find(matches) ?? "";
    return { ...this.defaults, entity };
  }

  setConfig(config) {
    if (typeof config?.entity !== "string" || (config.entity && !/^sensor\.[a-z0-9_]+$/.test(config.entity))) {
      throw new Error("Selecciona una entidad de tipo sensor.");
    }
    this.config = { ...this.constructor.defaults, ...config };
    this.update(true);
  }

  set hass(hass) {
    this._hass = hass;
    this.update(false);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  $(id) {
    return this.shadowRoot.getElementById(id);
  }

  update(force) {
    if (!this.config || !this._hass) return;
    const state = this._hass.states?.[this.config.entity];
    // Lovelace supplies a new hass object on every change in the entire home.
    const changed = state !== this._state;
    if (!force && this.shadowRoot && !changed) return;
    this._state = state;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this.mount();
    }
    this.$("title").textContent = this.config.title ?? this.constructor.defaults.title;
    let message = "";
    if (!this.config.entity) message = `Selecciona el sensor de ${this.constructor.sensor} en el editor.`;
    else if (!state) message = `No se encuentra ${this.config.entity}. Revisa la entidad en el editor.`;
    else if (state.state === "unavailable") message = "Octopus no está disponible en este momento.";
    else if (state.state === "unknown") message = "Aún no se han recibido datos de Octopus.";
    else if (!this.constructor.matches(this._hass, this.config.entity)) {
      message = `Esta entidad no contiene ${this.constructor.sensor}. Revisa el sensor elegido.`;
    }
    const attrs = message ? null : state.attributes;
    const empty = this.renderData(attrs, changed);
    this.$("body").hidden = !attrs || Boolean(empty);
    if (attrs?.stale) {
      message = empty
        ? "No se pudieron consultar los datos de Octopus."
        : "Se muestran los últimos datos guardados. La actualización falló.";
    }
    this.$("status").textContent = message || empty;
    this.$("status").hidden = !message && !empty;
  }
}

class OctopusInvoiceCard extends OctopusCard {
  static defaults = { title: "Facturas Octopus", limit: 12 };
  static attribute = "recent_invoices";
  static sensor = "facturas";

  static getConfigForm() {
    return configForm("Sensor de facturas", {
      name: "limit", default: 12,
      selector: { number: { min: 1, max: 12, step: 1, mode: "slider" } },
    }, "Número máximo de facturas");
  }

  setConfig(config) {
    const limit = Number(config?.limit ?? 12);
    if (!Number.isInteger(limit) || limit < 1 || limit > 12) {
      throw new Error("El número de facturas debe estar entre 1 y 12.");
    }
    super.setConfig({ ...config, limit });
  }

  getCardSize() {
    return 2 + (this._count ?? this.config?.limit ?? 12);
  }

  mount() {
    this.shadowRoot.innerHTML = `
      <style>
        ${commonStyles}
        #refresh { margin: -6px -8px -6px 0; }
        #body { margin: 10px 0 -8px; padding: 0; list-style: none; }
        li + li { border-top: 1px solid var(--line); }
        .invoice {
          display: grid;
          grid-template-columns: minmax(0, 1fr) auto 28px;
          width: 100%;
          align-items: center;
          gap: 10px;
          text-align: start;
          padding: 10px 0;
          min-height: 60px;
        }
        .details { display: grid; gap: 2px; font-size: .9375rem; }
        .amount { font-size: 1rem; font-weight: 600; }
        .invoice ha-icon { color: var(--accent); justify-self: center; }
        .invoice:disabled ha-icon { color: var(--muted); }
        .annulled { text-decoration: line-through; }
        @container (max-width: 280px) {
          .invoice { grid-template-columns: minmax(0, 1fr) 28px; gap: 4px; }
          .invoice ha-icon { grid-area: 1 / 2 / 3; }
        }
        @media (prefers-reduced-motion: no-preference) {
          button[aria-busy=true] ha-icon { animation: rotation 1s linear infinite; }
          @keyframes rotation { to { transform: rotate(1turn); } }
        }
      </style>
      <ha-card>
        <header>
          <div><h2 id="title"></h2><div class="secondary" id="count"></div></div>
          <button type="button" class="icon" id="refresh" aria-label="Actualizar facturas" title="Actualizar facturas">
            <ha-icon icon="mdi:refresh" aria-hidden="true"></ha-icon>
          </button>
        </header>
        <div id="status" role="status"></div>
        <div id="feedback" role="status"></div>
        <ul id="body"></ul>
      </ha-card>`;
    this.$("refresh").onclick = () => this.refreshInvoices();
    this._pending = new Set();
  }

  renderData(attrs, changed) {
    if (changed || !attrs) this.$("feedback").textContent = "";
    const invoices = Array.isArray(attrs?.recent_invoices)
      ? attrs.recent_invoices.filter(Boolean).slice(0, this.config.limit) : [];
    this._count = invoices.length;
    this.$("count").textContent = invoices.length
      ? (invoices.length === 1 ? "1 factura reciente" : `${invoices.length} facturas recientes`) : "";
    this.$("refresh").disabled = !this._state || (attrs === null && this._state.state !== "unavailable");
    this.$("body").replaceChildren(...invoices.map((invoice, index) => {
      const row = document.createElement("li");
      row.innerHTML = `
        <button class="invoice" type="button">
          <span class="details"><span class="period"></span><span class="secondary"></span></span>
          <span class="amount"></span>
          <ha-icon aria-hidden="true"></ha-icon>
        </button>`;
      const button = row.firstElementChild;
      const label = dateRange(parseDate(invoice.period_start), parseDate(invoice.period_end))
        || invoice.period_label || invoice.label || `Factura ${index + 1}`;
      const issued = parseDate(invoice.issued_date);
      const available = invoice.document_available && /^[a-f\d]{12}$/i.test(invoice.invoice_id_hash);
      const info = [
        invoice.annulled ? "Anulada" : (invoice.held ? "Retenida" : ""),
        issued !== null ? `Emitida el ${fullDate.format(issued)}` : "",
        available ? "" : "Sin PDF",
      ].filter(Boolean);
      button.querySelector(".period").textContent = label;
      button.querySelector(".secondary").textContent = info.join(" · ");
      const amount = button.querySelector(".amount");
      amount.textContent = Number.isFinite(invoice.amount_eur) ? euros.format(invoice.amount_eur) : "";
      amount.classList.toggle("annulled", Boolean(invoice.annulled));
      button.disabled = !available;
      button.title = available ? "Descargar PDF" : "PDF no disponible";
      button.setAttribute("aria-label", [button.title, label, ...info, amount.textContent].join(" · "));
      if (available) {
        this.setBusy(button, this._pending.has(invoice.invoice_id_hash));
        button.onclick = () => this.downloadInvoice(invoice, button);
      } else {
        button.querySelector("ha-icon").setAttribute("icon", "mdi:file-document-remove-outline");
      }
      return row;
    }));
    return invoices.length ? "" : "Aún no hay facturas. Pulsa Actualizar para volver a consultar Octopus.";
  }

  setBusy(button, busy) {
    button.setAttribute("aria-busy", String(busy));
    button.setAttribute("aria-disabled", String(busy));
    if (button.id !== "refresh") {
      button.querySelector("ha-icon").setAttribute("icon", busy ? "mdi:loading" : "mdi:download");
    }
  }

  showError(state, message) {
    // A request can finish after the account changed or became unavailable.
    if (state === this._state) this.$("feedback").textContent = message;
  }

  async refreshInvoices() {
    const button = this.$("refresh");
    if (button.disabled || button.getAttribute("aria-busy") === "true") return;
    const state = this._state;
    this.setBusy(button, true);
    this.$("feedback").textContent = "";
    try {
      await this._hass.callService("homeassistant", "update_entity", { entity_id: this.config.entity });
    } catch {
      this.showError(state, "No se pudieron actualizar las facturas. Vuelve a intentarlo.");
    } finally {
      this.setBusy(button, false);
    }
  }

  async downloadInvoice(invoice, button) {
    const hash = invoice.invoice_id_hash;
    if (this._pending.has(hash)) return;
    const state = this._state;
    this._pending.add(hash);
    this.setBusy(button, true);
    this.$("feedback").textContent = "";
    try {
      const response = await this.fetchInvoice(`/api/octopus_spain/invoice/${encodeURIComponent(hash)}`);
      if (!response.ok) {
        this.showError(state, `No se pudo descargar la factura (${response.status}). Actualiza la lista e inténtalo de nuevo.`);
        return;
      }
      const type = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
      const blob = type === "application/pdf" ? await response.blob() : null;
      if (!blob || await blob.slice(0, 4).text() !== "%PDF") {
        this.showError(state, "Octopus no devolvió un PDF. Actualiza la lista e inténtalo de nuevo.");
        return;
      }
      const link = document.createElement("a");
      const disposition = response.headers.get("content-disposition") ?? "";
      const filename = disposition.match(/filename="([a-z0-9_-]+\.pdf)"/i)?.[1];
      link.download = filename ?? `octopus_spain_factura_${hash}.pdf`;
      link.href = URL.createObjectURL(blob);
      document.body.appendChild(link);
      try {
        link.click();
      } finally {
        link.remove();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      }
    } catch {
      this.showError(state, "No se pudo descargar el PDF. Comprueba la conexión e inténtalo de nuevo.");
    } finally {
      this._pending.delete(hash);
      if (button.isConnected) this.setBusy(button, false);
      else this.update(true);
    }
  }

  async fetchInvoice(path) {
    let signedPath;
    try {
      const signed = await this._hass.callWS({ type: "auth/sign_path", path, expires: 60 });
      signedPath = signed?.path;
    } catch {
      // Some frontends only expose fetchWithAuth.
    }
    const options = { cache: "no-store", redirect: "error", referrerPolicy: "no-referrer" };
    if (typeof signedPath === "string" && signedPath.startsWith(`${path}?`)) {
      const response = await fetch(signedPath, options);
      if (![401, 403].includes(response.status)) return response;
    }
    return this.authenticatedFetch(path, options);
  }

  authenticatedFetch(path, options) {
    if (this._hass.fetchWithAuth) return this._hass.fetchWithAuth(path, options);
    const token = this._hass.auth?.data?.access_token;
    if (!token) throw new Error("Se requiere autenticación.");
    return fetch(path, { ...options, headers: { Authorization: `Bearer ${token}` } });
  }
}

// The coordinator already groups readings by their Madrid calendar date. Use UTC
// for these date-only labels and steps so a browser's timezone cannot shift them.
function measurementDays(attrs, count) {
  const daily = new Map();
  let end = -Infinity;
  for (const row of Array.isArray(attrs?.series?.daily) ? attrs.series.daily : []) {
    const stamp = parseDate(row?.date);
    if (stamp === null || !Number.isFinite(row.kwh) || row.kwh < 0) continue;
    // Older versions can provide one row per tariff period on the same day.
    const known = daily.get(stamp) ?? { kwh: 0, cost: 0 };
    known.kwh += row.kwh;
    known.cost = known.cost !== null && Number.isFinite(row.cost_eur) ? known.cost + row.cost_eur : null;
    daily.set(stamp, known);
    end = Math.max(end, stamp);
  }
  if (!daily.size) return [];
  const hours = attrs.hourly_period_series?.daily;
  const breakdown = new Map((Array.isArray(hours) ? hours : []).map((row) => [row?.date, row]));
  return Array.from({ length: count }, (_, i) => {
    const stamp = end - (count - i - 1) * 86400000;
    const date = new Date(stamp).toISOString().slice(0, 10);
    const day = daily.get(stamp);
    if (!day) return { stamp, kwh: null, cost: null, estimate: null, parts: null };
    const hourly = breakdown.get(date);
    const parts = [hourly?.punta_kwh, hourly?.llano_kwh, hourly?.valle_kwh];
    // Match the backend's 1 Wh tolerance after rounding to six decimal places.
    const complete = parts.every((n) => Number.isFinite(n) && n >= 0)
      && Math.round(Math.abs(parts[0] + parts[1] + parts[2] - day.kwh) * 1e6) <= 1000;
    const estimate = attrs.estimated_cost_series_by_date?.[date];
    return {
      stamp, ...day,
      estimate: Number.isFinite(estimate) ? estimate : null,
      parts: complete ? parts : null,
    };
  });
}

function summarize(days) {
  const readings = days.filter((day) => day.kwh !== null);
  const api = readings.every((day) => day.cost !== null);
  const estimated = !api && readings.every((day) => day.estimate !== null);
  const splits = readings.filter((day) => day.parts);
  return {
    count: readings.length,
    kwh: readings.reduce((sum, day) => sum + day.kwh, 0),
    cost: api || estimated
      ? readings.reduce((sum, day) => sum + (api ? day.cost : day.estimate), 0) : null,
    estimated,
    parts: periods.map((_, i) => splits.reduce((sum, day) => sum + day.parts[i], 0)),
    splitCount: splits.length,
  };
}

function readingLabel(day, preferEstimate) {
  if (day.kwh === null) return "Sin lectura";
  const estimated = preferEstimate || day.cost === null;
  const cost = estimated ? day.estimate : day.cost;
  const price = cost === null ? "Sin coste disponible" : euros.format(cost) + (estimated ? " est." : "");
  return `${energy.format(day.kwh)} kWh · ${price}`;
}

class OctopusEnergyCard extends OctopusCard {
  static defaults = { title: "Consumo Octopus", days: "7" };
  static attribute = "series";
  static sensor = "series de medición";

  static getConfigForm() {
    return configForm("Sensor de series de medición", {
      name: "days", default: "7",
      selector: { select: { mode: "list", options: [
        { value: "7", label: "7 días" }, { value: "31", label: "31 días" },
      ] } },
    }, "Periodo inicial");
  }

  setConfig(config) {
    const days = Number(config?.days ?? 7);
    if (days !== 7 && days !== 31) throw new Error("Selecciona un periodo de 7 o 31 días.");
    this._days = days;
    this._selectedDate = null;
    super.setConfig(config);
  }

  getCardSize() {
    return 8;
  }

  mount() {
    this.shadowRoot.innerHTML = `
      <style>
        ${commonStyles}
        :host {
          --punta: #db5078;
          --llano: #597fdc;
          --valle: #13927e;
          --plain: #7d8b99;
        }
        header { flex-wrap: wrap; }
        #range { display: flex; padding: 3px; border-radius: 12px; background: var(--secondary-background-color, #8193a41c); }
        #range button { padding: 0 10px; height: 36px; font-size: .8125rem; }
        #range [aria-pressed=true] {
          font-weight: 600;
          background: var(--card-background-color, var(--ha-card-background, #fff));
          box-shadow: 0 1px 3px #00173326;
        }
        #metrics { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; justify-content: space-between; margin: 14px 0 16px; }
        #metrics > div:last-child { text-align: end; }
        #metrics strong { display: block; font-size: 1.375rem; font-weight: 600; }
        #chart { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 8px; }
        #scale { display: flex; flex-direction: column; justify-content: space-between; text-align: end; margin: -8px 0; }
        #bars {
          height: 116px;
          display: flex;
          position: relative;
          border-block: 1px solid var(--line);
          isolation: isolate;
        }
        #bars::before {
          content: "";
          position: absolute;
          inset: 50% 0 auto;
          border-top: 1px dashed var(--line);
          z-index: -1;
        }
        #bars button {
          flex: 1;
          display: flex;
          position: relative;
          justify-content: center;
          align-items: end;
          border-radius: 4px;
        }
        #bars [aria-pressed=true] { background: color-mix(in srgb, currentColor 11%, transparent); }
        #bars [aria-pressed=true]::after {
          content: "";
          position: absolute;
          inset: auto 8% -2px;
          height: 2px;
          background: currentColor;
        }
        .bar {
          display: flex;
          flex-direction: column;
          width: 68%;
          max-width: 46px;
          background: var(--plain);
          border-radius: 4px 4px 0 0;
          overflow: hidden;
        }
        .bar span { flex-basis: 0; }
        .p0 { background-color: var(--punta); }
        .p1 { background-color: var(--llano); }
        .p2 { background-color: var(--valle); }
        .missing { width: 65%; margin-bottom: 4px; border-bottom: 2px dashed var(--muted); }
        .zero { border-bottom: 2px solid currentColor; }
        #ticks { grid-column: 2; display: flex; justify-content: space-between; }
        #periods { display: flex; justify-content: space-between; gap: 6px; flex-wrap: wrap; margin-top: 16px; }
        #periods i { display: inline-block; height: 10px; width: 10px; border-radius: 3px; margin-right: 5px; }
        #periods strong { display: block; font-weight: 500; font-size: .9375rem; }
        #detail {
          display: grid;
          grid-template-columns: 44px 1fr 44px;
          align-items: center;
          text-align: center;
          margin: 14px 0 0;
          padding-top: 10px;
          border-top: 1px solid var(--line);
        }
        #value { font-weight: 500; font-size: .9375rem; }
        #notes:not(:empty) { text-align: center; margin-top: 8px; }
        #coverage:not(:empty) { margin-top: 6px; }
        @container (max-width: 280px) {
          #range { flex: 1 0 100%; box-sizing: border-box; }
          #range button { flex: 1; }
          #metrics strong { font-size: 1.125rem; }
          #metrics > div:last-child { text-align: start; }
          #ticks span:nth-child(2) { display: none; }
          #periods { display: grid; }
          #periods strong { display: inline; margin-left: 8px; }
        }
        @media (prefers-reduced-motion: no-preference) {
          #bars button { transition: background-color 160ms ease-out; }
        }
      </style>
      <ha-card>
        <header>
          <div><h2 id="title"></h2><div class="secondary" id="dates"></div></div>
          <div id="range" role="group" aria-label="Periodo">
            <button type="button" value="7">7 días</button>
            <button type="button" value="31">31 días</button>
          </div>
        </header>
        <div id="status" role="status"></div>
        <div id="body">
          <div id="metrics">
            <div><span class="secondary" id="total-label"></span><strong id="total"></strong></div>
            <div><span class="secondary" id="cost-label"></span><strong id="cost"></strong></div>
          </div>
          <div id="chart">
            <div id="scale" class="secondary" aria-hidden="true"><span></span><span></span><span>0</span></div>
            <div id="bars" role="group" aria-label="Consumo diario en kWh. Usa las flechas para cambiar de día."></div>
            <div id="ticks" class="secondary" aria-hidden="true"><span></span><span></span><span></span></div>
          </div>
          <div id="periods">
            ${periods.map((name, i) => `<div><span class="secondary"><i class="p${i}"></i>${name}</span><strong></strong></div>`).join("")}
          </div>
          <div id="coverage" class="secondary"></div>
          <div id="detail">
            <button type="button" id="previous" class="icon" aria-label="Día anterior"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
            <div role="status" aria-atomic="true"><div class="secondary" id="day"></div><div id="value"></div></div>
            <button type="button" id="next" class="icon" aria-label="Día siguiente"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
          </div>
          <div id="notes" class="secondary"></div>
        </div>
      </ha-card>`;
    for (const button of this.$("range").children) {
      button.onclick = () => {
        if (this._days === Number(button.value)) return;
        this._days = Number(button.value);
        this.update(true);
      };
    }
    this.$("previous").onclick = () => this.select(this._index - 1);
    this.$("next").onclick = () => this.select(this._index + 1);
    this.$("bars").onkeydown = (event) => {
      const index = {
        ArrowLeft: this._index - 1, ArrowRight: this._index + 1,
        Home: 0, End: this._days - 1,
      }[event.key];
      if (index === undefined) return;
      event.preventDefault();
      this.select(index);
      this.$("bars").children[this._index].focus();
    };
  }

  renderData(attrs) {
    const rows = measurementDays(attrs, this._days);
    this._rows = rows;
    for (const button of this.$("range").children) {
      button.disabled = !rows.length;
      button.setAttribute("aria-pressed", String(this._days === Number(button.value)));
    }
    this.$("dates").textContent = rows.length ? dateRange(rows[0].stamp, rows.at(-1).stamp) : "";
    if (!rows.length) return "Octopus todavía no ha publicado lecturas diarias completas.";
    const summary = summarize(rows);
    this._estimated = summary.estimated;
    this.$("total-label").textContent = summary.count === this._days
      ? "Consumo total" : `Consumo (${summary.count} de ${this._days} días)`;
    this.$("total").textContent = `${energy.format(summary.kwh)} kWh`;
    this.$("cost-label").textContent = summary.cost === null ? "Coste" : summary.estimated ? "Coste estimado" : "Coste de Octopus";
    this.$("cost").textContent = summary.cost === null ? "—" : euros.format(summary.cost);
    this.$("periods").hidden = !summary.splitCount;
    summary.parts.forEach((value, i) => {
      this.$("periods").children[i].querySelector("strong").textContent = `${energy.format(value)} kWh`;
    });
    this.$("coverage").textContent = summary.splitCount === summary.count ? ""
      : summary.splitCount ? `Desglose horario de ${summary.splitCount} de ${summary.count} días.`
        : "Sin desglose horario para este periodo.";
    this.$("notes").textContent = summary.estimated
      ? "Estimación de energía sin potencia ni impuestos."
      : summary.cost === null ? "No hay un coste completo para este periodo." : "";

    const max = Math.max(1, Math.ceil(Math.max(...rows.map((row) => row.kwh ?? 0))));
    this.$("scale").children[0].textContent = energy.format(max);
    this.$("scale").children[1].textContent = energy.format(max / 2);
    [0, (rows.length - 1) / 2, rows.length - 1].forEach((index, i) => {
      this.$("ticks").children[i].textContent = shortDate.format(rows[index].stamp);
    });
    const bars = this.$("bars");
    const hadFocus = bars.contains(this.shadowRoot.activeElement);
    bars.replaceChildren(...rows.map((row, i) => this.bar(row, i, max)));
    const selected = rows.findIndex((row) => row.stamp === this._selectedDate);
    this.select(selected === -1 ? rows.length - 1 : selected);
    if (hadFocus) bars.children[this._index].focus();
    return "";
  }

  bar(row, index, max) {
    const button = document.createElement("button");
    button.type = "button";
    button.tabIndex = -1;
    button.setAttribute("aria-pressed", "false");
    button.onclick = () => this.select(index);
    const split = row.parts?.map((value, i) => `${periods[i]} ${energy.format(value)} kWh`);
    button.title = [fullDate.format(row.stamp), readingLabel(row, this._estimated), ...(split ?? [])].join(" · ");
    button.setAttribute("aria-label", button.title);
    const bar = document.createElement("span");
    bar.className = row.kwh === null ? "missing" : row.kwh === 0 ? "bar zero" : "bar";
    bar.style.height = `${(row.kwh ?? 0) / max * 100}%`;
    row.parts?.forEach((value, i) => {
      const part = document.createElement("span");
      part.className = `p${i}`;
      part.style.flexGrow = row.kwh ? String(100 * value / row.kwh) : "0";
      bar.appendChild(part);
    });
    button.appendChild(bar);
    return button;
  }

  select(index) {
    const row = this._rows[index];
    if (!row) return;
    const buttons = this.$("bars").children;
    const previous = buttons[this._index];
    if (previous) {
      previous.setAttribute("aria-pressed", "false");
      previous.tabIndex = -1;
    }
    buttons[index].setAttribute("aria-pressed", "true");
    buttons[index].tabIndex = 0;
    this._index = index;
    this._selectedDate = index === this._days - 1 ? null : row.stamp;
    this.$("day").textContent = fullDate.format(row.stamp);
    this.$("value").textContent = readingLabel(row, this._estimated);
    this.$("previous").disabled = index === 0;
    this.$("next").disabled = index === this._days - 1;
  }
}

window.customCards = window.customCards || [];
for (const [type, Card, description] of [
  ["octopus-invoice-card", OctopusInvoiceCard, "Consulta tus facturas y descarga los documentos PDF."],
  ["octopus-energy-card", OctopusEnergyCard, "Explora el consumo, el coste diario y los periodos de 7 o 31 días."],
]) {
  if (!customElements.get(type)) customElements.define(type, Card);
  if (!window.customCards.some((entry) => entry.type === type)) {
    window.customCards.push({
      type, name: Card.defaults.title, description,
      getEntitySuggestion: (hass, entity) => Card.matches(hass, entity)
        ? { config: { type: `custom:${type}`, entity } } : null,
    });
  }
}
