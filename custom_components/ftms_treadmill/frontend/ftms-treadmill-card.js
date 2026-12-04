// FTMS Treadmill card: live workout stats and controls for the ftms_treadmill integration.
// Served by the integration itself; add it with `type: custom:ftms-treadmill-card`.

const PLATFORM = "ftms_treadmill";
const KEYS = {
  sensor: ["average_speed", "speed", "incline", "distance", "elevation_gain", "calories",
           "heart_rate", "elapsed_time", "remaining_time", "power"],
  number: ["target_speed", "target_incline"],
  button: ["start", "stop", "pause", "reset"],
  switch: ["power"],  // stored as power_switch: "power" is also a sensor
  select: ["person"],
};
const SEND_DELAY = 700;   // ms after the last +/- tap before the value is sent
const PENDING_TTL = 6000; // ms to show a sent target before falling back to the live value

// One color per person, in a fixed order (people sorted by name): a categorical palette
// checked for color-blind separation, with steps chosen separately for light and dark.
const PERSON_COLORS = {
  light: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
  dark: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
};
const personColor = (hass, i) => i < 0 ? "var(--disabled-text-color, #9e9e9e)"
  : PERSON_COLORS[hass.themes?.darkMode ? "dark" : "light"][i % 8];
const personNames = (hass) => Object.entries(hass.states)
  .filter(([id]) => id.startsWith("person.")).map(([, s]) => s.attributes.friendly_name).sort();

const num = (s) => {
  const v = s ? parseFloat(s.state) : NaN;
  return Number.isFinite(v) ? v : null;
};
const decimals = (step) => (String(step).split(".")[1] || "").length;
const fmt = (v, d) => (v == null ? "–" : v.toFixed(d));

