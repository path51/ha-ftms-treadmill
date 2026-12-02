// FTMS Treadmill card: live workout stats and controls for the ftms_treadmill integration.
// Served by the integration itself; add it with `type: custom:ftms-treadmill-card`.

const PLATFORM = "ftms_treadmill";
const KEYS = {
  sensor: ["average_speed", "speed", "incline", "distance", "elevation_gain", "calories",
           "heart_rate", "elapsed_time", "remaining_time", "power"],
  number: ["target_speed", "target_incline"],
  button: ["start", "stop", "pause", "reset"],
  switch: ["power"],  // stored as power_switch: "power" is also a sensor
};
const SEND_DELAY = 700;   // ms after the last +/- tap before the value is sent
const PENDING_TTL = 6000; // ms to show a sent target before falling back to the live value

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
