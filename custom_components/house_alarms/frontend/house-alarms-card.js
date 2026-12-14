/* House Alarms card - lists alarms as collapsible rows with Enabled / Skip next in the header. */
const DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DAY1 = ["M", "T", "W", "T", "F", "S", "S"];
const RULE_LABEL = {
  school: "Skip school days off",
  work: "Skip holidays & weekends",
  never: "Never skip",
};
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function fmtTime(t) {
  if (!t) return "";
  let [h, m] = t.split(":").map(Number);
  const ap = h >= 12 ? "PM" : "AM";
  h = h % 12 || 12;
  return `${h}:${String(m).padStart(2, "0")} ${ap}`;
}
function fmtDays(days) {
  const d = [...(days || [])].sort((a, b) => a - b);
  const k = d.join(",");
  if (!d.length) return "No days";
  if (k === "0,1,2,3,4,5,6") return "Every day";
  if (k === "0,1,2,3,4") return "Mon–Fri";
  if (k === "5,6") return "Weekends";
  if (k === "0,1,2,3") return "Mon–Thu";
  if (k === "0,1,2,3,6") return "Sun–Thu";
  return d.map((i) => DAY[i]).join(", ");
}

const OFFSETS = [-60, -45, -30, -20, -15, -10, -5, 0, 5, 10, 15, 20, 30, 45, 60];
const DURATIONS = [0, 1, 2, 5, 10, 15, 20, 30, 45, 60];
const MUSIC_STOP = [0, 5, 10, 15, 20, 30, 45, 60, 90, 120];
const LEVELS = [0, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100];
const lvlLabel = (p) => (p === 0 ? "Off" : `${p}%`);
const offLabel = (m) => (m === 0 ? "At alarm time" : m < 0 ? `${-m} min before` : `${m} min after`);
const durLabel = (m) => (m === 0 ? "Instantly" : `Over ${m} min`);
function isDimmable(st) {
  const m = (st && st.attributes && st.attributes.supported_color_modes) || [];
  return m.some((x) => x !== "onoff");
}
function addMinutes(t, mins) {
  let [h, m] = t.split(":").map(Number);
  let total = (((h * 60 + m + mins) % 1440) + 1440) % 1440;
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

// Same rule as logic.music_command: Apple Music is the only music service.
const MUSIC_SERVICE_SUFFIX = /\s+(?:on|from|using)\s+(?:amazon music(?: unlimited)?|apple music|spotify|pandora|iheart(?:radio)?|tune ?in|youtube music|sirius ?xm|deezer|soundcloud|amazon)\s*$/i;
function musicCommand(request) {
  let t = String(request || "").split(/\s+/).filter(Boolean).join(" ");
  t = t.replace(/^(?:alexa,?\s+)?play\s+/i, "").replace(MUSIC_SERVICE_SUFFIX, "").trim();
  return t ? `play ${t} on Apple Music` : "";
}

class HouseAlarmsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._open = new Set(); // expanded alarm ids
    this._groups = new Set(); // expanded owner groups
    this._collapsed = false;
    this._sig = "";
    this._pending = false;
    this.shadowRoot.addEventListener("click", (e) => this._onClick(e));
    this.shadowRoot.addEventListener("change", (e) => this._onChange(e));
    this.shadowRoot.addEventListener("focusout", () => {
      if (this._pending) setTimeout(() => this._render(true), 50);
    });
  }

  static getStubConfig() {
    return { owners: "house", title: "Whole-home alarms" };
  }

  setConfig(config) {
    this._config = { group_by_owner: undefined, collapsible: false, collapsed: false, ...config };
    this._collapsed = !!this._config.collapsed;
    this._sig = "";
    if (this._hass) this._render(true);
  }

  set hass(hass) {
    this._hass = hass;
    this._render(false);
  }

  getCardSize() {
    return 4;
  }
  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  // ------------------------------------------------------------------ data
  _data() {
    const alarms = [];
    let summary = null;
    for (const st of Object.values(this._hass.states)) {
      const a = st.attributes;
      if (a.house_alarms_summary) summary = { entity_id: st.entity_id, ...a };
      else if (a.house_alarms_id) alarms.push({ entity_id: st.entity_id, next: st.state, ...a });
    }
    alarms.sort((x, y) => (x.time || "").localeCompare(y.time || "") || (x.label || "").localeCompare(y.label || ""));
    return { alarms, summary };
  }

  _owners(summary) {
    const all = (summary && summary.owners) || [{ key: "house", name: "Whole home" }];
    const want = this._config.owners ?? "house";
    if (want === "all") return all;
    if (want === "people") return all.filter((o) => o.key !== "house");
    const keys = Array.isArray(want) ? want : [want];
    return keys.map((k) => all.find((o) => o.key === k) || { key: k, name: k });
  }

  // --------------------------------------------------------------- actions
  _call(service, data, returnResponse = false) {
    return this._hass.callService("house_alarms", service, data, undefined, true, returnResponse);
  }

  async _onClick(e) {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;
    const id = el.dataset.id;
    if (act === "card") {
      this._collapsed = !this._collapsed;
      this._render(true);
    } else if (act === "group") {
      const k = el.dataset.owner;
      this._groups.has(k) ? this._groups.delete(k) : this._groups.add(k);
      this._render(true);
    } else if (act === "expand") {
      this._open.has(id) ? this._open.delete(id) : this._open.add(id);
      this._render(true);
    } else if (act === "day") {
      const a = this._data().alarms.find((x) => x.house_alarms_id === id);
      const d = new Set(a.days || []);
      const n = Number(el.dataset.day);
      d.has(n) ? d.delete(n) : d.add(n);
      this._call("update", { alarm_id: id, days: [...d].sort() });
    } else if (act === "rmlight") {
      const a = this._data().alarms.find((x) => x.house_alarms_id === id);
      const lights = (a.lights || []).filter((l) => l.entity_id !== el.dataset.light);
      this._call("update", { alarm_id: id, lights });
    } else if (act === "add") {
      try {
        const res = await this._call("add", { owner: el.dataset.owner }, true);
        const nid = res && res.response && res.response.alarm_id;
        if (nid) this._open.add(nid);
        this._groups.add(el.dataset.owner);
      } catch (err) {
        /* notifyOnError shows a toast */
      }
    } else if (act === "delete") {
      const a = this._data().alarms.find((x) => x.house_alarms_id === id);
      if (confirm(`Delete the alarm "${a ? a.label : ""}"?`)) {
        this._open.delete(id);
        this._call("delete", { alarm_id: id });
      }
    } else if (act === "test") {
      if (confirm("Play this alarm now?")) this._call("ring", { alarm_id: id, force: true });
    }
  }

  _onChange(e) {
    const el = e.target;
    const field = el.dataset.field;
    const id = el.dataset.id;
    if (!field || !id) return;
    let value = el.type === "checkbox" ? el.checked : el.value;
    if (field === "addlight") {
      if (!value) return;
      const a = this._data().alarms.find((x) => x.house_alarms_id === id);
      const cur = a.lights || [];
      if (cur.some((l) => l.entity_id === value)) return;
      const lights = [...cur, { entity_id: value, offset: 0, start_brightness: 0, brightness: 100, duration: 0 }];
      el.value = "";
      this._call("update", { alarm_id: id, lights });
      return;
    }
    if (field === "light") {
      const a = this._data().alarms.find((x) => x.house_alarms_id === id);
      const lights = (a.lights || []).map((l) =>
        l.entity_id === el.dataset.light ? { ...l, [el.dataset.key]: Number(value) } : l
      );
      this._call("update", { alarm_id: id, lights });
      return;
    }
    if (["volume", "music_minutes", "music_volume"].includes(field)) value = Number(value);
    if (field === "label" && !String(value).trim()) return;
    if (field === "time" && !value) return;
    this._call("update", { alarm_id: id, [field]: value });
  }

  // ---------------------------------------------------------------- render
  _render(force) {
    if (!this._hass || !this._config) return;
    const { alarms, summary } = this._data();
    const sig = JSON.stringify([alarms, summary, [...this._open], [...this._groups], this._collapsed]);
    if (!force && sig === this._sig) return;
    const active = this.shadowRoot.activeElement;
    if (!force && active && /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName) && active.type !== "checkbox") {
      this._pending = true;
      return;
    }
    this._pending = false;
    this._sig = sig;

    const cfg = this._config;
    const owners = this._owners(summary);
    const group = cfg.group_by_owner ?? owners.length > 1;
    const rooms = (summary && summary.rooms) || [];

    let body = "";
    if (!summary) {
      body = `<div class="empty">House Alarms integration is not set up.</div>`;
    } else if (group) {
      body = owners
        .map((o) => {
          const mine = alarms.filter((a) => a.owner === o.key);
          const open = this._groups.has(o.key);
          const on = mine.filter((a) => a.enabled).length;
          return `<div class="group">
            <div class="ghead" data-act="group" data-owner="${esc(o.key)}">
              <ha-icon icon="${o.kid ? "mdi:account-school" : "mdi:account"}"></ha-icon>
              <span class="gname">${esc(o.name)}</span>
              <span class="gcount">${mine.length ? `${on} on · ${mine.length} total` : "no alarms"}</span>
              <ha-icon class="chev ${open ? "open" : ""}" icon="mdi:chevron-down"></ha-icon>
            </div>
            ${open ? `<div class="gbody">${mine.map((a) => this._alarm(a, rooms)).join("")}${this._addBtn(o)}</div>` : ""}
          </div>`;
        })
        .join("");
    } else {
      const o = owners[0];
      const mine = alarms.filter((a) => owners.some((x) => x.key === a.owner));
      body = mine.map((a) => this._alarm(a, rooms)).join("") + this._addBtn(o);
    }

    const title = cfg.title
      ? `<div class="title ${cfg.collapsible ? "click" : ""}" ${cfg.collapsible ? 'data-act="card"' : ""}>
           <span>${esc(cfg.title)}</span>
           ${cfg.collapsible ? `<ha-icon class="chev ${this._collapsed ? "" : "open"}" icon="mdi:chevron-down"></ha-icon>` : ""}
         </div>`
      : "";

    this.shadowRoot.innerHTML = `<style>${CSS}</style><ha-card>${title}${
      cfg.collapsible && this._collapsed ? "" : `<div class="list">${body}</div>`
    }</ha-card>`;
  }

  _addBtn(o) {
    const txt = o.key === "house" ? "Add alarm" : `Add alarm for ${o.name}`;
    return `<button class="add" data-act="add" data-owner="${esc(o.key)}"><ha-icon icon="mdi:plus"></ha-icon>${esc(txt)}</button>`;
  }

  _lightsSection(a, id) {
    const states = this._hass.states;
    const sel = a.lights || [];
    const name = (e) => (states[e] && states[e].attributes.friendly_name) || e;
    const opts = (list, cur, label) =>
      [...new Set([...list, cur])].sort((p, q) => p - q).map((m) => `<option value="${m}" ${m === cur ? "selected" : ""}>${label(m)}</option>`).join("");
    const rows = sel
      .map((l) => {
        const e = l.entity_id;
        const st = states[e];
        const dim = isDimmable(st);
        const kind = !st ? "missing" : dim ? "dimmer" : "on/off";
        const from = Number(l.start_brightness) || 0;
        const start = a.time ? addMinutes(a.time, l.offset || 0) : "";
        const done = a.time ? addMinutes(a.time, (l.offset || 0) + (l.duration || 0)) : "";
        let hint = "";
        if (a.time && dim) {
          hint = l.duration
            ? `${fmtTime(start)}: ${lvlLabel(from)} → ${l.brightness}% by ${fmtTime(done)}`
            : from !== l.brightness
            ? `${fmtTime(start)}: ${lvlLabel(from)}, then straight to ${l.brightness}%`
            : `${l.brightness}% at ${fmtTime(start)}`;
        } else if (a.time) {
          hint = from === 0
            ? `Off at ${fmtTime(start)}, back on ${l.duration ? `at ${fmtTime(done)}` : "a moment later"}`
            : `On at ${fmtTime(start)}`;
        }
        hint += " (applied even if the light is already on)";
        const d = `data-field="light" data-id="${id}" data-light="${esc(e)}"`;
        return `<div class="light">
          <div class="lhead"><ha-icon icon="mdi:lightbulb${dim ? "-on-outline" : "-outline"}"></ha-icon><b>${esc(name(e))}</b><i>${kind}</i>
            <button class="x" title="Remove" data-act="rmlight" data-id="${id}" data-light="${esc(e)}">×</button></div>
          <div class="lctl">
            <label>Start<select ${d} data-key="offset">${opts(OFFSETS, l.offset || 0, offLabel)}</select></label>
            ${
              dim
                ? `<label>From<select ${d} data-key="start_brightness">${opts(LEVELS, from, lvlLabel)}</select></label>
                   <label>To<select ${d} data-key="brightness">${opts(LEVELS.filter((x) => x > 0), l.brightness, lvlLabel)}</select></label>
                   <label>Fade<select ${d} data-key="duration">${opts(DURATIONS, l.duration || 0, durLabel)}</select></label>`
                : `<label>From<select ${d} data-key="start_brightness"><option value="0" ${from === 0 ? "selected" : ""}>Off (blink)</option><option value="100" ${from ? "selected" : ""}>On</option></select></label>
                   ${from === 0 ? `<label>Back on<select ${d} data-key="duration">${opts(DURATIONS, l.duration || 0, (m) => (m ? `After ${m} min` : "Right away"))}</select></label>` : ""}`
            }
          </div>
          <div class="hint">${esc(hint)}</div>
        </div>`;
      })
      .join("");
    const all = Object.keys(states)
      .filter((e) => e.startsWith("light.") && !sel.some((l) => l.entity_id === e))
      .sort((x, y) => name(x).localeCompare(name(y)));
    const addSel = `<select class="addlight" data-field="addlight" data-id="${id}"><option value="">+ Add a light…</option>${all
      .map((e) => `<option value="${esc(e)}">${esc(name(e))}${isDimmable(states[e]) ? "" : " (on/off)"}</option>`)
      .join("")}</select>`;
    return `<div class="sect"><ha-icon icon="mdi:lightbulb-group-outline"></ha-icon>Lights</div>${rows}${addSel}`;
  }

  _musicSection(a, id) {
    const mins = Number(a.music_minutes ?? 30);
    const stopOpts = [...new Set([...MUSIC_STOP, mins])]
      .sort((x, y) => x - y)
      .map((m) => `<option value="${m}" ${m === mins ? "selected" : ""}>${m ? `After ${m} min` : "Keep playing"}</option>`)
      .join("");
    return `<div class="sect"><ha-icon icon="mdi:music"></ha-icon>Music after the announcement</div>
      <label class="row"><span>Play</span><input type="text" maxlength="200" data-field="music" data-id="${id}"
        placeholder="e.g. morning acoustic playlist" value="${esc(a.music || "")}"></label>
      ${
        a.music
          ? `<label class="row"><span>Music volume</span><span class="vol"><input type="range" min="5" max="100" step="5" data-field="music_volume" data-id="${id}" value="${Number(a.music_volume) || 40}"><b>${Number(a.music_volume) || 40}%</b></span></label>
             <label class="row"><span>Stop</span><select data-field="music_minutes" data-id="${id}">${stopOpts}</select></label>
             <div class="hint">Said to the Echo(s) in “${esc(a.room || "no room")}” as “Alexa, ${esc(musicCommand(a.music))}”. Test plays 30 seconds.</div>`
          : `<div class="hint">Leave empty for no music. Plays from Apple Music on Echo speakers.</div>`
      }`;
  }

  _alarm(a, rooms) {
    const id = esc(a.house_alarms_id);
    const open = this._open.has(a.house_alarms_id);
    let sub = `${fmtTime(a.time)} · ${fmtDays(a.days)}`;
    if ((a.lights || []).length) sub += ` · ${a.lights.length} light${a.lights.length > 1 ? "s" : ""}`;
    if (!a.room) sub += " · no sound";
    if (a.music) sub += " · music";
    if (a.skip_next) sub += " · skipping next";
    const roomOpts =
      [...new Set([...(rooms || []), a.room].filter(Boolean))]
        .map((r) => `<option ${r === a.room ? "selected" : ""}>${esc(r)}</option>`)
        .join("") + `<option value="" ${!a.room ? "selected" : ""}>No sound (lights only)</option>`;
    const lightsHtml = this._lightsSection(a, id);
    const ruleOpts = Object.entries(RULE_LABEL)
      .map(([k, v]) => `<option value="${k}" ${k === a.days_off ? "selected" : ""}>${v}</option>`)
      .join("");
    const days = DAY1.map(
      (d, i) =>
        `<button class="day ${(a.days || []).includes(i) ? "on" : ""}" title="${DAY[i]}" data-act="day" data-id="${id}" data-day="${i}">${d}</button>`
    ).join("");
    return `<div class="alarm ${a.enabled ? "" : "off"} ${open ? "expanded" : ""}">
      <div class="head">
        <div class="main" data-act="expand" data-id="${id}">
          <ha-icon class="chev ${open ? "open" : ""}" icon="mdi:chevron-right"></ha-icon>
          <div class="txt"><div class="label">${esc(a.label)}</div><div class="sub">${esc(sub)}</div></div>
        </div>
        <label class="sw"><input type="checkbox" data-field="enabled" data-id="${id}" ${a.enabled ? "checked" : ""}><span></span><em>Enabled</em></label>
        <label class="sw"><input type="checkbox" data-field="skip_next" data-id="${id}" ${a.skip_next ? "checked" : ""}><span></span><em>Skip next</em></label>
      </div>
      ${
        open
          ? `<div class="detail">
        <label class="row"><span>Name</span><input type="text" maxlength="60" data-field="label" data-id="${id}" value="${esc(a.label)}"></label>
        <label class="row"><span>Time</span><input type="time" data-field="time" data-id="${id}" value="${esc(a.time)}"></label>
        <div class="row"><span>Days</span><div class="days">${days}</div></div>
        <label class="row"><span>On days off</span><select data-field="days_off" data-id="${id}">${ruleOpts}</select></label>
        <label class="row"><span>Play in</span><select data-field="room" data-id="${id}">${roomOpts}</select></label>
        <label class="row"><span>Voice volume</span><span class="vol"><input type="range" min="5" max="100" step="5" data-field="volume" data-id="${id}" value="${Number(a.volume) || 60}"><b>${Number(a.volume) || 60}%</b></span></label>
        <label class="row"><span>Announcement</span><input type="text" maxlength="255" data-field="announcement" data-id="${id}" value="${esc(a.announcement)}"></label>
        ${lightsHtml}
        ${this._musicSection(a, id)}
        <div class="row"><span>Last time</span><span class="last">${esc(a.last_result || "Has not run yet")}</span></div>
        <div class="actions">
          <button data-act="test" data-id="${id}"><ha-icon icon="mdi:play-circle"></ha-icon>Test</button>
          <button class="danger" data-act="delete" data-id="${id}"><ha-icon icon="mdi:delete"></ha-icon>Delete</button>
        </div>
      </div>`
          : ""
      }
    </div>`;
  }
}