function fmtTime(s) {
  if (s == null) return "–";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

function fmtDistance(state) {
  const v = num(state);
  if (v == null) return ["–", ""];
  const unit = state.attributes.unit_of_measurement;
  if (unit === "ft") return [(v / 5280).toFixed(2), "mi"];
  if (unit === "m") return [(v / 1000).toFixed(2), "km"];
  return [v.toFixed(2), unit || ""];
}

const STYLE = `
  :host { display: block; }
  [hidden] { display: none !important; }
  ha-card { padding: 16px; display: flex; flex-direction: column; gap: 16px; }
  .head { display: flex; align-items: center; gap: 10px; }
  .head > ha-icon { color: var(--primary-color); }
  .name { flex: 1; font-size: 1.15em; font-weight: 500; }
  .status { display: flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px;
    font-size: .85em; color: var(--secondary-text-color); background: var(--secondary-background-color); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--disabled-text-color, #9e9e9e); }
  .status.running .dot { background: var(--success-color, #43a047); box-shadow: 0 0 0 3px rgba(67,160,71,.25); }
  .status.running { color: var(--primary-text-color); }
  .hero { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  .metric { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 14px 12px 12px;
    border-radius: 14px; background: var(--secondary-background-color); }
  .label { font-size: .75em; letter-spacing: .08em; text-transform: uppercase; color: var(--secondary-text-color); }
  .value { display: flex; align-items: baseline; gap: 4px; }
  .num { font-size: 2.8em; font-weight: 600; line-height: 1; font-variant-numeric: tabular-nums; }
  .unit { color: var(--secondary-text-color); }
  .target { min-height: 1.3em; font-size: .85em; font-weight: 500; color: var(--primary-color); }
  .gauge { width: 100%; height: 18px; display: flex; align-items: center; }
  .bar { width: 100%; height: 6px; border-radius: 3px; background: var(--divider-color); overflow: hidden; }
  .fill { height: 100%; width: 0; border-radius: 3px; background: var(--primary-color); transition: width .5s; }
  .adj { display: flex; gap: 12px; }
  button { font: inherit; color: inherit; border: none; background: none; cursor: pointer; padding: 0; }
  button:disabled { opacity: .38; cursor: default; }
  button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .adj button { width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center;
    background: var(--card-background-color); border: 1px solid var(--divider-color); }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); gap: 8px; text-align: center; }
  .sv { font-size: 1.3em; font-weight: 500; font-variant-numeric: tabular-nums; }
  .su { font-size: .7em; margin-left: 2px; color: var(--secondary-text-color); }
  .sl { font-size: .75em; color: var(--secondary-text-color); }
  .actions { display: flex; gap: 8px; }
  .act { flex: 1; height: 48px; border-radius: 14px; display: flex; align-items: center; justify-content: center;
    gap: 6px; font-weight: 500; background: var(--secondary-background-color); }
  .act.start { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .act.stop { background: var(--error-color, #db4437); color: #fff; }
  .act.reset { flex: 0 0 48px; }
  .act.busy { opacity: .6; }
  .warn { color: var(--error-color, #db4437); }
  .pwr { width: 40px; height: 40px; border-radius: 50%; display: grid; place-items: center;
    background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .pwr.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .pwr.busy { animation: pulse 1.2s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .45; } }
  .watts { font-variant-numeric: tabular-nums; }
  .who { display: flex; align-items: center; gap: 4px; padding: 4px 10px 4px 6px; border-radius: 999px;
    font-size: .85em; background: var(--secondary-background-color); }
  .who ha-icon { --mdc-icon-size: 18px; color: var(--secondary-text-color); }
`;

const metric = (k, label, gauge) => `
  <div class="metric">
    <div class="label">${label}</div>
    <div class="value"><span class="num" id="${k}-num">–</span><span class="unit" id="${k}-unit"></span></div>
    <div class="gauge">${gauge}</div>
    <div class="target" id="${k}-target" aria-live="polite"></div>
    <div class="adj">
      <button id="${k}-dec" aria-label="Decrease ${label.toLowerCase()}"><ha-icon icon="mdi:minus"></ha-icon></button>
      <button id="${k}-inc" aria-label="Increase ${label.toLowerCase()}"><ha-icon icon="mdi:plus"></ha-icon></button>
    </div>
  </div>`;

const stat = (k, label) => `
  <div class="stat" id="${k}-stat"><div class="sv"><span id="${k}-v">–</span><span class="su" id="${k}-u"></span></div>
  <div class="sl">${label}</div></div>`;

const action = (k, label, icon) => `
  <button class="act ${k}" id="${k}-btn" aria-label="${label}" title="${label}">
    <ha-icon icon="${icon}"></ha-icon>${k === "reset" ? "" : `<span>${label}</span>`}
  </button>`;

class FtmsTreadmillCard extends HTMLElement {
  static getStubConfig() { return {}; }

  setConfig(config) {
    this._config = config || {};
    this._ents = null;
    this._pending = {};
    this._timers = {};
    if (this._hass) this.hass = this._hass;
  }

  getCardSize() { return 7; }
  getGridOptions() { return { columns: 12, min_columns: 6, rows: "auto" }; }

  _resolve(hass) {
    const found = {};
    let device = this._config.device_id;
    for (const [id, e] of Object.entries(hass.entities || {})) {
      if (e.platform !== PLATFORM || (device && e.device_id !== device)) continue;
      device = e.device_id;
      const [domain, obj] = id.split(".");
      const key = (KEYS[domain] || [])
        .filter((k) => obj === k || obj.endsWith("_" + k))
        .sort((a, b) => b.length - a.length)[0];
      const slot = domain === "switch" ? `${key}_switch` : key;
      if (key && !found[slot]) found[slot] = id;
    }
    Object.assign(found, this._config.entities || {});
    return Object.keys(found).length ? { ...found, device } : null;
  }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `<style>${STYLE}</style>
      <ha-card>
        <div class="head">
          <ha-icon icon="mdi:treadmill"></ha-icon>
          <div class="name" id="name"></div>
          <button class="who" id="person-btn"><ha-icon icon="mdi:account"></ha-icon><span id="person-name"></span></button>
          <div class="status" id="status" aria-live="polite"><span class="dot"></span><span id="status-text"></span><span class="watts" id="watts"></span></div>
          <button class="pwr" id="power-btn" role="switch" aria-label="Treadmill power"><ha-icon icon="mdi:power"></ha-icon></button>
        </div>
        <div class="warn" id="warn" hidden>No FTMS Treadmill entities found. Set up the FTMS Treadmill integration,
          or set <code>device_id</code> / <code>entities</code> in the card configuration.</div>
        <div class="hero" id="hero">
          ${metric("speed", "Speed", `<div class="bar"><div class="fill" id="speed-fill"></div></div>`)}
          ${metric("incline", "Incline", `<div class="bar"><div class="fill" id="incline-fill"></div></div>`)}
        </div>
        <div class="stats" id="stats">
          ${stat("elapsed_time", "Time")}${stat("distance", "Distance")}${stat("calories", "Calories")}${stat("heart_rate", "Heart rate")}
        </div>
        <div class="actions" id="actions">
          ${action("start", "Start", "mdi:play")}${action("pause", "Pause", "mdi:pause")}
          ${action("stop", "Stop", "mdi:stop")}${action("reset", "Reset workout", "mdi:restore")}
        </div>
      </ha-card>`;
    this._el = (id) => root.getElementById(id);
    for (const k of ["speed", "incline"]) {
      this._el(`${k}-dec`).addEventListener("click", () => this._adjust(k, -1));
      this._el(`${k}-inc`).addEventListener("click", () => this._adjust(k, 1));
    }
    for (const b of KEYS.button) this._el(`${b}-btn`).addEventListener("click", () => this._press(b));
    this._el("power-btn").addEventListener("click", () => this._togglePower());
    this._el("person-btn").addEventListener("click", () => this._hass
      .callService("select", "select_next", { entity_id: this._ents.person, cycle: true })
      .catch((err) => this._notify(err)));
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (!this.shadowRoot) this._build();
    if (!this._ents) this._ents = this._resolve(hass);
    const e = this._ents || {};
    const st = (k) => (e[k] ? hass.states[e[k]] : undefined);
    const $ = this._el;

    $("warn").hidden = !!this._ents;
    for (const id of ["hero", "stats", "actions"]) $(id).hidden = !this._ents;
    if (!this._ents) return;

    const dev = hass.devices?.[e.device];
    $("name").textContent = this._config.name || dev?.name_by_user || dev?.name || "Treadmill";

    const speedState = st("speed");
    const available = !!speedState && !["unavailable", "unknown"].includes(speedState.state);
    const speed = num(speedState), incline = num(st("incline"));
    this._running = available && speed > 0;
    $("status").classList.toggle("running", this._running);
    // Power plug (optional): off, powering off (stop + wait for the deck), connecting.
    const pw = st("power_switch"), pa = pw?.attributes || {};
    const plugOn = pw?.state === "on", shutting = !!pa.shutting_down;
    const watts = num(pa.power_sensor ? hass.states[pa.power_sensor] : undefined);
    $("status-text").textContent = shutting ? "Powering off…"
      : pw && pw.state === "off" ? "Off"
      : !available ? (plugOn ? "Connecting…" : "Disconnected")
      : this._running ? "Running" : "Stopped";
    $("watts").textContent = plugOn && watts != null ? `· ${Math.round(watts)} W` : "";
    const pbtn = $("power-btn");
    pbtn.hidden = !pw;
    pbtn.disabled = !pw || ["unavailable", "unknown"].includes(pw.state) || shutting;
    pbtn.classList.toggle("on", plugOn);
    pbtn.classList.toggle("busy", shutting);
    pbtn.setAttribute("aria-checked", String(plugOn));
    pbtn.title = shutting ? "Powering off: waiting for the belt and deck to stop"
      : plugOn ? "Power off (stops the belt first)" : "Power on";

    // Who is walking: workouts are recorded for this person. Tap for the next one.
    const ps = st("person"), who = ps && !["unknown", "unavailable"].includes(ps.state) ? ps.state : "Who?";
    $("person-btn").hidden = !ps || (ps.attributes.options || []).length < 2;
    $("person-name").textContent = who;
    $("person-btn").querySelector("ha-icon").style.color = personColor(hass, personNames(hass).indexOf(who));
    $("person-btn").setAttribute("aria-label", `Workout recorded for ${who}. Switch person`);

    // Speed and incline: live value, gauge, pending target.
    const speedNum = st("target_speed"), inclineNum = st("target_incline");
    $("speed-num").textContent = fmt(speed, 1);
    $("speed-unit").textContent = speedNum?.attributes.unit_of_measurement || speedState?.attributes.unit_of_measurement || "";
    const fill = (v, n, dflt) => `${Math.min(100, Math.max(0, ((v || 0) / (parseFloat(n?.attributes.max) || dflt)) * 100))}%`;
    $("speed-fill").style.width = fill(speed, speedNum, 10);
    $("incline-fill").style.width = fill(incline, inclineNum, 15);
    $("incline-num").textContent = incline == null ? "–" : String(+incline.toFixed(1));
    $("incline-unit").textContent = "%";
    this._live = { speed, incline };
    for (const k of ["speed", "incline"]) {
      const n = k === "speed" ? speedNum : inclineNum;
      const p = this._pending[k];
      if (p && Math.abs((this._live[k] ?? NaN) - p.value) < (parseFloat(n?.attributes.step) || 0.1) / 2 && p.sent) {
        delete this._pending[k];
      }
      $(`${k}-target`).textContent = this._pending[k]
        ? `→ ${this._pending[k].value} ${k === "speed" ? $("speed-unit").textContent : "%"}`
        : "";
      const can = this._running && !!n;
      for (const d of ["dec", "inc"]) {
        $(`${k}-${d}`).disabled = !can;
        $(`${k}-${d}`).title = n && !this._running ? "Start the belt first" : "";
      }
    }

    // Workout stats.
    $("elapsed_time-v").textContent = fmtTime(num(st("elapsed_time")));
    const [dv, du] = fmtDistance(st("distance"));
    $("distance-v").textContent = dv;
    $("distance-u").textContent = du;
    const kcal = num(st("calories"));
    $("calories-v").textContent = kcal == null ? "–" : String(Math.round(kcal));
    $("calories-u").textContent = "kcal";
    const hr = num(st("heart_rate"));
    $("heart_rate-v").textContent = hr ? String(Math.round(hr)) : "–";
    $("heart_rate-u").textContent = hr ? "bpm" : "";
    for (const k of ["elapsed_time", "distance", "calories", "heart_rate"]) $(`${k}-stat`).hidden = !e[k];

    // Buttons.
    for (const b of KEYS.button) {
      const btn = $(`${b}-btn`);
      btn.hidden = !e[b];
      btn.disabled = !available || (b === "start" && this._running) || (b === "pause" && !this._running);
    }
  }

  _adjust(k, dir) {
    const n = this._hass.states[this._ents[`target_${k}`]];
    if (!n || !this._running) return;
    const step = parseFloat(n.attributes.step) || (k === "speed" ? 0.1 : 1);
    const min = parseFloat(n.attributes.min), max = parseFloat(n.attributes.max);
    const base = this._pending[k]?.value ?? this._live[k] ?? num(n) ?? min;
    let next = Math.round((base + dir * step) / step) * step;
    next = +Math.min(max, Math.max(min, next)).toFixed(decimals(step));
    this._pending[k] = { value: next, sent: false };
    clearTimeout(this._timers[k]);
    this._timers[k] = setTimeout(() => this._send(k), SEND_DELAY);
    this.hass = this._hass;
  }

  async _send(k) {
    const p = this._pending[k];
    if (!p) return;
    try {
      await this._hass.callService("number", "set_value", { entity_id: this._ents[`target_${k}`], value: p.value });
      p.sent = true;
      this._timers[k] = setTimeout(() => {
        if (this._pending[k] === p) { delete this._pending[k]; this.hass = this._hass; }
      }, PENDING_TTL);
    } catch (err) {
      delete this._pending[k];
      this._notify(err);
    }
    this.hass = this._hass;
  }

  async _press(b) {
    const btn = this._el(`${b}-btn`);
    btn.classList.add("busy");
    try {
      await this._hass.callService("button", "press", { entity_id: this._ents[b] });
    } catch (err) {
      this._notify(err);
    } finally {
      btn.classList.remove("busy");
    }
  }

  async _togglePower() {
    const pw = this._hass.states[this._ents.power_switch];
    if (!pw) return;
    try {
      await this._hass.callService("switch", pw.state === "on" ? "turn_off" : "turn_on", { entity_id: pw.entity_id });
    } catch (err) {
      this._notify(err);
    }
  }

  _notify(err) {
    this.dispatchEvent(new CustomEvent("hass-notification", {
      detail: { message: err?.message || String(err) }, bubbles: true, composed: true,
    }));
  }
}

