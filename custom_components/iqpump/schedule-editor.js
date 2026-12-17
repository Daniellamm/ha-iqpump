/* Jandy iQPUMP schedule editor. The server validates and binds each review to a user. */
(() => {
  "use strict";
  const tag = "iqpump-schedule-editor";
  if (customElements.get(tag)) return;

  const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const clone = programs => programs.map(p => ({ ...p, days: [...p.days] }));
  const clock = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
  const minutes = t => Number(t.slice(0, 2)) * 60 + Number(t.slice(3));
  const week = 7 * 1440;
  const dayText = p => p.days.length === 7 ? "Every day" : p.days.join(", ") || "No days";
  const displayTime = t => {
    const hour = Number(t.slice(0, 2));
    return (hour % 12 || 12) + t.slice(2) + (hour >= 12 ? " PM" : " AM");
  };
  const timeText = p => displayTime(p.start) + " – " + displayTime(p.stop) +
    (p.start > p.stop ? " next day" : "");

  // Normalize object key order only. The controller can pad names with spaces.
  function readPrograms(rows) {
    if (!Array.isArray(rows) || rows.length > 10) throw new Error("Unexpected schedule size.");
    return rows.map(({ name, enabled, days: mask, start, stop, rpm }) => {
      if (typeof name !== "string" || typeof enabled !== "boolean" ||
          !clock.test(start) || !clock.test(stop) || !Number.isInteger(rpm) ||
          !Array.isArray(mask) || mask.some(d => !days.includes(d)) ||
          mask.length !== new Set(mask).size) throw new Error("Invalid schedule data.");
      return { name, enabled, days: [...mask], start, stop, rpm };
    });
  }

  function problem(rows, source) {
    if (!rows.length) return "Keep at least one program. You can disable all programs.";
    const spans = [];
    const remaining = source.programs.slice();
    const intact = rows.map(p => {
      const i = remaining.findIndex(previous => same(previous, p));
      if (i < 0) return false;
      remaining[i] = null;
      return true;
    });
    for (const [i, p] of rows.entries()) {
      const previous = intact[i] ? p : remaining[i];
      const prefix = "Program " + (i + 1) + " needs ";
      if (intact[i] && !p.enabled && p.rpm === 0) continue;
      if ((!p.name.trim() && p.name !== previous?.name) || [...p.name].length > 128 ||
          /[|&=+%?#;<>{}\x60\\\x00-\x1f\x7f]/.test(p.name)) return prefix + "a valid name.";
      if (!p.days.length) return prefix + "at least one start day.";
      if (!clock.test(p.start) || !clock.test(p.stop) || p.start === p.stop)
        return prefix + "different start and stop times.";
      if (!Number.isInteger(p.rpm) || p.rpm < source.min_rpm || p.rpm > source.max_rpm)
        return prefix + source.min_rpm + "–" + source.max_rpm + " RPM.";
      if (p.rpm % 50 && previous?.rpm !== p.rpm) return prefix + "a speed in 50 RPM steps.";
      if (!p.enabled) continue;
      const duration = (minutes(p.stop) - minutes(p.start) + 1440) % 1440;
      for (const day of p.days) {
        const start = days.indexOf(day) * 1440 + minutes(p.start);
        const end = start + duration;
        spans.push([start, Math.min(end, week), i + 1]);
        if (end > week) spans.push([0, end - week, i + 1]);
      }
    }
    spans.sort((a, b) => a[0] - b[0]);
    for (let i = 1; i < spans.length; i++) {
      if (spans[i][0] < spans[i - 1][1])
        return "Programs " + spans[i - 1][2] + " and " + spans[i][2] + " overlap. Check start days and times.";
    }
    return "";
  }

  function el(tagName, cls = "", text) {
    const node = document.createElement(tagName);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function icon(name) {
    const node = el("ha-icon");
    node.setAttribute("icon", "mdi:" + name);
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  function button(label, cls, action, symbol) {
    const node = el("button", cls);
    node.type = "button";
    if (symbol) node.append(icon(symbol));
    if (cls.includes("icon")) {
      node.title = label;
      node.setAttribute("aria-label", label);
    } else node.append(el("span", "", label));
    node.addEventListener("click", action);
    return node;
  }

  function field(title, input) {
    const label = el("label");
    label.append(el("span", "caption", title), input);
    return label;
  }

  const css = `
    :host { display:block; width:100%; color-scheme:dark; }
    *, *::before, *::after { box-sizing:border-box; }
    button,input { font:inherit; border:none; color:inherit; margin:0; min-width:0; }
    button { display:inline-flex; justify-content:center; align-items:center; gap:7px;
      min-height:42px; border-radius:13px; cursor:pointer; padding:0 13px; background:transparent;
      font-weight:650; font-size:14px; line-height:1.25; touch-action:manipulation; }
    button:enabled:hover { filter:brightness(1.13); }
    button:active { transform:translateY(1px); }
    button:disabled { opacity:.44; cursor:default; }
    :focus-visible { outline:2px solid #a4ffed; outline-offset:2px; }
    ha-icon { --mdc-icon-size:20px; flex:none; }
    .launch { width:100%; height:58px; border-radius:15px; gap:11px; color:#99f2df;
      background:#113e46; border:1px solid #397177; font-size:16px; }
    .launch ha-icon { --mdc-icon-size:24px; }
    dialog { position:fixed; inset:0; margin:auto; max-width:none; width:min(520px,calc(100vw - 20px));
      max-height:calc(100vh - 24px); max-height:calc(100dvh - 24px); padding:0; overflow:hidden;
      background:linear-gradient(148deg,#113e46 0,#102944 130px,#0d1d32 300px);
      background-color:#0d1d32; color:#f3f8ff; border:1px solid #35576a; border-radius:25px;
      box-shadow:0 28px 95px #0009; font:400 15px/1.4 var(--primary-font-family,system-ui);
      text-align:left; letter-spacing:normal; font-variant-numeric:tabular-nums; }
    dialog[open] { display:flex; flex-direction:column; }
    dialog::backdrop { background:#030e1bc7; backdrop-filter:blur(5px); }
    header,footer,.row,.tools,.stepper,.summary { display:flex; align-items:center; gap:10px; }
    header { padding:19px 19px 15px; }
    header,footer { flex:none; }
    header ha-icon { --mdc-icon-size:25px; color:#99f2df; }
    .grow { flex:1; min-width:0; }
    h2,p { margin:0; overflow-wrap:anywhere; }
    h2 { font-size:21px; font-weight:680; line-height:1.25; letter-spacing:-.4px; }
    .muted,.caption { color:#b6cada; font-size:13px; }
    header .muted { margin-top:4px; font-size:12px; }
    .close,.icon { flex:none; width:42px; padding:0; border-radius:50%; }
    .close { background:#ffffff0e; font-size:28px; line-height:1; font-weight:400; }
    main { overflow:auto; overscroll-behavior:contain; padding:3px 16px 15px; min-height:0;
      scrollbar-width:thin; scrollbar-color:#35576a transparent; }
    .program,.review { padding:11px 13px 13px; background:#142b44;
      border:1px solid #2a495e; border-radius:18px; margin-bottom:10px; }
    .program.off { background:#11243a; }
    .num { color:#94e9d7; font-size:13px; font-weight:700; }
    .name { flex:1; padding:0 6px; font-weight:650; font-size:16px; background:transparent;
      border-bottom:1px solid #3e5b70; border-radius:0; width:100%; height:40px; }
    input::placeholder { color:#9fb6ca; }
    .switch { width:48px; padding:0; flex:none; }
    .switch::before { content:""; width:44px; height:26px; border-radius:16px;
      background:radial-gradient(circle at 13px 50%,#f1f6fa 9px,transparent 10px),#567087; }
    .switch[aria-checked=true]::before { background:radial-gradient(circle at 31px 50%,#103541 9px,transparent 10px),#80e5cf; }
    .danger { color:#ffb8b7; }
    .controls { display:grid; grid-template-columns:1fr 1fr 1.4fr; gap:9px; margin:7px 0 11px; }
    label { min-width:0; }
    .caption { display:block; font-weight:550; margin:0 0 4px 2px; font-size:12px; }
    input[type=time],.stepper { height:42px; border:1px solid #35536a; background:#0b1d31;
      width:100%; border-radius:11px; font-size:16px; }
    input[type=time] { padding:0 6px; text-align:center; color-scheme:dark; }
    input[type=time]::-webkit-calendar-picker-indicator { display:none; }
    .stepper { gap:0; }
    .stepper button { flex:none; width:42px; color:#99f2df; padding:0; font-size:22px; }
    input[type=number] { flex:1; background:none; text-align:center; width:100%; height:36px;
      padding:0; appearance:textfield; -moz-appearance:textfield; font-size:16px; }
    input[type=number]::-webkit-inner-spin-button, input[type=number]::-webkit-outer-spin-button { appearance:none; }
    .days { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:5px; }
    .days button { border-radius:11px; min-height:40px; padding:0; font-weight:600;
      background:#0c2034; border:1px solid #345269; color:#c3d5e4; font-size:13px; }
    .days [aria-pressed=true] { background:#174b50; border-color:#398379; color:#a3ffea; }
    .tools { justify-content:space-between; gap:5px; flex-wrap:wrap; }
    .tools button { padding:0 10px; color:#99f2df; }
    .tools .add { background:#123c45; border:1px solid #336867; }
    footer { padding:13px 17px 16px; border-top:1px solid #284155; background:#0c1b2f; }
    footer button { min-height:48px; }
    .primary,.delete { flex:1; color:#092e36; background:#88ebd5; font-size:15px; }
    .delete { color:#481b20; background:#ffb8b7; }
    .cancel { color:#d1e1ee; min-width:25%; }
    .message { color:#ffcbad; font-size:14px; padding:8px 18px; background:#402d30; overflow-wrap:anywhere; }
    .message:empty { display:none; }
    .notice { display:flex; align-items:flex-start; gap:10px; padding:13px; color:#ffe4bd; background:#423328;
      border:1px solid #70533b; border-radius:14px; margin-bottom:13px; }
    .notice ha-icon { margin-top:2px; }
    .summary { justify-content:space-between; padding-bottom:6px; }
    .title { font-size:16px; font-weight:650; white-space:pre-wrap; overflow-wrap:anywhere; }
    .badge { flex:none; color:#a5f5e2; background:#174b50; font-size:12px; border-radius:15px; padding:4px 9px; }
    .badge.off { background:#30455c; color:#d0dce9; }
    .previous { margin-top:8px; padding-top:8px; border-top:1px solid #395163;
      color:#bad0df; font-size:13px; white-space:pre-wrap; }
    .info { color:#99f2df; margin:6px 0 11px; font-size:14px; }
    .state { display:grid; place-items:center; padding:32px 12px 40px; text-align:center; gap:14px; }
    .state ha-icon { --mdc-icon-size:40px; color:#99f2df; }
    .state.error ha-icon { color:#ffb8b7; }
    @media (max-width:480px) {
      header,footer { padding:13px; }
      main { padding-inline:10px; }
      .program { padding:8px 10px 11px; }
      .controls { grid-template-columns:1fr 1fr; }
      .speed { grid-column:1 / -1; display:flex; gap:12px; align-items:center; }
      .speed .stepper { flex:1; }
      .speed .caption { margin:0; }
      .row { gap:6px; }
      .days { gap:3px; }
      .days button,.tools button { font-size:12px; }
      .tools button { padding:0 6px; }
      h2 { font-size:19px; }
    }
    @media (max-height:500px) {
      header,footer { padding:7px 12px; }
      header .muted { display:none; }
    }
  `;

  class ScheduleEditor extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "open" });
      const style = el("style");
      style.textContent = css;
      this.launch = button("Manage schedules", "launch", () => this.open(), "calendar-edit");
      this.launch.setAttribute("aria-haspopup", "dialog");
      this.modal = el("dialog");
      this.modal.setAttribute("aria-labelledby", "pump-title");
      root.append(style, this.launch, this.modal);
      this.modal.addEventListener("cancel", e => {
        e.preventDefault();
        this.close();
      });
      this.modal.addEventListener("click", e => {
        if (e.target !== this.modal) return;
        const r = this.modal.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
          this.close();
      });
    }

    setConfig(config) {
      if (!config?.entity || !/^sensor\.[a-z0-9_]+$/.test(config.entity))
        throw new Error("Choose the pump schedule sensor in entity.");
      if (config.entity !== this.entity) this.close(true);
      this.entity = config.entity;
    }

    set hass(value) {
      if (this.active && (this._hass?.user?.id !== value?.user?.id ||
          this._hass?.connection !== value?.connection)) this.close(true);
      this._hass = value;
    }

    getCardSize() { return 1; }

    disconnectedCallback() { this.close(true); }

    close(force = false) {
      if (this.saving && !force) return;
      this.active = null;
      this.saving = false;
      this.source = this.rows = null;
      if (this.modal.open) this.modal.close();
      this.modal.replaceChildren();
    }

    async open() {
      if (this.modal.open || !this.entity) return;
      this.active = {};
      this.state("Weekly schedule", "Loading the current schedule…", "calendar-clock");
      this.modal.showModal();
      await this.request("get", {}, data => {
        if (!data?.revision || !Number.isFinite(data.min_rpm) ||
            !Number.isFinite(data.max_rpm) || data.min_rpm > data.max_rpm)
          throw new Error("The pump did not provide valid schedule limits.");
        this.source = { ...data, programs: readPrograms(data.programs) };
        this.rows = clone(this.source.programs);
        this.edit();
      });
    }

    async request(action, payload, success) {
      const session = this.active;
      try {
        const data = await this._hass.callWS({
          type: "iqpump/schedule/" + action, entity_id: this.entity, ...payload
        });
        if (session && session === this.active) success(data);
      } catch (err) {
        if (!session || session !== this.active) return;
        const message = typeof err?.message === "string" ? err.message : "The schedule request failed.";
        const save = action === "save";
        this.saving = false;
        this.state(save ? "Save not verified" : "Schedule unavailable",
          message + (save ? " Check the controller before making further changes." : ""),
          "alert-circle-outline", true);
        if (action === "review" || payload.backup)
          this.footer.append(button("Back to draft", "cancel", () => this.edit()));
        this.footer.append(button("Close", "primary", () => this.close()));
      }
    }

    page(title, subtitle = "") {
      const head = el("header");
      const heading = el("div", "grow");
      const name = el("h2", "", title);
      name.id = "pump-title";
      name.tabIndex = -1;
      heading.append(name);
      if (subtitle) heading.append(el("p", "muted", subtitle));
      head.append(icon("calendar-edit"), heading);
      if (!this.saving) {
        const close = button("×", "close", () => this.close());
        close.setAttribute("aria-label", "Close schedule editor");
        head.append(close);
      }
      this.main = el("main");
      this.message = el("div", "message");
      this.message.setAttribute("role", "status");
      this.footer = el("footer");
      this.modal.replaceChildren(head, this.main, this.message, this.footer);
      if (this.modal.open) name.focus({ preventScroll: true });
    }

    state(title, text, symbol, error = false) {
      this.page(title);
      const status = el("div", error ? "state error" : "state");
      status.setAttribute("role", error ? "alert" : "status");
      status.append(icon(symbol), el("p", "", text));
      this.main.append(status);
      if (!error) this.footer.remove();
    }

    context() {
      const { mode, timezone } = this.source;
      return [mode, timezone || "Pump local time · time zone unknown"].filter(Boolean).join(" · ");
    }

    edit(index = null) {
      this.page("Weekly schedule", this.context());
      const cards = this.rows.map((row, i) => this.program(row, i));
      this.main.append(...cards);
      const tools = el("div", "tools");
      if (this.rows.length < 10) {
        tools.append(button("Add program", "add", () => {
          const { min_rpm, max_rpm } = this.source;
          const rpm = Math.max(Math.ceil(min_rpm / 50) * 50,
            Math.min(1500, Math.floor(max_rpm / 50) * 50));
          this.rows.push({ name: "", enabled: false, days: [...days],
            start: "08:00", stop: "09:00", rpm });
          this.edit(this.rows.length - 1);
        }, "plus"));
      }
      if (this.source.backup_available)
        tools.append(button("Load backup", "", () => this.backup(), "restore"));
      this.main.append(tools);
      this.reviewButton = button("Review changes", "primary", () => this.review(), "clipboard-check-outline");
      this.footer.append(button("Cancel", "cancel", () => this.close()), this.reviewButton);
      this.check();
      if (index !== null && cards[index]) {
        cards[index].scrollIntoView({ block: "nearest" });
        cards[index].querySelector(".name").focus({ preventScroll: true });
      }
    }

    check() {
      const issue = problem(this.rows, this.source);
      this.message.textContent = issue;
      this.reviewButton.disabled = !!issue || same(this.rows, this.source.programs);
    }

    program(p, i) {
      const label = "Program " + (i + 1);
      const card = el("section", "program");
      card.setAttribute("aria-label", label);
      const row = el("div", "row");
      const name = el("input", "name");
      name.type = "text";
      name.placeholder = "Program name";
      name.setAttribute("aria-label", label + " name");
      name.autocomplete = "off";
      name.value = p.name;
      name.oninput = () => { p.name = name.value; this.check(); };
      const toggle = button("", "switch", () => {
        p.enabled = !p.enabled;
        updateToggle();
        this.check();
      });
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-label", label + " enabled");
      function updateToggle() {
        toggle.setAttribute("aria-checked", String(p.enabled));
        toggle.title = p.enabled ? "Enabled" : "Disabled";
        card.classList.toggle("off", !p.enabled);
      }
      updateToggle();
      row.append(el("span", "num", String(i + 1).padStart(2, "0")), name, toggle,
        button("Delete " + label, "icon danger", () => this.removeProgram(i), "trash-can-outline"));

      const controls = el("div", "controls");
      const inputs = ["start", "stop"].map(key => {
        const input = el("input");
        input.type = "time";
        input.step = "60";
        input.value = p[key];
        input.setAttribute("aria-label", label + " " + key + " time");
        input.oninput = () => { p[key] = input.value; updateStop(); this.check(); };
        return input;
      });
      const stop = field("Stop", inputs[1]);
      function updateStop() {
        stop.firstChild.textContent = p.stop && p.start > p.stop ? "Stop · next day" : "Stop";
      }
      updateStop();
      const speed = el("input");
      speed.type = "number";
      speed.inputMode = "numeric";
      speed.min = this.source.min_rpm;
      speed.max = this.source.max_rpm;
      speed.step = "50";
      speed.value = p.rpm ?? "";
      speed.setAttribute("aria-label", label + " RPM");
      speed.oninput = () => {
        p.rpm = speed.value === "" ? null : speed.valueAsNumber;
        this.check();
      };
      const adjust = direction => {
        const lower = Math.ceil(this.source.min_rpm / 50) * 50;
        const upper = Math.floor(this.source.max_rpm / 50) * 50;
        const rounding = direction > 0 ? Math.floor : Math.ceil;
        p.rpm = Math.min(upper, Math.max(lower, (rounding((p.rpm || 0) / 50) + direction) * 50));
        speed.value = p.rpm;
        this.check();
      };
      const stepper = el("div", "stepper");
      const minus = button("−", "", () => adjust(-1));
      const plus = button("+", "", () => adjust(1));
      minus.setAttribute("aria-label", label + " decrease speed by 50 RPM");
      plus.setAttribute("aria-label", label + " increase speed by 50 RPM");
      stepper.append(minus, speed, plus);
      const speedBox = el("div", "speed");
      speedBox.append(el("span", "caption", "Speed · RPM"), stepper);
      controls.append(field("Start", inputs[0]), stop, speedBox);

      const weekdays = el("div", "days");
      weekdays.setAttribute("role", "group");
      weekdays.setAttribute("aria-label", label + " start days");
      for (const day of days) {
        const dayButton = button(day, "", () => {
          p.days = days.filter(d => d === day ? !p.days.includes(d) : p.days.includes(d));
          dayButton.setAttribute("aria-pressed", String(p.days.includes(day)));
          this.check();
        });
        dayButton.setAttribute("aria-pressed", String(p.days.includes(day)));
        weekdays.append(dayButton);
      }
      card.append(row, controls, weekdays);
      return card;
    }

    summary(p, i, previous, removed = false) {
      const card = el("section", "review");
      const header = el("div", "summary");
      const title = (i + 1) + " · " + (p.name || "Unnamed");
      header.append(el("div", "title", title),
        el("span", "badge" + (p.enabled && !removed ? "" : " off"),
          removed ? "Removed" : p.enabled ? "Enabled" : "Disabled"));
      card.append(header, el("p", "", timeText(p) + " · " + p.rpm + " RPM"),
        el("p", "muted", dayText(p)));
      if (removed) {
        card.append(el("p", "previous", p.enabled ? "Previously enabled" : "Previously disabled"));
      } else if (!previous) {
        card.append(el("p", "info", "New program"));
      } else if (!same(previous, p)) {
        const changes = [];
        if (p.name !== previous.name) changes.push("“" + previous.name + "”");
        if (p.enabled !== previous.enabled) changes.push(previous.enabled ? "enabled" : "disabled");
        if (p.start !== previous.start || p.stop !== previous.stop) changes.push(timeText(previous));
        if (p.rpm !== previous.rpm) changes.push(previous.rpm + " RPM");
        if (!same(p.days, previous.days)) changes.push(dayText(previous));
        card.append(el("p", "previous", "Previously " + changes.join(" · ")));
      }
      return card;
    }

    removeProgram(i) {
      this.page("Remove program?", "This change only affects your draft.");
      const row = this.rows[i];
      this.main.append(this.summary(row, i, row));
      this.footer.append(
        button("Keep", "cancel", () => this.edit(i)),
        button("Remove from draft", "delete", () => {
          this.rows.splice(i, 1);
          this.edit(Math.min(i, this.rows.length - 1));
        })
      );
    }

    backup() {
      this.page("Load previous schedule?");
      this.main.append(el("p", "", "This replaces your draft. The pump will keep its current schedule until you review and apply changes."));
      this.footer.append(button("Cancel", "cancel", () => this.edit()),
        button("Load backup into draft", "primary", () => {
          this.state("Weekly schedule", "Loading the previous schedule…", "restore");
          this.request("get", { backup: true }, data => {
            if (data.revision !== this.source.revision)
              throw new Error("The current schedule changed. Close and reopen the editor.");
            this.rows = readPrograms(data.programs);
            this.edit();
          });
        }));
    }

    review() {
      if (this.reviewButton.disabled || problem(this.rows, this.source)) return;
      const revision = this.source.revision;
      const programs = clone(this.rows);
      this.state("Review changes", "Checking the draft with Home Assistant…", "clipboard-clock-outline");
      this.request("review", { revision, programs }, data => {
        const confirmation = data?.confirmation;
        if (typeof confirmation !== "string" || !confirmation)
          throw new Error("Review could not be confirmed. No changes have been sent.");
        this.page("Review changes", this.context());
        const warning = el("div", "notice");
        warning.append(icon("alert-outline"), el("p", "",
          "Applying replaces the entire weekly schedule and may change how the pump runs right now."));
        this.main.append(warning);
        const old = this.source.programs;
        const count = Math.max(old.length, programs.length);
        const changed = Array.from({ length: count }, (_, i) => i)
          .filter(i => !same(old[i], programs[i]));
        this.main.append(el("p", "info", programs.length + " total · " +
          programs.filter(p => p.enabled).length + " enabled · " + changed.length +
          (changed.length === 1 ? " slot changed" : " slots changed")));
        programs.forEach((p, i) => this.main.append(this.summary(p, i, old[i])));
        for (let i = programs.length; i < old.length; i++)
          this.main.append(this.summary(old[i], i, old[i], true));
        const apply = button("Apply weekly schedule", "primary", event => {
          if (this.saving || !apply.isConnected || event.detail > 1) return;
          this.saving = true;
          this.state("Applying schedule", "Waiting for the pump to verify the change…", "progress-check");
          this.request("save", { revision, programs, confirmation }, result => {
            if (result?.verified !== true) throw new Error("The pump did not verify the new schedule.");
            this.saving = false;
            this.state("Schedule verified", "The pump confirmed the new weekly schedule.", "check-circle-outline");
            this.footer = el("footer");
            this.footer.append(button("Done", "primary", () => this.close()));
            this.modal.append(this.footer);
          });
        });
        this.footer.append(button("Back to draft", "cancel", () => this.edit()), apply);
      });
    }
  }
  customElements.define(tag, ScheduleEditor);
})();
