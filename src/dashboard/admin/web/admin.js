(() => {
  "use strict";

  const KEYS = ["bg", "fg", "tentative_bg", "tentative_fg"];
  const LABELS = { bg: "Background", fg: "Text", tentative_bg: "Tentative background", tentative_fg: "Tentative text" };
  const HEX = /^#[0-9a-f]{6}$/i;
  const NAME = /^[a-z][a-z0-9_-]{0,31}$/;
  const $ = (id) => document.getElementById(id);
  const clone = (value) => JSON.parse(JSON.stringify(value));

  let csrf = "";
  let server = null; // last state returned by the server
  let work = null; // editable copy
  let baseline = { calendars: "", palette: "", settings: "" };
  let activeTab = "calendars";
  let secondsLeft = null;
  let stopped = false;
  let saving = false;
  let photos = null; // last background listing from the server
  let uploading = false;

  // ---------------------------------------------------------------- helpers

  /** Build an element. Text always goes through textContent, never innerHTML. */
  function h(tag, props, ...children) {
    const element = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (key === "class") element.className = value;
      else if (key === "text") element.textContent = value;
      else if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
      else if (value === true) element.setAttribute(key, "");
      else if (value !== false && value != null) element.setAttribute(key, String(value));
    }
    for (const child of children.flat()) if (child != null) element.append(child);
    return element;
  }

  async function api(method, path, body) {
    const options = { method, headers: { "X-CSRF-Token": csrf }, cache: "no-store" };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok) {
      const failure = new Error(data.error || `Request failed (${response.status})`);
      failure.status = response.status;
      throw failure;
    }
    return data;
  }

  function setStatus(message, kind) {
    const element = $("status");
    element.textContent = message || "";
    element.className = kind || "";
  }

  // ---------------------------------------------------------------- color math

  const channel = (hex, offset) => {
    const value = parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return value <= 0.03928 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
  };
  const luminance = (hex) => 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5);
  const contrast = (a, b) => {
    const high = Math.max(luminance(a), luminance(b));
    const low = Math.min(luminance(a), luminance(b));
    return (high + 0.05) / (low + 0.05);
  };
  const mix = (from, to, amount) => {
    let result = "#";
    for (const offset of [1, 3, 5]) {
      const a = parseInt(from.slice(offset, offset + 2), 16);
      const b = parseInt(to.slice(offset, offset + 2), 16);
      result += Math.round(a + (b - a) * amount).toString(16).padStart(2, "0");
    }
    return result.toUpperCase();
  };

  /** Suggest text and tentative shades for a background color (readable, same hue family). */
  function derive(bg) {
    const white = "#FFFFFF";
    const dark = "#1A1A1A";
    const fg = contrast(white, bg) >= contrast(dark, bg) ? white : dark;
    const tentativeBg = mix(bg, white, 0.78);
    let amount = 0.78;
    let tentativeFg = mix(bg, "#000000", amount);
    while (contrast(tentativeFg, tentativeBg) < 7 && amount < 0.97) {
      amount += 0.03;
      tentativeFg = mix(bg, "#000000", amount);
    }
    return { bg: bg.toUpperCase(), fg, tentative_bg: tentativeBg, tentative_fg: tentativeFg };
  }

  // ---------------------------------------------------------------- dirty tracking

  function calendarSnapshot() {
    return JSON.stringify(
      work.calendars.map((c) => ({
        index: c.index, name: c.name, type: c.type, color: c.color, enabled: c.enabled,
        refresh_minutes: c.refresh_minutes, emoji: c.emoji || null, my_email: c.my_email || null,
        show_declined: c.show_declined, show_tentative: c.show_tentative, exclude: c.exclude,
        newUrl: Boolean(c.url),
      })),
    );
  }
  const paletteSnapshot = () => JSON.stringify(work.palette);
  const calendarsDirty = () => calendarSnapshot() !== baseline.calendars;
  const settingsSnapshot = () => JSON.stringify(work.settings);
  const paletteDirty = () => paletteSnapshot() !== baseline.palette;
  const settingsDirty = () => settingsSnapshot() !== baseline.settings;

  function updateDirty() {
    const dirty = calendarsDirty() || paletteDirty() || settingsDirty();
    $("save").disabled = !dirty || saving || stopped || Boolean(server && server.error);
    $("discard").disabled = !dirty || saving || stopped;
    if (!saving) setStatus(dirty ? "You have unsaved changes." : "", "");
    return dirty;
  }

  function adopt(state) {
    csrf = state.csrf;
    server = state;
    secondsLeft = state.seconds_left;
    work = {
      calendars: state.calendars.map((c) => ({ ...clone(c), url: "" })),
      palette: clone(state.palette),
      settings: clone(state.settings || {}),
    };
    baseline = { calendars: calendarSnapshot(), palette: paletteSnapshot(), settings: settingsSnapshot() };
    const zones = $("timezones");
    zones.textContent = "";
    for (const name of state.timezones || []) zones.append(h("option", { value: name }));
    const banner = $("banner");
    banner.hidden = !state.error;
    banner.textContent = state.error || "";
    render();
  }

  // ---------------------------------------------------------------- calendars tab

  function field(label, control) {
    return [h("label", { text: label }), control];
  }

  function checkbox(target, key) {
    const input = h("input", { type: "checkbox" });
    input.checked = Boolean(target[key]);
    input.addEventListener("change", () => {
      target[key] = input.checked;
      updateDirty();
    });
    return input;
  }

  function textInput(target, key, options) {
    const input = h("input", {
      type: options.type || "text", maxlength: options.maxlength, autocomplete: "off", "aria-label": options.label,
    });
    input.value = target[key] || "";
    input.addEventListener("input", () => {
      target[key] = options.empty && input.value === "" ? null : input.value;
      updateDirty();
    });
    return input;
  }

  function addCalendar(type) {
    work.calendars.push({
      index: null, name: "", type, color: Object.keys(work.palette)[0], enabled: true,
      refresh_minutes: 5, emoji: null, my_email: null, show_declined: false, show_tentative: true,
      exclude: [], url_env_var: null, url_set: false, url: "",
    });
    renderCalendars();
    const names = document.querySelectorAll("#tab-calendars .name");
    names[names.length - 1].focus();
    updateDirty();
  }

  async function testFeed(calendar, button, output) {
    output.textContent = "Testing…";
    output.className = "test-result";
    button.disabled = true;
    try {
      const result = await api("POST", "/api/feed-test", {
        index: calendar.index,
        url: calendar.url || undefined,
      });
      output.textContent = result.message;
      output.className = "test-result " + (result.ok ? "ok" : "fail");
    } catch (error) {
      output.textContent = error.message;
      output.className = "test-result fail";
    } finally {
      button.disabled = false;
    }
  }

  function calendarCard(calendar) {
    const isIcs = calendar.type === "ics";
    const swatch = h("span", { class: "swatch" });
    const paintSwatch = () => {
      const color = work.palette[calendar.color];
      if (color) swatch.style.setProperty("background-color", color.bg);
    };
    paintSwatch();

    const nameInput = h("input", { type: "text", class: "name", maxlength: 60, "aria-label": "Calendar name", placeholder: "Calendar name" });
    nameInput.value = calendar.name;
    nameInput.addEventListener("input", () => {
      calendar.name = nameInput.value;
      updateDirty();
    });

    const remove = h("button", {
      type: "button", class: "danger small", text: "Delete",
      onclick: () => {
        const extra = isIcs && calendar.index !== null ? " Its saved feed URL is also removed from the .env file when you save." : "";
        if (!confirm(`Delete "${calendar.name || "this calendar"}"?${extra}`)) return;
        work.calendars.splice(work.calendars.indexOf(calendar), 1);
        renderCalendars();
        updateDirty();
      },
    });

    const select = h("select", { "aria-label": "Color" });
    const names = Object.keys(work.palette);
    if (!names.includes(calendar.color)) names.push(calendar.color);
    for (const name of names) select.append(h("option", { value: name, text: name }));
    select.value = calendar.color;
    select.addEventListener("change", () => {
      calendar.color = select.value;
      paintSwatch();
      updateDirty();
    });

    const rows = [
      field("Color", h("div", { class: "inline" }, select, swatch)),
      field("Emoji", textInput(calendar, "emoji", { maxlength: 8, empty: true, label: "Emoji" })),
      field("Enabled", checkbox(calendar, "enabled")),
    ];

    if (isIcs) {
      const refresh = h("input", { type: "number", min: 1, max: 1440, "aria-label": "Refresh minutes" });
      refresh.value = String(calendar.refresh_minutes);
      refresh.addEventListener("input", () => {
        const value = Number.parseInt(refresh.value, 10);
        if (Number.isInteger(value)) calendar.refresh_minutes = value;
        updateDirty();
      });
      const url = h("input", {
        type: "password", autocomplete: "off", spellcheck: "false", "aria-label": "Feed URL",
        placeholder: calendar.url_set ? "Saved. Leave blank to keep it." : "Paste the private calendar link",
      });
      url.addEventListener("input", () => {
        calendar.url = url.value;
        updateDirty();
      });
      const result = h("span", { class: "test-result" });
      const test = h("button", { type: "button", class: "small", text: "Test feed" });
      test.addEventListener("click", () => testFeed(calendar, test, result));
      rows.push(
        field("Refresh (minutes)", refresh),
        field("My email", textInput(calendar, "my_email", { type: "email", maxlength: 120, empty: true, label: "My email" })),
        field("Show declined", checkbox(calendar, "show_declined")),
        field("Show tentative", checkbox(calendar, "show_tentative")),
        field("Feed URL", h("div", {}, url, h("div", { class: "inline" }, test, result),
          h("p", { class: "hint", text: "Stored in the .env file on the Pi, never in config.yaml, and never shown here again." }))),
      );
    } else {
      const area = h("textarea", { "aria-label": "Holidays to hide", spellcheck: "false", placeholder: "One holiday name per line" });
      area.value = calendar.exclude.join("\n");
      area.addEventListener("input", () => {
        calendar.exclude = area.value.split("\n").map((line) => line.trim()).filter(Boolean);
        updateDirty();
      });
      rows.push(field("Hide holidays", area));
    }

    return h("article", { class: "card" },
      h("header", {}, nameInput, h("span", { class: "badge", text: isIcs ? "ICS feed" : "US holidays" }), remove),
      h("div", { class: "fields" }, rows.flat()),
    );
  }

  function renderCalendars() {
    const root = $("tab-calendars");
    root.textContent = "";
    root.append(
      h("div", { class: "toolbar" },
        h("h2", { text: "Calendars" }),
        h("span", { class: "spacer" }),
        h("button", { type: "button", text: "Add calendar", onclick: () => addCalendar("ics") }),
        h("button", { type: "button", text: "Add US holidays", onclick: () => addCalendar("us_holidays") }),
      ),
    );
    if (!work.calendars.length) root.append(h("p", { class: "empty", text: "No calendars yet. Add one above." }));
    root.append(h("div", { class: "cards" }, work.calendars.map(calendarCard)));
  }

  // ---------------------------------------------------------------- colors tab

  function colorStatus(name) {
    const shipped = server.shipped_palette[name];
    if (!shipped) return "custom";
    return KEYS.every((key) => shipped[key] === work.palette[name][key]) ? "shipped" : "edited";
  }

  const usedBy = (name) => work.calendars.filter((c) => c.color === name).map((c) => c.name || "(new calendar)");

  function colorCard(name) {
    const color = work.palette[name];
    const bar = h("div", { class: "sample-bar", text: "Spring break (multi-day bar)" });
    const confirmed = h("div", { class: "sample-chip" }, h("b", { text: "9:30 AM" }), h("span", { text: "Dentist appointment" }));
    const tentative = h("div", { class: "sample-chip tentative" }, h("b", { text: "2:00 PM" }), h("span", { text: "Maybe: coffee with Sam" }));
    const info = h("div", { class: "contrast" });
    const pickers = {};
    const texts = {};

    const contrastLine = (label, foreground, background) => {
      const ratio = contrast(foreground, background);
      const good = ratio >= 4.5;
      info.append(`${label} `, h("span", { class: good ? "pass" : "fail", text: `${ratio.toFixed(1)}:1 ${good ? "OK" : "low"}` }));
    };

    const paint = () => {
      for (const element of [bar, confirmed]) {
        element.style.setProperty("background-color", color.bg);
        element.style.setProperty("color", color.fg);
      }
      tentative.style.setProperty("background-color", color.tentative_bg);
      tentative.style.setProperty("color", color.tentative_fg);
      tentative.style.setProperty("border-left-color", color.bg);
      info.textContent = "";
      contrastLine("Text contrast", color.fg, color.bg);
      info.append("  ·  ");
      contrastLine("Tentative", color.tentative_fg, color.tentative_bg);
      updateDirty();
    };

    const setColor = (key, value) => {
      color[key] = value.toUpperCase();
      pickers[key].value = value.toLowerCase();
      texts[key].value = value.toUpperCase();
      texts[key].classList.remove("invalid");
    };

    const fields = h("div", { class: "color-fields" });
    for (const key of KEYS) {
      const picker = h("input", { type: "color", "aria-label": `${name} ${LABELS[key]}` });
      picker.value = color[key].toLowerCase();
      const text = h("input", { type: "text", maxlength: 7, "aria-label": `${name} ${LABELS[key]} hex` });
      text.value = color[key];
      pickers[key] = picker;
      texts[key] = text;
      picker.addEventListener("input", () => {
        setColor(key, picker.value);
        paint();
      });
      text.addEventListener("input", () => {
        let value = text.value.trim();
        if (value && value[0] !== "#") value = "#" + value;
        if (HEX.test(value)) {
          setColor(key, value);
          paint();
        } else {
          text.classList.add("invalid");
        }
      });
      text.addEventListener("blur", () => {
        text.value = color[key];
        text.classList.remove("invalid");
      });
      fields.append(h("label", { text: LABELS[key] }), picker, text);
    }

    const status = colorStatus(name);
    const users = usedBy(name);
    const actions = h("div", { class: "card-actions" },
      h("button", {
        type: "button", class: "small", text: "Suggest other shades",
        title: "Pick text and tentative colors from the background color",
        onclick: () => {
          const suggestion = derive(color.bg);
          for (const key of ["fg", "tentative_bg", "tentative_fg"]) setColor(key, suggestion[key]);
          paint();
        },
      }),
    );
    if (status === "edited") {
      actions.append(h("button", {
        type: "button", class: "small", text: "Reset to shipped",
        onclick: () => {
          work.palette[name] = clone(server.shipped_palette[name]);
          renderColors();
          updateDirty();
        },
      }));
    }
    if (status === "custom") {
      actions.append(h("button", {
        type: "button", class: "danger small", text: "Delete",
        disabled: users.length > 0,
        title: users.length ? `In use by: ${users.join(", ")}` : "",
        onclick: () => {
          if (!confirm(`Delete the color "${name}"?`)) return;
          delete work.palette[name];
          renderColors();
          updateDirty();
        },
      }));
    }

    const card = h("article", { class: "card" },
      h("header", {}, h("h3", { class: "name", text: name }), h("span", { class: `badge ${status === "edited" ? "modified" : ""}`, text: status }),
        users.length ? h("span", { class: "hint", text: `used by ${users.length}` }) : null),
      h("div", { class: "preview" }, bar, confirmed, tentative),
      fields, info, actions,
    );
    paint();
    return card;
  }

  function renderColors() {
    const root = $("tab-colors");
    root.textContent = "";
    const nameInput = h("input", { type: "text", maxlength: 32, placeholder: "new color name, e.g. coral", "aria-label": "New color name" });
    const basedOn = h("select", { "aria-label": "Start from" });
    for (const name of Object.keys(work.palette)) basedOn.append(h("option", { value: name, text: `start from ${name}` }));
    const add = () => {
      const name = nameInput.value.trim().toLowerCase();
      if (!NAME.test(name)) {
        setStatus("Use a lowercase name starting with a letter (letters, digits, - or _).", "error");
        return;
      }
      if (work.palette[name]) {
        setStatus(`"${name}" already exists.`, "error");
        return;
      }
      work.palette[name] = clone(work.palette[basedOn.value]);
      renderColors();
      const cards = document.querySelectorAll("#tab-colors .card");
      cards[cards.length - 1].scrollIntoView({ behavior: "smooth", block: "center" });
      updateDirty();
    };
    nameInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") add();
    });
    root.append(
      h("div", { class: "toolbar" },
        h("h2", { text: "Colors" }), h("span", { class: "spacer" }),
        nameInput, basedOn, h("button", { type: "button", class: "primary", text: "Add color", onclick: add }),
      ),
      h("p", { class: "hint", text: "Shipped colors can be edited (your version is saved separately and can be reset). Custom colors can be deleted when no calendar uses them." }),
      h("div", { class: "palette" }, Object.keys(work.palette).map(colorCard)),
    );
  }

  // ---------------------------------------------------------------- settings tab

  function settingControl(field) {
    const label = field.label;
    const current = work.settings[field.path];
    const set = (value) => {
      work.settings[field.path] = value;
      updateDirty();
    };
    if (field.kind === "bool") {
      const input = h("input", { type: "checkbox", "aria-label": label });
      input.checked = Boolean(current);
      input.addEventListener("change", () => set(input.checked));
      return input;
    }
    if (field.kind === "choice") {
      const select = h("select", { "aria-label": label });
      for (const choice of field.choices) {
        select.append(h("option", { value: choice === null ? "" : choice, text: choice === null ? "None" : choice }));
      }
      select.value = current === null || current === undefined ? "" : current;
      select.addEventListener("change", () => set(select.value === "" ? null : select.value));
      return select;
    }
    if (field.kind === "int" || field.kind === "float") {
      const input = h("input", {
        type: "number", "aria-label": label, min: field.min, max: field.max,
        step: field.kind === "float" ? "any" : 1,
      });
      input.value = current === null || current === undefined ? "" : String(current);
      input.addEventListener("input", () => {
        const value = field.kind === "float" ? Number.parseFloat(input.value) : Number.parseInt(input.value, 10);
        if (Number.isFinite(value)) set(value);
      });
      return input;
    }
    const input = h("input", {
      type: "text", "aria-label": label, maxlength: field.kind === "time" ? 5 : 200,
      autocomplete: "off", spellcheck: "false",
      placeholder: field.kind === "time" ? "HH:MM" : "",
      list: field.path === "display.timezone" ? "timezones" : null,
    });
    input.value = current === null || current === undefined ? "" : current;
    input.addEventListener("input", () => set(input.value === "" && field.nullable ? null : input.value));
    return input;
  }

  function renderSettings() {
    const root = $("tab-settings");
    root.textContent = "";
    root.append(
      h("div", { class: "toolbar" }, h("h2", { text: "Settings" })),
      h("p", { class: "hint", text: "Saving restarts the dashboard so the new settings apply. The server port and this admin page's own settings are only changed by editing config.yaml." }),
    );
    for (const [section, title] of server.settings_sections) {
      const rows = [];
      for (const field of server.settings_fields.filter((item) => item.section === section)) {
        const control = settingControl(field);
        rows.push(h("label", { text: field.label }), field.help ? h("div", {}, control, h("p", { class: "hint", text: field.help })) : control);
      }
      root.append(h("article", { class: "card settings" }, h("header", {}, h("h3", { class: "name", text: title })), h("div", { class: "fields" }, rows)));
    }
  }

  // ---------------------------------------------------------------- backgrounds tab

  const megabytes = (bytes) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  const sized = (bytes) => (bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : megabytes(bytes));
  const cap = (text) => text.charAt(0).toUpperCase() + text.slice(1);

  async function loadPhotos() {
    try {
      photos = await api("GET", "/api/backgrounds");
    } catch (error) {
      photos = { error: error.message, images: [] };
    }
    renderBackgrounds();
  }

  async function deletePhoto(image) {
    if (!confirm(`Delete the photo "${image.name}" from the Pi? This cannot be undone.`)) return;
    try {
      photos = await api("POST", "/api/backgrounds/delete", { folder: image.folder, name: image.name });
      setStatus("Photo deleted.", "ok");
    } catch (error) {
      setStatus(error.message, "error");
    }
    renderBackgrounds();
  }

  async function uploadPhotos(files, month) {
    uploading = true;
    renderBackgrounds();
    let added = 0;
    const problems = [];
    for (const [position, file] of files.entries()) {
      setStatus(`Adding photo ${position + 1} of ${files.length}…`, "");
      try {
        const query = new URLSearchParams({ name: file.name, month: month || "" });
        const response = await fetch(`/api/backgrounds/upload?${query}`, {
          method: "POST", cache: "no-store", body: file,
          headers: { "X-CSRF-Token": csrf, "Content-Type": file.type || "application/octet-stream" },
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || `Upload failed (${response.status})`);
        photos = data;
        added += 1;
      } catch (error) {
        problems.push(`${file.name}: ${error.message}`);
      }
    }
    uploading = false;
    renderBackgrounds();
    if (problems.length) setStatus(`${added} added. ${problems.join(" ")}`, "error");
    else setStatus(`${added} photo${added === 1 ? "" : "s"} added. The display picks them up on its next refresh.`, "ok");
  }

  function photoCard(image) {
    const query = new URLSearchParams({ folder: image.folder, name: image.name });
    const where = image.folder
      ? `${cap(photos.month_names[image.month - 1] || image.folder)} only`
      : "every month";
    const badges = [h("span", { class: "badge", text: where })];
    if (!image.readable) badges.push(h("span", { class: "badge modified", text: "unreadable, skipped" }));
    else if (image.in_rotation) badges.push(h("span", { class: "badge", text: "showing now" }));
    return h("article", { class: "card photo" },
      image.readable
        ? h("img", { src: `/api/background-thumb?${query}`, alt: image.name, width: 320, height: 180, loading: "lazy" })
        : h("div", { class: "no-thumb", text: "No preview" }),
      h("div", { class: "photo-name", text: image.name, title: image.name }),
      h("div", { class: "hint", text: image.readable ? `${image.width}×${image.height} · ${megabytes(image.bytes)}` : "This file cannot be read." }),
      h("div", { class: "card-actions" }, badges,
        h("button", { type: "button", class: "danger small", text: "Delete", onclick: () => deletePhoto(image) })),
    );
  }

  function renderBackgrounds() {
    const root = $("tab-backgrounds");
    root.textContent = "";
    if (photos === null) {
      root.append(h("p", { class: "hint", text: "Loading photos…" }));
      return;
    }
    if (photos.error) {
      root.append(h("h2", { text: "Backgrounds" }), h("p", { class: "banner-inline", text: photos.error }));
      return;
    }
    const picker = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", multiple: true, "aria-label": "Photos to add", disabled: uploading });
    const month = h("select", { "aria-label": "Show in", disabled: uploading || !photos.month_folders });
    month.append(h("option", { value: "", text: "Every month" }));
    photos.month_names.forEach((name, index) => month.append(h("option", { value: String(index + 1), text: `${cap(name)} only` })));
    const add = h("button", {
      type: "button", class: "primary", text: uploading ? "Adding…" : "Add photos", disabled: uploading,
      onclick: () => {
        const files = [...picker.files];
        if (!files.length) {
          setStatus("Choose one or more photos first.", "error");
          return;
        }
        uploadPhotos(files, month.value);
      },
    });
    const inRotation = photos.images.filter((image) => image.in_rotation).length;
    root.append(
      h("div", { class: "toolbar" }, h("h2", { text: "Backgrounds" }), h("span", { class: "spacer" }),
        picker, month, add),
      h("p", { class: "hint", text:
        `Folder: ${photos.folder}/ · ${photos.images.length} photo${photos.images.length === 1 ? "" : "s"}, ${inRotation} showing now · ` +
        `${sized(photos.free_bytes)} free on the Pi. Photos are added and deleted right away (no Save needed). ` +
        `Added photos are resized to at most 2400 px and saved as JPEG, which also removes location data.` +
        (photos.month_folders ? "" : " Month-only photos need “Use month folders” turned on in Settings.") }),
    );
    if (!photos.exists) root.append(h("p", { class: "hint", text: "The folder does not exist yet; adding a photo creates it." }));
    else if (!photos.images.length) root.append(h("p", { class: "empty", text: "No photos yet." }));
    root.append(h("div", { class: "photos" }, photos.images.map(photoCard)));
  }

  // ---------------------------------------------------------------- shell

  function render() {
    renderCalendars();
    renderColors();
    renderSettings();
    renderBackgrounds();
    if (photos === null && activeTab === "backgrounds") loadPhotos();
    for (const button of document.querySelectorAll(".tabs button")) {
      button.classList.toggle("active", button.dataset.tab === activeTab);
    }
    $("tab-calendars").hidden = activeTab !== "calendars";
    $("tab-colors").hidden = activeTab !== "colors";
    $("tab-settings").hidden = activeTab !== "settings";
    $("tab-backgrounds").hidden = activeTab !== "backgrounds";
    updateDirty();
  }

  function showStopped(message) {
    stopped = true;
    const banner = $("banner");
    banner.hidden = false;
    banner.textContent = message;
    $("save").disabled = true;
    $("discard").disabled = true;
    $("stop").disabled = true;
    $("timer").textContent = "Stopped";
  }

  function changedSettings() {
    const before = JSON.parse(baseline.settings);
    const changed = {};
    for (const [path, value] of Object.entries(work.settings)) {
      if (value !== before[path]) changed[path] = value;
    }
    return changed;
  }

  async function save() {
    for (const calendar of work.calendars) {
      if (!calendar.name.trim()) {
        setStatus("Every calendar needs a name.", "error");
        return;
      }
    }
    saving = true;
    $("save").disabled = true;
    setStatus("Saving…", "");
    const payload = { revision: server.revision };
    if (paletteDirty()) payload.palette = work.palette;
    if (settingsDirty()) payload.settings = changedSettings();
    if (calendarsDirty()) {
      payload.calendars = work.calendars.map((c) => ({ ...c, url: c.url || undefined }));
    }
    try {
      const state = await api("PUT", "/api/config", payload);
      saving = false;
      photos = null;
      adopt(state);
      setStatus("Saved. The dashboard reloads itself within a few seconds (on the Pi).", "ok");
    } catch (error) {
      saving = false;
      $("reload").hidden = error.status !== 409;
      updateDirty();
      setStatus(error.message, "error");
    }
  }

  async function reload() {
    try {
      $("reload").hidden = true;
      adopt(await api("GET", "/api/state"));
      setStatus("Reloaded from disk.", "ok");
    } catch (error) {
      setStatus(error.message, "error");
    }
  }

  function tick() {
    if (stopped || secondsLeft === null) {
      if (!stopped) $("timer").textContent = "No time limit";
      return;
    }
    secondsLeft = Math.max(0, secondsLeft - 1);
    const minutes = Math.floor(secondsLeft / 60);
    const seconds = String(secondsLeft % 60).padStart(2, "0");
    $("timer").textContent = `Session ends in ${minutes}:${seconds}`;
  }

  async function ping() {
    if (stopped) return;
    try {
      const result = await api("GET", "/api/ping");
      secondsLeft = result.seconds_left;
    } catch (error) {
      showStopped("The admin page has stopped (time limit reached or the connection closed). Run the admin command again to start a new session.");
    }
  }

  async function start() {
    for (const button of document.querySelectorAll(".tabs button")) {
      button.addEventListener("click", () => {
        activeTab = button.dataset.tab;
        render();
      });
    }
    $("save").addEventListener("click", save);
    $("reload").addEventListener("click", reload);
    $("discard").addEventListener("click", () => adopt(server));
    $("stop").addEventListener("click", async () => {
      if (!confirm("Stop the admin page now? Unsaved changes will be lost.")) return;
      try {
        await api("POST", "/api/shutdown", {});
      } catch (error) {
        /* the server may close before replying */
      }
      showStopped("The admin page has been stopped.");
    });
    window.addEventListener("beforeunload", (event) => {
      if (!stopped && work && (calendarsDirty() || paletteDirty() || settingsDirty())) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
    try {
      adopt(await api("GET", "/api/state"));
    } catch (error) {
      showStopped(error.message);
      return;
    }
    setInterval(tick, 1000);
    setInterval(ping, 60000);
  }

  start();
})();