customElements.define("ftms-treadmill-card", FtmsTreadmillCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "ftms-treadmill-card",
  name: "FTMS Treadmill",
  description: "Live speed, incline and workout stats with treadmill and power controls.",
  preview: false,
  documentationURL: "https://github.com/path51/ha-ftms-treadmill",
});

// ---------------------------------------------------------------------------
// Workout history card: `type: custom:ftms-treadmill-history-card`.
// Workouts are recorded by the integration; this card reads them over the websocket API
// and refetches whenever the treadmill's Workouts sensor changes.

const PERIODS = {
  week: { label: "Week", days: 7 },
  month: { label: "Month", days: 30 },
  year: { label: "Year", months: 12 },
};
const MAX_ROWS = 5;

const HISTORY_STYLE = `
  :host { display: block; }
  [hidden] { display: none !important; }
  ha-card { padding: 16px; display: flex; flex-direction: column; gap: 16px; }
  .head { display: flex; align-items: center; gap: 10px; }
  .head > ha-icon { color: var(--primary-color); }
  .name { flex: 1; font-size: 1.15em; font-weight: 500; }
  button { font: inherit; color: inherit; border: none; background: none; cursor: pointer; padding: 0; }
  button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .seg { display: flex; padding: 3px; border-radius: 999px; background: var(--secondary-background-color); }
  .seg button { padding: 4px 12px; border-radius: 999px; font-size: .85em; color: var(--secondary-text-color); }
  .seg button[aria-pressed="true"] { background: var(--card-background-color); color: var(--primary-text-color);
    font-weight: 500; box-shadow: 0 1px 2px rgba(0,0,0,.15); }
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(72px, 1fr)); gap: 8px; }
  .tile { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 10px 6px;
    border-radius: 14px; background: var(--secondary-background-color); border: 2px solid transparent; }
  .tile[aria-pressed="true"] { border-color: var(--primary-color); }
  .tv { font-size: 1.3em; font-weight: 500; font-variant-numeric: tabular-nums; }
  .tu { font-size: .7em; margin-left: 2px; color: var(--secondary-text-color); }
  .tl { font-size: .75em; color: var(--secondary-text-color); }
  .chart { display: flex; align-items: flex-end; gap: 3px; height: 96px; }
  .col { flex: 1; height: 100%; display: flex; align-items: flex-end; }
  .stack { width: 100%; display: flex; flex-direction: column-reverse; gap: 2px; border-radius: 4px 4px 0 0;
    overflow: hidden; transition: height .4s; }
  .stack.zero { height: 2px !important; border-radius: 0; background: var(--divider-color); }
  .seg-bar { min-height: 2px; }
  .axis { display: flex; gap: 3px; margin-top: 4px; font-size: .7em; color: var(--secondary-text-color); }
  .axis span { flex: 1; text-align: center; white-space: nowrap; overflow: visible; }
  .list { display: flex; flex-direction: column; }
  .row { display: grid; grid-template-columns: 1fr auto; gap: 2px 12px; padding: 10px 0;
    border-top: 1px solid var(--divider-color); }
  .when { font-weight: 500; }
  .main { text-align: right; font-weight: 500; font-variant-numeric: tabular-nums; }
  .sub { font-size: .85em; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
  .sub.r { text-align: right; }
  .note { padding-top: 8px; border-top: 1px solid var(--divider-color); font-size: .75em; color: var(--secondary-text-color); }
  .empty { padding: 16px 0 4px; text-align: center; color: var(--secondary-text-color); }
  .warn { color: var(--error-color, #db4437); }
  .people { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .people button { padding: 4px 12px; border-radius: 999px; font-size: .85em; border: 1px solid var(--divider-color); }
  .people button { display: flex; align-items: center; gap: 6px; }
  .people button[aria-pressed="true"] { border-color: var(--primary-text-color); font-weight: 500;
    background: var(--secondary-background-color); }
  .sw { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .tag { display: inline-flex; align-items: center; gap: 5px; padding: 0 8px; margin-left: 6px; border-radius: 999px; font-size: .8em; font-weight: 400;
    background: var(--secondary-background-color); color: var(--secondary-text-color); }
`;

