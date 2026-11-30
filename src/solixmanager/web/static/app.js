"use strict";

// Everything shown comes from the daemon's API. Device-supplied text is only
// ever placed with textContent, never as HTML.

const state = {
  devices: [],
  selected: null,
  detail: null,
  tab: "overview",
  // What the history page shows: the last so-long, or a fixed from and to.
  period: { span: "6h" },
  // Periods shown before the current one, so that zooming can be undone.
  periodsBefore: [],
  charts: [],
  columns: 1,
  // Whether this browser may change device settings; other computers may not by default.
  canControl: true,
  pending: [],
};

const PALETTE = ["#0b6bcb", "#d9822b", "#1a8a4a", "#a550c8", "#c0352b", "#12a3a3", "#8a7a1a", "#647084"];
const TOTALS = new Set(["power_in", "power_out", "solar_power_in"]);
const $ = (selector) => document.querySelector(selector);

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "class") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value !== false && value !== null) node.setAttribute(name, value);
  }
  for (const child of children) {
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || response.statusText);
  return body;
}

function notice(message) {
  const box = $("#notice");
  box.hidden = !message;
  box.textContent = message || "";
}

// -- formatting -------------------------------------------------------------

function words(text) {
  const lower = String(text).replace(/_/g, " ").toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

function formatValue(value, unit) {
  if (value === null || value === undefined) return "–";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    const text = Number.isInteger(value) ? String(value) : value.toFixed(1);
    return unit ? `${text} ${unit}` : text;
  }
  return /^[A-Z0-9_]+$/.test(value) ? words(value) : value;
}

// A duration as [number, unit] pairs, two at most so its width stays steady.
function durationParts(hours) {
  if (!hours || hours <= 0) return [];
  const minutes = Math.round(hours * 60);
  if (minutes < 60) return [[minutes, "min"]];
  const days = Math.floor(minutes / 1440);
  const rest = minutes - days * 1440;
  const hoursLeft = Math.floor(rest / 60);
  // Past a day, minutes are noise.
  if (days) return [[days, days === 1 ? "day" : "days"], [hoursLeft, "h"]];
  return [[hoursLeft, "h"], [rest % 60, "min"]];
}

// Shown with the units set small, like the other tiles' units.
function durationNode(hours) {
  const parts = durationParts(hours);
  if (parts.length === 0) return document.createTextNode("–");
  const node = el("span", {});
  parts.forEach(([number, unit], index) => {
    if (index) node.append(" ");
    node.append(String(number), " ", el("small", {}, unit));
  });
  return node;
}

function formatAgo(timestamp) {
  if (!timestamp) return "";
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - timestamp));
  if (seconds < 90) return `Updated ${seconds} s ago`;
  if (seconds < 5400) return `Updated ${Math.round(seconds / 60)} min ago`;
  return `Updated ${new Date(timestamp * 1000).toLocaleString()}`;
}