const CSS = `
ha-card { overflow: hidden; }
.title { display:flex; align-items:center; justify-content:space-between; padding:14px 16px 6px; font-size:18px; font-weight:500; }
.title.click { cursor:pointer; padding-bottom:14px; }
.list { padding: 4px 8px 10px; }
.empty { padding:16px; color: var(--secondary-text-color); }
.chev { --mdc-icon-size:22px; color: var(--secondary-text-color); transition: transform .15s; }
.chev.open { transform: rotate(90deg); }
.ghead .chev.open, .title .chev.open { transform: rotate(180deg); }
.group { border-top: 1px solid var(--divider-color); }
.group:first-child { border-top: none; }
.ghead { display:flex; align-items:center; gap:10px; padding:12px 8px; cursor:pointer; }
.gname { font-weight:500; font-size:16px; flex:1; }
.gcount { color: var(--secondary-text-color); font-size:13px; }
.gbody { padding: 0 0 8px 8px; }
.alarm { border-radius: 10px; margin: 6px 0; background: var(--secondary-background-color, rgba(127,127,127,.08)); }
.alarm.off .txt { opacity: .55; }
.head { display:flex; align-items:center; gap:6px; padding: 8px 8px 8px 4px; }
.main { display:flex; align-items:center; gap:4px; flex:1; min-width:0; cursor:pointer; }
.txt { min-width:0; }
.label { font-size:16px; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.sub { font-size:13px; color: var(--secondary-text-color); }
.sw { display:flex; flex-direction:column; align-items:center; gap:2px; width:62px; cursor:pointer; }
.sw input { display:none; }
.sw span { width:36px; height:20px; border-radius:10px; background: var(--disabled-color, #888); position:relative; transition: background .15s; }
.sw span::after { content:""; position:absolute; top:2px; left:2px; width:16px; height:16px; border-radius:50%; background:#fff; transition: left .15s; }
.sw input:checked + span { background: var(--primary-color); }
.sw input:checked + span::after { left:18px; }
.sw em { font-style:normal; font-size:11px; color: var(--secondary-text-color); }
.detail { padding: 2px 12px 12px 34px; display:flex; flex-direction:column; gap:8px; }
.row { display:flex; align-items:center; gap:10px; }
.row > span:first-child { width:110px; flex:none; color: var(--secondary-text-color); font-size:14px; }
.row input[type=text], .row input[type=time], .row select { flex:1; min-width:0; font: inherit; color: var(--primary-text-color);
  background: var(--card-background-color); border:1px solid var(--divider-color); border-radius:6px; padding:6px 8px; }
.vol { display:flex; align-items:center; gap:8px; flex:1; }
.vol input { flex:1; accent-color: var(--primary-color); }
.vol b { font-weight:400; width:42px; text-align:right; }
.days { display:flex; gap:4px; flex-wrap:wrap; }
.day { width:30px; height:30px; border-radius:50%; border:1px solid var(--divider-color); background:none; color: var(--primary-text-color); cursor:pointer; font: inherit; font-size:13px; }
.day.on { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
.last { font-size:13px; }
.sect { display:flex; align-items:center; gap:6px; margin-top:6px; padding-top:8px; border-top:1px solid var(--divider-color); font-weight:500; font-size:14px; }
.sect ha-icon { --mdc-icon-size:18px; color: var(--secondary-text-color); }
.light { border:1px solid var(--divider-color); border-radius:8px; padding:6px 8px; display:flex; flex-direction:column; gap:6px; }
.lhead { display:flex; align-items:center; gap:6px; font-size:14px; }
.lhead b { font-weight:500; flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.lhead i { font-style:normal; font-size:11px; color: var(--secondary-text-color); }
.lhead ha-icon { --mdc-icon-size:18px; color: var(--secondary-text-color); }
.x { border:none; background:none; color: var(--secondary-text-color); cursor:pointer; font-size:18px; line-height:1; padding:0 4px; }
.lctl { display:flex; flex-wrap:wrap; gap:8px 14px; }
.lctl label { display:flex; flex-direction:column; gap:2px; font-size:12px; color: var(--secondary-text-color); flex:1 1 90px; }
.lctl select { font: inherit; font-size:14px; color: var(--primary-text-color); background: var(--card-background-color);
  border:1px solid var(--divider-color); border-radius:6px; padding:5px 6px; }
.light .hint { padding-left:0; }
.row.top { align-items:flex-start; }
.lights { display:flex; flex-wrap:wrap; gap:6px; flex:1; min-width:0; }
.chip { display:inline-flex; align-items:center; gap:4px; padding:3px 4px 3px 8px; border-radius:14px; font-size:13px;
  background: var(--card-background-color); border:1px solid var(--divider-color); }
.chip ha-icon { --mdc-icon-size:16px; color: var(--secondary-text-color); }
.chip i { font-style:normal; font-size:11px; color: var(--secondary-text-color); }
.chip button { border:none; background:none; color: var(--secondary-text-color); cursor:pointer; font-size:16px; line-height:1; padding:0 4px; }
select.addlight { flex:1 1 160px; min-width:140px; font: inherit; font-size:13px; color: var(--primary-color);
  background: none; border:1px dashed var(--divider-color); border-radius:14px; padding:4px 8px; }
.hint { font-size:12px; color: var(--secondary-text-color); }
.actions { display:flex; gap:8px; justify-content:flex-end; padding-top:4px; }
.actions button, .add { display:inline-flex; align-items:center; gap:6px; font: inherit; font-size:14px; cursor:pointer;
  border-radius:8px; padding:6px 12px; border:1px solid var(--divider-color); background:none; color: var(--primary-text-color); }
.actions ha-icon, .add ha-icon { --mdc-icon-size:18px; }
.actions .danger { color: var(--error-color, #db4437); border-color: var(--error-color, #db4437); }
.add { margin: 6px 0 2px; color: var(--primary-color); border-style: dashed; }
`;

if (!customElements.get("house-alarms-card")) {
  customElements.define("house-alarms-card", HouseAlarmsCard);
}
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "house-alarms-card")) window.customCards.push({ type: "house-alarms-card", name: "House Alarms", description: "Alarms with Enabled / Skip next and details" });