const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
const monthKey = (d) => `${d.getFullYear()}-${d.getMonth()}`;

class FtmsTreadmillHistoryCard extends HTMLElement {
  static getStubConfig() { return {}; }

  setConfig(config) {
    this._config = config || {};
    this._period = PERIODS[this._config.period] ? this._config.period : "week";
    this._metric = "distance";
    this._who = this._config.person || "all";
    this._ents = undefined;
    this._fetched = undefined;
    if (this._hass) this.hass = this._hass;
  }

  getCardSize() { return 7; }
  getGridOptions() { return { columns: 12, min_columns: 6, rows: "auto" }; }

  _resolve(hass) {
    let device = this._config.device_id, counter;
    for (const [id, e] of Object.entries(hass.entities || {})) {
      if (e.platform !== PLATFORM || (device && e.device_id !== device)) continue;
      device = e.device_id;
      if (id.startsWith("sensor.") && id.endsWith("_workouts")) counter = id;
    }
    return device ? { device, counter } : null;
  }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    const seg = Object.entries(PERIODS).map(([k, p]) => `<button data-p="${k}">${p.label}</button>`).join("");
    const tile = (k, label) => `<button class="tile" data-m="${k}" id="t-${k}">
      <span class="tv"><span id="${k}-v">–</span><span class="tu" id="${k}-u"></span></span><span class="tl">${label}</span></button>`;
    root.innerHTML = `<style>${HISTORY_STYLE}</style>
      <ha-card>
        <div class="head">
          <ha-icon icon="mdi:history"></ha-icon>
          <div class="name" id="name"></div>
          <div class="seg" role="group" aria-label="Period">${seg}</div>
        </div>
        <div class="warn" id="warn" hidden></div>
        <div id="body">
          <div class="people" id="people" role="group" aria-label="Person"></div>
          <div class="tiles" role="group" aria-label="Chart metric">
            ${tile("count", "Workouts")}${tile("duration", "Time")}${tile("distance", "Distance")}${tile("calories", "Calories")}
          </div>
          <div style="margin-top:16px">
            <div class="chart" id="chart" role="img"></div>
            <div class="axis" id="axis" aria-hidden="true"></div>
          </div>
          <div class="list" id="list" style="margin-top:12px"></div>
        </div>
      </ha-card>`;
    this._el = (id) => root.getElementById(id);
    root.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
      this._period = b.dataset.p; this._render();
    }));
    root.querySelectorAll("[data-m]").forEach((b) => b.addEventListener("click", () => {
      this._metric = b.dataset.m; this._render();
    }));
    this._el("people").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-who]");
      if (b) { this._who = b.dataset.who; this._render(); }
    });
    this._el("list").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-start]");
      if (b) this._reassign(b.dataset.start);
    });
  }

  // Person entity ids, sorted by name; the names of people since removed stay readable.
  _people() {
    const ids = new Set(Object.keys(this._hass.states).filter((id) => id.startsWith("person.")));
    for (const w of this._workouts || []) if (w.person) ids.add(w.person);
    return [...ids].sort((a, b) => this._personName(a).localeCompare(this._personName(b)));
  }

  _personName(id) {
    return id ? this._hass.states[id]?.attributes.friendly_name || id.slice(7) : "Unassigned";
  }

  // Tap a workout's person tag to give it to the next person (fixes a forgotten switch).
  async _reassign(start) {
    const w = this._workouts.find((x) => x.start === start), people = this._people();
    if (!w || !people.length) return;
    const person = people[(people.indexOf(w.person) + 1) % people.length];
    try {
      Object.assign(w, await this._hass.callWS({ type: `${PLATFORM}/workouts/assign`, device_id: this._ents.device, start, person }));
      this._render();
    } catch (err) {
      this.dispatchEvent(new CustomEvent("hass-notification", {
        detail: { message: err?.message || String(err) }, bubbles: true, composed: true }));
    }
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (!this.shadowRoot) this._build();
    if (this._ents === undefined) this._ents = this._resolve(hass);
    const e = this._ents;
    this._el("name").textContent = this._config.name || "Workout history";
    if (!e) return this._warn("No FTMS Treadmill found. Set up the FTMS Treadmill integration, or set device_id in the card configuration.");
    // Refetch when the Workouts sensor changes (a workout was just recorded).
    const marker = e.counter ? hass.states[e.counter]?.state : "static";
    if (marker !== this._fetched) {
      this._fetched = marker;
      hass.callWS({ type: `${PLATFORM}/workouts`, device_id: e.device })
        .then((w) => { this._workouts = w; this._warn(""); this._render(); })
        .catch((err) => this._warn(`Could not load workouts: ${err.message || err.code || err}`));
    }
  }

  _warn(msg) {
    this._el("warn").textContent = msg;
    this._el("warn").hidden = !msg;
    this._el("body").hidden = !!msg;
  }

  _units() {
    const us = this._hass.config?.unit_system?.length === "mi";
    return us ? { dist: "mi", perM: 1 / 1609.344, speed: "mph", perKmh: 1 / 1.609344 }
      : { dist: "km", perM: 1 / 1000, speed: "km/h", perKmh: 1 };
  }

  // Value of one metric over a list of workouts, plus its display text and unit.
  _value(metric, list) {
    const u = this._units();
    const sum = (k) => list.reduce((a, w) => a + (w[k] || 0), 0);
    switch (metric) {
      case "count": return [list.length, String(list.length), ""];
      case "duration": {
        const s = sum("duration");
        return [s, s >= 3600 ? (s / 3600).toFixed(1) : String(Math.round(s / 60)), s >= 3600 ? "h" : "min"];
      }
      case "distance": {
        const v = sum("distance") * u.perM;
        return [v, v.toFixed(v >= 100 ? 0 : 1), u.dist];
      }
      case "calories": { const v = sum("calories"); return [v, String(Math.round(v)), "kcal"]; }
    }
  }

  // Buckets for the chart: one per day (week, month) or month (year), oldest first.
  _buckets() {
    const p = PERIODS[this._period], now = new Date(), out = [];
    if (p.months) {
      for (let i = p.months - 1; i >= 0; i--) {
        const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
        out.push({ key: monthKey(d), date: d, list: [],
          label: d.toLocaleDateString(undefined, { month: "narrow" }),
          title: d.toLocaleDateString(undefined, { month: "long", year: "numeric" }) });
      }
    } else {
      for (let i = p.days - 1; i >= 0; i--) {
        const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - i);
        out.push({ key: dayKey(d), date: d, list: [],
          label: p.days <= 7 ? d.toLocaleDateString(undefined, { weekday: "narrow" })
            : (i % 5 === 0 ? String(d.getDate()) : ""),
          title: d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) });
      }
    }
    return out;
  }

  _render() {
    if (!this._workouts || !this.shadowRoot) return;
    const $ = this._el, u = this._units();
    const buckets = this._buckets(), byKey = new Map(buckets.map((b) => [b.key, b]));
    const keyOf = PERIODS[this._period].months ? monthKey : dayKey;
    // People: chips to filter by, unless the card is pinned to one with `person:`.
    const people = this._people(), pinned = !!this._config.person, multi = people.length > 1;
    const color = (id) => personColor(this._hass, people.indexOf(id));
    const swatch = (id) => `<span class="sw" style="background:${color(id)}"></span>`;
    $("people").hidden = pinned || !multi;
    $("people").innerHTML = [["all", "Everyone"], ...people.map((id) => [id, this._personName(id)]),
      ...(this._workouts.some((w) => !w.person) ? [["none", "Unassigned"]] : [])]
      .map(([id, n]) => `<button data-who="${id}" aria-pressed="${id === this._who}">${id === "all" ? "" : swatch(id === "none" ? null : id)}${n}</button>`).join("");
    const mine = (w) => this._who === "all" || (this._who === "none" ? !w.person : w.person === this._who);
    const inPeriod = [];
    for (const w of this._workouts.filter(mine)) {
      const b = byKey.get(keyOf(new Date(w.start)));
      if (b) { b.list.push(w); inPeriod.push(w); }
    }
    const hasCalories = this._workouts.some((w) => w.calories);
    if (this._metric === "calories" && !hasCalories) this._metric = "distance";

    this.shadowRoot.querySelectorAll("[data-p]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.p === this._period)));
    for (const m of ["count", "duration", "distance", "calories"]) {
      const [, text, unit] = this._value(m, inPeriod);
      $(`${m}-v`).textContent = text;
      $(`${m}-u`).textContent = unit;
      $(`t-${m}`).setAttribute("aria-pressed", String(m === this._metric));
    }
    $("t-calories").hidden = !hasCalories;

    // Chart: one bar segment per person, in the person's color.
    const groups = this._who === "all" ? [...people, null] : [this._who === "none" ? null : this._who];
    const vals = buckets.map((b) => this._value(this._metric, b.list));
    const max = Math.max(...vals.map((v) => v[0]), 0);
    $("chart").innerHTML = buckets.map((b, i) => {
      const [v, text, unit] = vals[i];
      const parts = groups.map((id) => [id, this._value(this._metric, b.list.filter((w) => (w.person || null) === id))])
        .filter(([, pv]) => pv[0] > 0);
      const tip = [`${b.title}: ${text} ${unit}`.trim(),
        ...(groups.length > 1 ? parts.map(([id, pv]) => `${this._personName(id)}: ${pv[1]} ${pv[2]}`.trim()) : [])].join("\n");
      return `<div class="col" title="${tip}"><div class="stack${v ? "" : " zero"}" style="height:${max ? (v / max) * 100 : 0}%">
        ${parts.map(([id, pv]) => `<div class="seg-bar" style="flex:${pv[0]};background:${color(id)}"></div>`).join("")}</div></div>`;
    }).join("");
    const [, total, tunit] = this._value(this._metric, inPeriod);
    $("chart").setAttribute("aria-label", `${PERIODS[this._period].label}: ${total} ${tunit} in total`);
    $("axis").innerHTML = buckets.map((b) => `<span>${b.label}</span>`).join("");

    // Recent workouts in the period, newest first.
    const rows = inPeriod.slice(-(this._config.max_rows ?? MAX_ROWS)).reverse();
    const today = new Date(), yest = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    const when = (d) => {
      const t = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
      if (dayKey(d) === dayKey(today)) return `Today, ${t}`;
      if (dayKey(d) === dayKey(yest)) return `Yesterday, ${t}`;
      return `${d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}, ${t}`;
    };
    $("list").innerHTML = rows.length ? rows.map((w) => {
      // Speed and incline as min / avg / max (older workouts have only avg and max).
      const mam = (lo, avg, hi, f) => [lo, avg, hi].map((v) => (v == null ? "–" : f(v))).join(" / ");
      const sub = [`Speed ${mam(w.min_speed, w.average_speed, w.max_speed, (v) => (v * u.perKmh).toFixed(1))} ${u.speed}`,
        `Incline ${mam(w.min_incline, w.average_incline, w.max_incline, (v) => String(+v.toFixed(1)))} %`].join("<br>");
      const sub2 = [w.calories && `${w.calories} kcal`, w.average_heart_rate && `${w.average_heart_rate} bpm`]
        .filter(Boolean).join(" · ");
      const dist = w.distance != null ? ` · ${(w.distance * u.perM).toFixed(2)} ${u.dist}` : "";
      const tag = !pinned && multi
        ? `<button class="tag" data-start="${w.start}" title="Recorded for ${this._personName(w.person)}. Tap to change">${swatch(w.person || null)}${this._personName(w.person)}</button>`
        : "";
      return `<div class="row"><div class="when">${when(new Date(w.start))}${tag}</div>
        <div class="main">${fmtTime(w.duration)}${dist}</div>
        <div class="sub">${sub}</div><div class="sub r">${sub2}</div></div>`;
    }).join("") + `<div class="note">Speed and incline: min / avg / max</div>` : `<div class="empty">No workouts this ${PERIODS[this._period].label.toLowerCase()}.
      Workouts are recorded when the belt has run for at least 2 minutes.</div>`;
  }
}

customElements.define("ftms-treadmill-history-card", FtmsTreadmillHistoryCard);
window.customCards.push({
  type: "ftms-treadmill-history-card",
  name: "FTMS Treadmill history",
  description: "Workout history: totals and a chart per week, month or year, and recent workouts.",
  preview: false,
  documentationURL: "https://github.com/path51/ha-ftms-treadmill",
});