function cssVariable(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// -- devices ----------------------------------------------------------------

function currentDevice() {
  return state.devices.find((device) => device.id === state.selected) || null;
}

async function loadDevices() {
  state.devices = await api("/api/v1/devices");
  const picker = $("#device-picker");
  picker.replaceChildren(
    ...state.devices.map((device) => el("option", { value: device.id }, `${device.name} (${device.id})`)),
  );
  const remembered = localStorage.getItem("solixmanager.device");
  const known = state.devices.some((device) => device.id === state.selected);
  if (!known) {
    const fallback = state.devices.find((device) => device.id === remembered) || state.devices[0];
    state.selected = fallback ? fallback.id : null;
  }
  if (state.selected) picker.value = state.selected;
  picker.hidden = state.devices.length === 0;
}

let selection = 0;

async function selectDevice(id) {
  // Responses can arrive out of order when the user switches quickly; only
  // the most recent selection may set what is on screen.
  const mine = ++selection;
  if (!state.detail || state.detail.id !== id) state.detail = null;
  state.selected = id;
  localStorage.setItem("solixmanager.device", id);
  const detail = await api(`/api/v1/devices/${encodeURIComponent(id)}`);
  if (mine !== selection) return;
  state.detail = detail;
  renderHeader();
  renderTab();
}

function renderHeader() {
  const device = currentDevice();
  const badge = $("#device-state");
  if (!device) {
    badge.hidden = true;
    $("#updated").textContent = "";
    return;
  }
  badge.hidden = false;
  badge.className = `badge ${device.state}`;
  badge.textContent = device.state === "stale" ? "No recent readings" : words(device.state);
  $("#updated").textContent = formatAgo(device.last_update);
  document.body.classList.toggle("stale", device.state !== "connected");
}

// -- overview ---------------------------------------------------------------

function tile(label, value, unit, note, extra) {
  const valueNode = el("div", { class: "value" }, value);
  if (unit) valueNode.append(" ", el("small", {}, unit));
  const node = el("div", { class: "tile" }, el("div", { class: "label" }, label), valueNode);
  if (extra) node.append(extra);
  node.append(el("div", { class: "note" }, note || ""));
  return node;
}

const PORT_STATES = { input: "Input", output: "Output", active: "In use", idle: "Not in use" };

// The drawings live in index.html, one per kind of socket.
function portIcon(kind) {
  const icons = $("#port-icons").content;
  const drawing = icons.querySelector(`[data-kind="${kind}"]`) || icons.querySelector('[data-kind="other"]');
  return el("div", { class: "icon" }, drawing.cloneNode(true));
}

function renderPorts(ports) {
  $("#ports-section").hidden = ports.length === 0;
  $("#ports").replaceChildren(
    ...ports.map((port) => {
      const idle = port.direction === "idle";
      const value = el("div", { class: "value" }, idle || port.power === null ? "--" : Math.round(port.power));
      if (!idle && port.power !== null) value.append(" ", el("small", {}, "W"));
      return el("div", { class: `port ${port.direction}`, title: PORT_STATES[port.direction] || "" },
        portIcon(port.kind),
        el("div", { class: "label" }, port.label),
        value,
        el("div", { class: "note" }, idle ? "" : PORT_STATES[port.direction] || ""));
    }),
  );
}

function renderOverview() {
  const device = currentDevice();
  if (!device || !state.detail) return;
  const t = device.telemetry;
  const metrics = new Map(state.detail.metrics.map((metric) => [metric.key, metric]));
  const tiles = [];
  const has = (key) => t[key] !== undefined && t[key] !== null;

  if (has("battery_percentage")) {
    const bar = el("div", { class: `bar${t.battery_percentage < 20 ? " low" : ""}` }, el("div", {}));
    bar.firstChild.style.width = `${Math.max(0, Math.min(100, t.battery_percentage))}%`;
    const status = has("charging_status") ? words(t.charging_status) : "";
    tiles.push(tile("Battery", t.battery_percentage, "%", status, bar));
  }
  if (has("power_in")) {
    const solar = has("solar_power_in") && t.solar_power_in > 0 ? `${t.solar_power_in} W from solar` : "";
    tiles.push(tile("Total input", t.power_in, "W", solar));
  }
  if (has("power_out")) tiles.push(tile("Total output", t.power_out, "W"));
  if (has("time_remaining")) {
    const charging = t.charging_status === "CHARGING";
    const label = charging ? "Time until full" : "Time remaining";
    tiles.push(tile(label, durationNode(t.time_remaining), "", ""));
  }
  if (has("temperature")) {
    const unit = (metrics.get("temperature") || {}).unit || "";
    tiles.push(tile("Temperature", t.temperature, unit));
  }
  $("#tiles").replaceChildren(...tiles);
  renderPorts(device.ports || []);

  const rows = [];
  for (const key of Object.keys(t)) {
    const metric = metrics.get(key) || { label: words(key), unit: "", kind: "state" };
    if (metric.kind === "info") continue;
    rows.push(
      el("tr", {},
        el("th", { scope: "row" }, metric.label),
        el("td", { class: typeof t[key] === "number" ? "number" : "" }, formatValue(t[key], metric.unit))),
    );
  }
  $("#readings tbody").replaceChildren(...rows);
}

// -- history ----------------------------------------------------------------

function destroyCharts() {
  for (const chart of state.charts) chart.destroy();
  state.charts = [];
}

function chartGroups() {
  const titles = { W: "Power", "%": "Battery", "°C": "Temperature", h: "Time remaining", Wh: "Capacity" };
  const groups = new Map();
  for (const metric of state.detail ? state.detail.metrics : []) {
    if (metric.kind !== "gauge") continue;
    const unit = metric.unit || "";
    // Per-port power would bury the totals if drawn on the same chart.
    const perPort = unit === "W" && !TOTALS.has(metric.key);
    // Battery health sits near 100% for years; next to the charge level it
    // would flatten the reading people actually watch.
    const health = metric.key === "battery_health";
    const name = health ? "health" : perPort ? "ports" : unit;
    const title = health ? "Battery health" : perPort ? "Power by port" : titles[unit] || "Other readings";
    if (!groups.has(name)) groups.set(name, { name, title, unit, metrics: [] });
    groups.get(name).metrics.push(metric);
  }
  const order = ["%", "W", "ports", "°C", "h"];
  const rank = (group) => {
    if (group.name === "health") return order.length + 1; // last: it rarely changes
    return order.includes(group.name) ? order.indexOf(group.name) : order.length;
  };
  return [...groups.values()].filter((group) => group.unit !== "Wh").sort((a, b) => rank(a) - rank(b));
}

function align(seriesByKey, keys) {
  const times = new Set();
  for (const key of keys) for (const point of seriesByKey[key] || []) times.add(point[0]);
  const xs = [...times].sort((a, b) => a - b);
  const index = new Map(xs.map((time, position) => [time, position]));
  const columns = keys.map((key) => {
    const column = new Array(xs.length).fill(null);
    for (const point of seriesByKey[key] || []) column[index.get(point[0])] = point[1];
    return column;
  });
  return [xs, ...columns];
}

// A box that follows the pointer over a graph and lists every line's value
// at that moment. uPlot has no tooltip of its own; this hangs one on its hooks.
function tooltipPlugin(unit) {
  let tip;
  let inside = false;
  let measured = null;
  const format = (value) =>
    value === null || value === undefined ? "–" : `${Math.round(value * 10) / 10}${unit ? ` ${unit}` : ""}`;

  function update(u) {
    const { left, top, idx } = u.cursor;
    // The crosshair is shared between graphs; the box shows only on the one under the pointer.
    if (!inside || idx === null || idx === undefined || left < 0) {
      tip.hidden = true;
      return;
    }
    if (measured !== u.data) {
      // Size the value column for the longest value on this graph, once, so
      // the box keeps one width as the pointer moves instead of jumping.
      measured = u.data;
      let longest = 1;
      for (const column of u.data.slice(1)) {
        for (const value of column) longest = Math.max(longest, format(value).length);
      }
      tip.style.setProperty("--value-width", `${longest}ch`);
    }
    const when = new Date(u.data[0][idx] * 1000).toLocaleString([], {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    });
    const rows = [];
    u.series.forEach((series, position) => {
      if (position === 0 || !series.show) return;
      const swatch = el("span", { class: "swatch" });
      swatch.style.background = series._stroke || series.stroke;
      rows.push(el("div", { class: "row" }, swatch, el("span", { class: "name" }, series.label),
        el("span", { class: "number" }, format(u.data[position][idx]))));
    });
    tip.replaceChildren(el("div", { class: "when" }, when), ...rows);
    tip.hidden = false;
    // Keep the box inside the plot: flip to the pointer's other side past the middle.
    const gap = 14;
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const x = left > u.over.clientWidth / 2 ? left - gap - width : left + gap;
    const y = Math.max(0, Math.min(top - height / 2, u.over.clientHeight - height));
    tip.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
  }

  return {
    hooks: {
      init: (u) => {
        tip = el("div", { class: "chart-tip", hidden: "" });
        u.over.append(tip);
        u.over.addEventListener("mouseenter", () => { inside = true; });
        u.over.addEventListener("mouseleave", () => { inside = false; tip.hidden = true; });
      },
      setCursor: update,
    },
  };
}

// The table under a graph: each line's latest value, then its lowest, average
// and highest over the period shown. Clicking a row hides or shows its line.
function statsTable(chart, metrics, series, unit) {
  const format = (value) =>
    value === null ? "–" : `${Math.round(value * 10) / 10}${unit ? ` ${unit}` : ""}`;
  const rows = metrics.map((metric, position) => {
    // Each point is [time, average, minimum, maximum] for its bucket.
    const points = (series[metric.key] || []).filter((point) => point[1] !== null);
    const lowest = points.length ? Math.min(...points.map((point) => point[2])) : null;
    const highest = points.length ? Math.max(...points.map((point) => point[3])) : null;
    const average = points.length ? points.reduce((sum, point) => sum + point[1], 0) / points.length : null;
    const last = points.length ? points[points.length - 1][1] : null;
    const swatch = el("span", { class: "swatch" });
    swatch.style.background = PALETTE[position % PALETTE.length];
    const row = el("tr", { title: "Click to hide or show this line" },
      el("th", { scope: "row" }, swatch, metric.label),
      ...[last, lowest, average, highest].map((value) => el("td", { class: "number" }, format(value))));
    row.addEventListener("click", () => {
      const shown = !chart.series[position + 1].show;
      chart.setSeries(position + 1, { show: shown });
      row.classList.toggle("off", !shown);
    });
    return row;
  });
  return el("table", { class: "chart-stats" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), ...["Last", "Min", "Average", "Max"].map((name) => el("th", { class: "number" }, name)))),
    el("tbody", {}, ...rows));
}

// -- the period shown ---------------------------------------------------------

const SPAN_UNITS = { m: ["minute", 60], h: ["hour", 3600], d: ["day", 86400], w: ["week", 604800] };

function parseSpan(text) {
  const match = /^(\d+(?:\.\d+)?)\s*([mhdw])$/.exec(text.trim().toLowerCase());
  if (!match || Number(match[1]) <= 0) return null;
  return { span: `${match[1]}${match[2]}`, seconds: Number(match[1]) * SPAN_UNITS[match[2]][1] };
}

function periodLabel(period) {
  if (period.span) {
    const [, count, unit] = /^([\d.]+)([mhdw])$/.exec(period.span);
    return `Last ${count} ${SPAN_UNITS[unit][0]}${Number(count) === 1 ? "" : "s"}`;
  }
  const format = (seconds) =>
    new Date(seconds * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return `${format(period.start)} – ${format(period.end)}`;
}

// A time as the text a date-and-time field wants, in local time.
function fieldTime(seconds) {
  const date = new Date(seconds * 1000);
  const pad = (number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function showPeriodPanel(open) {
  $("#period-panel").hidden = !open;
  $("#period-button").setAttribute("aria-expanded", String(open));
  if (!open) return;
  $("#period-error").textContent = "";
  const period = state.period;
  const end = period.span ? Date.now() / 1000 : period.end;
  const start = period.span ? end - parseSpan(period.span).seconds : period.start;
  $("#period-from").value = fieldTime(start);
  $("#period-to").value = fieldTime(end);
  $("#period-span").value = period.span || "";
  for (const button of document.querySelectorAll("#period-panel [data-span]")) {
    button.setAttribute("aria-pressed", String(button.dataset.span === period.span));
  }
}

function setPeriod(period, remember = true) {
  if (remember) state.periodsBefore.push(state.period);
  state.period = period;
  // Only "the last so-long" is worth keeping for next time; a fixed stretch goes stale.
  if (period.span) localStorage.setItem("solixmanager.period", period.span);
  $("#period-button").textContent = periodLabel(period);
  $("#period-back").hidden = state.periodsBefore.length === 0;
  showPeriodPanel(false);
  renderHistory();
}

// Zooms to the stretch of time dragged across on a graph.
function zoomPlugin() {
  return {
    hooks: {
      setSelect: (u) => {
        const { left, width } = u.select;
        if (width < 5) return;
        const start = Math.floor(u.posToVal(left, "x"));
        const end = Math.ceil(u.posToVal(left + width, "x"));
        u.setSelect({ left: 0, width: 0, top: 0, height: 0 }, false);
        // The selection is mirrored onto every graph; act on it once.
        const current = state.period;
        if (end - start < 60 || (current.start === start && current.end === end)) return;
        setPeriod({ start, end });
      },
    },
  };
}

let historyRender = 0;

async function renderHistory() {
  const mine = ++historyRender;
  destroyCharts();
  const container = $("#charts");
  container.replaceChildren();
  const id = state.selected;
  if (!id || !state.detail) return;
  const groups = chartGroups();
  const keys = groups.flatMap((group) => group.metrics.map((metric) => metric.key));
  if (keys.length === 0) {
    container.append(el("p", { class: "muted" }, "This device reports no numeric readings."));
    return;
  }
  const base = `/api/v1/devices/${encodeURIComponent(id)}`;
  const period = state.period;
  const query = period.span
    ? `range=${encodeURIComponent(period.span)}`
    : `start=${period.start}&end=${period.end}`;
  let history, summary;
  try {
    [history, summary] = await Promise.all([
      api(`${base}/history?metrics=${encodeURIComponent(keys.join(","))}&${query}`),
      api(`${base}/summary?${query}`),
    ]);
  } catch (error) {
    notice(`Could not load history: ${error.message}`);
    return;
  }
  // A newer request (another period, device or tab) owns the charts now.
  if (mine !== historyRender || id !== state.selected || state.tab !== "history") return;
  notice("");
  $("#summary").textContent =
    `Energy in ${summary.energy_in_wh} Wh · out ${summary.energy_out_wh} Wh` +
    (summary.solar_energy_wh ? ` · solar ${summary.solar_energy_wh} Wh` : "");

  const axis = { stroke: cssVariable("--muted"), grid: { stroke: cssVariable("--grid") }, ticks: { stroke: cssVariable("--grid") } };
  for (const group of groups) {
    const groupKeys = group.metrics.map((metric) => metric.key);
    const data = align(history.series, groupKeys);
    const holder = el("div", {});
    const box = el("div", { class: "chart" }, el("h3", {}, group.unit ? `${group.title} (${group.unit})` : group.title), holder);
    container.append(box);
    if (data[0].length === 0) {
      holder.append(el("div", { class: "empty" }, "No data in this period."));
      continue;
    }
    const options = {
      width: Math.max(200, holder.clientWidth),
      height: 220,
      // One time marker across every graph, so a moment can be read down the
      // page. There is no horizontal line: a height means nothing on another
      // graph's scale, and the box beside the pointer gives the values.
      // Dragging marks a stretch of time; zoomPlugin then loads that stretch
      // afresh, at finer detail, instead of stretching the points already here.
      cursor: {
        y: false,
        sync: { key: "history", scales: ["x", null] },
        drag: { x: true, y: false, setScale: false },
      },
      plugins: [tooltipPlugin(group.unit), zoomPlugin()],
      // Values at the pointer are in the box beside it; the table below has the period's figures.
      legend: { show: false },
      scales: {
        x: { time: true, range: [history.start, history.end] },
        // A percentage gets a fixed scale. Left to itself the graph picks a
        // range from the data, which can run to 150%. The top is 110, not
        // 100, so a full battery is not drawn on the very edge.
        ...(group.unit === "%" ? { y: { range: [0, 110] } } : {}),
      },
      axes: [axis, { ...axis, size: 50 }],
      series: [
        {},
        ...group.metrics.map((metric, position) => ({
          label: metric.label,
          stroke: PALETTE[position % PALETTE.length],
          width: 1.5,
          spanGaps: false,
        })),
      ],
    };
    const chart = new uPlot(options, data, holder);
    state.charts.push(chart);
    box.append(statsTable(chart, group.metrics, history.series, group.unit));
  }
}

// -- settings ---------------------------------------------------------------

function renderSettings() {
  const detail = state.detail;
  if (!detail) return;
  const device = currentDevice();
  const connected = device && device.state === "connected";
  const container = $("#controls");
  container.replaceChildren();
  if (detail.controls.length === 0) {
    const reason = detail.described
      ? "This model has no settings that can be changed here."
      : `SolixManager does not have a settings description for the ${detail.model} yet, so it is read-only.`;
    container.append(el("p", { class: "muted" }, reason));
  }
  if (detail.controls.length > 0 && !state.canControl) {
    container.append(el("p", { class: "muted" },
      "Settings cannot be changed from this computer. That can be turned on under Network access " +
      "on the System page, on the computer that runs SolixManager."));
  }
  if (detail.controls.length > 0 && !connected) {
    container.append(el("p", { class: "muted" }, "Settings can be changed once the device is connected."));
  }
  for (const control of detail.controls) {
    const error = el("div", { class: "error" });
    const buttons = el("div", { class: "segmented", role: "group", "aria-label": control.label });
    for (const option of control.options) {
      buttons.append(
        el("button", {
          "aria-pressed": String(option === control.value),
          disabled: connected && state.canControl ? false : "",
          onclick: async (event) => {
            error.textContent = "";
            if (detail.id !== state.selected || state.detail !== detail) return;
            event.target.disabled = true;
            try {
              await api(`/api/v1/devices/${encodeURIComponent(detail.id)}/controls/${control.name}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ value: option }),
              });
              // The device accepted it. Show that now; its next reading
              // confirms it, or puts the old choice back if it did not take.
              control.value = option;
              renderSettings();
            } catch (failure) {
              error.textContent = failure.message;
              event.target.disabled = false;
            }
          },
        }, optionLabel(option)),
      );
    }
    container.append(el("div", { class: "control" }, el("span", { class: "name" }, control.label), buttons, error));
  }

  const telemetry = detail.telemetry;
  const info = [
    ["Name", detail.name],
    ["Model", detail.model],
    ["Identifier", detail.id],
    ["Serial number", detail.serial],
    ["Firmware", telemetry.software_version],
  ].filter(([, value]) => value !== undefined && value !== null);
  $("#device-info tbody").replaceChildren(
    ...info.map(([label, value]) => el("tr", {}, el("th", { scope: "row" }, label), el("td", {}, value))),
  );
}

function optionLabel(option) {
  const seconds = /^S(\d+)$/.exec(option);
  if (seconds) {
    const value = Number(seconds[1]);
    return value < 60 ? `${value} s` : `${value / 60} min`;
  }
  const minutes = /^M(\d+)$/.exec(option);
  if (minutes) {
    const value = Number(minutes[1]);
    return value < 60 ? `${value} min` : `${value / 60} h`;
  }
  return words(option);
}

// -- events and system ------------------------------------------------------

async function renderEvents() {
  let events;
  try {
    events = await api("/api/v1/events?limit=200");
  } catch (error) {
    notice(`Could not load events: ${error.message}`);
    return;
  }
  const describe = (event) => {
    if (event.kind === "connection") return ["Connection", words(event.new)];
    if (event.kind === "command") return ["Setting changed here", `${words(event.key)} → ${optionLabel(event.new)}`];
    if (event.kind === "state") return ["State change", `${words(event.key)}: ${formatValue(event.old)} → ${formatValue(event.new)}`];
    return [words(event.kind), [event.key, event.new].filter(Boolean).join(" ")];
  };
  const rows = events.map((event) => {
    const [kind, detail] = describe(event);
    return el("tr", {},
      el("td", { class: "number" }, new Date(event.ts * 1000).toLocaleString()),
      el("td", {}, event.device || "–"),
      el("td", {}, kind),
      el("td", {}, detail));
  });
  if (rows.length === 0) rows.push(el("tr", {}, el("td", { colspan: "4", class: "muted" }, "Nothing has happened yet.")));
  $("#event-log tbody").replaceChildren(...rows);
}

async function renderSystem() {
  let status;
  try {
    status = await api("/api/v1/status");
  } catch (error) {
    notice(`Could not load status: ${error.message}`);
    return;
  }
  const hours = Math.floor(status.uptime / 3600);
  const minutes = Math.floor((status.uptime % 3600) / 60);
  const rows = [
    ["Version", status.version],
    ["Running for", `${hours} h ${minutes} min`],
    ["Bluetooth", status.bluetooth ? "On" : "Off"],
    ["Simulated devices", status.simulated_devices],
    ["Devices found but not yet identified", status.pending_devices],
    ["Database", status.database],
    ["Raw samples stored", status.rows.samples_raw.toLocaleString()],
    ["One-minute averages stored", status.rows.rollup_1m.toLocaleString()],
    ["One-hour averages stored", status.rows.rollup_1h.toLocaleString()],
    ["Events stored", status.rows.events.toLocaleString()],
  ];
  $("#system-info tbody").replaceChildren(
    ...rows.map(([label, value]) => el("tr", {}, el("th", { scope: "row" }, label), el("td", {}, value))),
  );
  renderNetwork(status.network, status.client);
}

// Who may connect: this computer only, or the local network as well.
function renderNetwork(network, client) {
  const box = $("#network");
  const error = el("div", { class: "error" });
  const local = !client.remote;

  async function change(body) {
    error.textContent = "";
    try {
      await api("/api/v1/system/network", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch (failure) {
      error.textContent = failure.message;
      return;
    }
    // Switching access restarts the listener, which can take a few seconds
    // while open connections close. Keep asking until it answers again.
    box.classList.add("busy");
    for (let attempt = 0; attempt < 20; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 600));
      try {
        await api("/api/v1/system/network");
        break;
      } catch (failure) {
        // Not back yet.
      }
    }
    box.classList.remove("busy");
    notice("");
    renderSystem();
  }

  const choice = (label, pressed, body, enabled) =>
    el("button", { "aria-pressed": String(pressed), disabled: enabled ? false : "", onclick: () => change(body) }, label);
  const switchable = local && !network.locked;
  const access = el("div", { class: "control" },
    el("div", { class: "name" }, "Who can connect"),
    el("div", { class: "segmented", role: "group", "aria-label": "Who can connect" },
      choice("This computer only", !network.enabled, { enabled: false }, switchable),
      choice("Local network", network.enabled, { enabled: true }, switchable)));
  const parts = [access];

  if (network.enabled) {
    parts.push(el("div", { class: "control" },
      el("div", { class: "name" }, "Other computers may"),
      el("div", { class: "segmented", role: "group", "aria-label": "What other computers may do" },
        choice("View only", !network.remote_control, { remote_control: false }, local),
        choice("View and change settings", network.remote_control, { remote_control: true }, local))));
    const addresses = el("p", {}, "Reach it from another computer at ");
    network.addresses.forEach((address, index) => {
      if (index) addresses.append(" or ");
      addresses.append(el("code", {}, address));
    });
    parts.push(addresses);
    parts.push(el("p", { class: "muted" },
      "Anyone on this network can open these addresses" +
      (network.token_required ? " if they have the token" : "") +
      ". Traffic is not encrypted: use this on a network you trust, and never expose it to the internet."));
  } else {
    parts.push(el("p", { class: "muted" },
      "Only programs on this computer can reach SolixManager. Choose Local network to open the dashboard, " +
      "API, metrics and MCP endpoint to other computers on your network."));
  }
  if (network.locked) {
    parts.push(el("p", { class: "muted" },
      "The configuration file sets the address to listen on, so this cannot be switched here."));
  } else if (!local) {
    parts.push(el("p", { class: "muted" },
      "These choices can only be changed on the computer that runs SolixManager."));
  }
  parts.push(error);
  box.replaceChildren(...parts);
}

// -- power stations waiting for approval --------------------------------------

function pendingText(entry) {
  if (entry.phase === "press_button") {
    return [
      `${entry.name} is waiting for approval`,
      "Press the Bluetooth (IoT) button on the power station once now. This is only needed the first time this computer connects.",
    ];
  }
  if (entry.phase === "waiting_to_retry") {
    return [
      `${entry.name} has not been approved yet`,
      `SolixManager will ask again in ${entry.retry_in} s. Pressing the button on the power station also starts a new attempt.`,
    ];
  }
  return [`${entry.name} found`, "Connecting…"];
}

async function loadPending() {
  let pending;
  try {
    pending = await api("/api/v1/pending");
  } catch (error) {
    return;
  }
  state.pending = pending;
  const box = $("#attention");
  box.hidden = pending.length === 0;
  box.replaceChildren(
    ...pending.map((entry) => {
      const [title, detail] = pendingText(entry);
      const row = el("div", { class: `attention${entry.phase === "press_button" ? " press" : ""}`, role: "status" },
        el("div", { class: "text" }, el("strong", {}, title), detail));
      if (entry.phase === "waiting_to_retry") {
        row.append(el("button", {
          onclick: async () => {
            await api("/api/v1/pending/retry", { method: "POST" }).catch(() => {});
            loadPending();
          },
        }, "Try again now"));
      }
      return row;
    }),
  );
  if (pending.length > 0 && state.devices.length === 0) $("#empty").hidden = true;
}

// -- tabs and refresh -------------------------------------------------------

function renderTab() {
  for (const button of document.querySelectorAll("#tabs button")) {
    button.setAttribute("aria-selected", String(button.dataset.tab === state.tab));
  }
  const none = state.devices.length === 0;
  for (const panel of document.querySelectorAll("[data-panel]")) {
    const deviceless = panel.id === "system" || panel.id === "events";
    panel.hidden = panel.id !== state.tab || (none && !deviceless);
  }
  $("#empty").hidden = !none || state.tab === "system" || state.tab === "events";
  if (state.tab !== "history") destroyCharts();
  if (state.tab === "overview") renderOverview();
  else if (state.tab === "history") renderHistory();
  else if (state.tab === "settings") renderSettings();
  else if (state.tab === "events") renderEvents();
  else if (state.tab === "system") renderSystem();
}

async function refresh() {
  try {
    const status = await api("/api/v1/status");
    state.canControl = !status.client || status.client.can_control;
    await loadDevices();
    if (state.selected) await selectDevice(state.selected);
    else {
      renderHeader();
      renderTab();
    }
    notice("");
    await loadPending();
  } catch (error) {
    notice(`Cannot reach SolixManager: ${error.message}`);
  }
}

function connectStream() {
  const stream = new EventSource("/api/v1/stream");
  stream.addEventListener("telemetry", (message) => {
    const event = JSON.parse(message.data);
    const device = state.devices.find((candidate) => candidate.id === event.device);
    if (!device) {
      refresh();
      return;
    }
    device.telemetry = event.telemetry;
    device.ports = event.ports || device.ports;
    device.last_update = event.ts;
    if (state.detail && state.detail.id === event.device) {
      state.detail.telemetry = event.telemetry;
      for (const metric of state.detail.metrics) metric.value = event.telemetry[metric.key];
      // A device can take a few seconds to report a setting it has just been
      // given, so the settings page follows the readings as they arrive.
      let changed = false;
      for (const control of state.detail.controls) {
        const value = (event.controls || {})[control.name];
        if (value !== undefined && value !== control.value) {
          control.value = value;
          changed = true;
        }
      }
      if (changed && state.tab === "settings") renderSettings();
    }
    if (event.device === state.selected) {
      renderHeader();
      if (state.tab === "overview") renderOverview();
    }
  });
  stream.addEventListener("state", () => refresh());
  stream.addEventListener("pending", () => loadPending());
  // Whatever happened while the stream was down was missed, so start from
  // the daemon's current state every time it (re)opens.
  stream.addEventListener("open", () => refresh());
  stream.addEventListener("error", () => notice("Lost contact with SolixManager. Retrying…"));
}

$("#device-picker").addEventListener("change", (event) => selectDevice(event.target.value));
$("#tabs").addEventListener("click", (event) => {
  if (!event.target.dataset.tab) return;
  location.hash = event.target.dataset.tab;
});
function tabFromAddress() {
  const wanted = location.hash.slice(1);
  if (document.querySelector(`#tabs button[data-tab="${CSS.escape(wanted)}"]`)) state.tab = wanted;
}
window.addEventListener("hashchange", () => {
  tabFromAddress();
  renderTab();
});
$("#period-button").addEventListener("click", () => showPeriodPanel($("#period-panel").hidden));
$("#period-back").addEventListener("click", () => {
  if (state.periodsBefore.length) setPeriod(state.periodsBefore.pop(), false);
});
$("#period-panel").addEventListener("click", (event) => {
  if (event.target.dataset.span) setPeriod({ span: event.target.dataset.span });
});
$("#period-relative").addEventListener("submit", (event) => {
  event.preventDefault();
  const parsed = parseSpan($("#period-span").value);
  if (!parsed) {
    $("#period-error").textContent = "Give a number and m, h, d or w, such as 45m or 10d.";
    return;
  }
  setPeriod({ span: parsed.span });
});
$("#period-absolute").addEventListener("submit", (event) => {
  event.preventDefault();
  const start = Math.floor(new Date($("#period-from").value).getTime() / 1000);
  const end = Math.floor(new Date($("#period-to").value).getTime() / 1000);
  if (!(start < end)) {
    $("#period-error").textContent = "The start must be before the end.";
    return;
  }
  setPeriod({ start, end });
});
// Clicking elsewhere, or Escape, closes the panel.
document.addEventListener("click", (event) => {
  if (!$("#period").contains(event.target)) showPeriodPanel(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") showPeriodPanel(false);
});
{
  const remembered = parseSpan(localStorage.getItem("solixmanager.period") || "");
  if (remembered) state.period = { span: remembered.span };
  $("#period-button").textContent = periodLabel(state.period);
}
function resizeCharts() {
  for (const chart of state.charts) chart.setSize({ width: Math.max(200, chart.root.parentElement.clientWidth), height: 220 });
}

// How many graphs sit side by side; remembered between visits.
function setColumns(count) {
  state.columns = [1, 2, 3].includes(count) ? count : 1;
  localStorage.setItem("solixmanager.columns", String(state.columns));
  $("#charts").dataset.columns = String(state.columns);
  for (const button of document.querySelectorAll("#columns button")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.columns) === state.columns));
  }
  resizeCharts();
}
$("#columns").addEventListener("click", (event) => {
  if (event.target.dataset.columns) setColumns(Number(event.target.dataset.columns));
});
setColumns(Number(localStorage.getItem("solixmanager.columns")));
window.addEventListener("resize", resizeCharts);
setInterval(renderHeader, 1000);
setInterval(() => {
  if (state.pending.length > 0) loadPending();
}, 3000);
setInterval(() => {
  // Keep a recent, moving period up to date, unless the user is busy choosing one.
  const period = state.period;
  const recent = period.span && parseSpan(period.span).seconds <= 6 * 3600;
  if (state.tab === "history" && recent && $("#period-panel").hidden) renderHistory();
}, 60000);

tabFromAddress();
refresh();
connectStream();
