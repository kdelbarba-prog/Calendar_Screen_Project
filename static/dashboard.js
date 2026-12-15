(() => {
  "use strict";

  const root = document.getElementById("dashboard");
  if (!root) return;

  const config = window.DASHBOARD_CONFIG || {};
  const timezone = config.timezone || root.dataset.timezone || "UTC";
  const calendarPanel = document.getElementById("calendar-panel");
  const weatherPanel = document.getElementById("weather-panel");
  const offlineIndicator = document.getElementById("offline-indicator");
  const clockElement = document.getElementById("clock");
  const dateElement = document.getElementById("date-label");
  const backgroundElement = document.querySelector(".background-image");
  const iconPath = (key) => `static/icons/${encodeURIComponent(key)}.svg`;

  const whole = (value) =>
    value === null || value === undefined || Number.isNaN(Number(value)) ? "--" : String(Math.round(Number(value)));

  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };

  const paletteFor = (data, name) => (data.palette && data.palette[name]) || {
    bg: "#455A64",
    fg: "#FFFFFF",
    tentative_bg: "#CFD8DC",
    tentative_fg: "#1F292D",
  };

  // Chips can be hidden ("trimmed") to keep the minimum number of weeks on screen.
  function resetTrimmedChips() {
    calendarPanel.querySelectorAll(".event-chip.is-trimmed").forEach((chip) => chip.classList.remove("is-trimmed"));
    calendarPanel.querySelectorAll(".more-count.is-synthetic").forEach((node) => node.remove());
    calendarPanel.querySelectorAll(".chip-cell").forEach((cell) => {
      const more = cell.querySelector(".more-count");
      if (more && more.dataset.baseCount !== undefined) more.textContent = `+${more.dataset.baseCount} more`;
      cell.dataset.trimmed = "0";
    });
  }

  function trimOneChip(cell) {
    const shown = [...cell.querySelectorAll(".event-chip:not(.is-trimmed)")];
    if (shown.length <= 1) return false;
    shown[shown.length - 1].classList.add("is-trimmed");
    const trimmed = Number(cell.dataset.trimmed || 0) + 1;
    cell.dataset.trimmed = String(trimmed);
    let more = cell.querySelector(".more-count");
    if (!more) {
      more = element("div", "more-count is-synthetic");
      more.dataset.baseCount = "0";
      cell.append(more);
    } else if (more.dataset.baseCount === undefined) {
      more.dataset.baseCount = (more.textContent.match(/\d+/) || ["0"])[0];
    }
    more.textContent = `+${Number(more.dataset.baseCount) + trimmed} more`;
    return true;
  }

  function fitRenderedWeeks() {
    const weeks = [...calendarPanel.querySelectorAll(".week-grid")];
    if (!weeks.length) return;

    // Measure natural (unstretched, untrimmed) heights first.
    calendarPanel.classList.add("is-measuring");
    resetTrimmedChips();
    weeks.forEach((week) => week.classList.remove("is-hidden"));
    const styles = getComputedStyle(calendarPanel);
    const availableHeight = calendarPanel.clientHeight
      - parseFloat(styles.paddingTop)
      - parseFloat(styles.paddingBottom)
      - (calendarPanel.querySelector(".weekday-row")?.getBoundingClientRect().height || 0);
    const minWeeks = Math.min(weeks.length, Math.max(1, Number(config.minWeeks) || 1));

    let usedHeight = 0;
    let visibleCount = 0;
    for (const week of weeks) {
      const actualHeight = week.getBoundingClientRect().height;
      if (visibleCount >= minWeeks && usedHeight + actualHeight > availableHeight) break;
      usedHeight += actualHeight;
      visibleCount += 1;
    }
    weeks.slice(visibleCount).forEach((week) => week.classList.add("is-hidden"));

    // If the minimum number of weeks does not fit, hide chips behind "+N more" until it does.
    const visibleWeeks = weeks.slice(0, visibleCount);
    for (let guard = 0; guard < 300; guard += 1) {
      const total = visibleWeeks.reduce((sum, week) => sum + week.getBoundingClientRect().height, 0);
      if (total <= availableHeight) break;
      const tallestWeek = visibleWeeks.reduce((best, week) =>
        week.getBoundingClientRect().height > best.getBoundingClientRect().height ? week : best);
      const cells = [...tallestWeek.querySelectorAll(".chip-cell")].sort(
        (a, b) => b.getBoundingClientRect().height - a.getBoundingClientRect().height);
      if (!cells.some((cell) => trimOneChip(cell))) break;
    }

    // Weeks now stretch (flex-grow) to fill whatever height is left, so no empty band remains.
    calendarPanel.classList.remove("is-measuring");
  }

  // The clock keeps its digits and its AM/PM suffix in separate nodes so the suffix can be smaller.
  const clockDigits = document.createTextNode(clockElement.textContent);
  const clockSuffix = element("span", "ampm", "");
  clockElement.replaceChildren(clockDigits, clockSuffix);

  function updateClock() {
    const now = new Date();
    const showSeconds = config.clockSeconds !== false;
    const hour12 = config.hour12 !== false;
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: timezone,
      hour: hour12 ? "numeric" : "2-digit",
      minute: "2-digit",
      ...(showSeconds ? { second: "2-digit" } : {}),
      hourCycle: hour12 ? "h12" : "h23",
    }).formatToParts(now);
    const pick = (type) => (parts.find((part) => part.type === type) || {}).value || "";
    const digits = [pick("hour"), pick("minute"), ...(showSeconds ? [pick("second")] : [])].join(":");
    const suffix = hour12 ? pick("dayPeriod").toUpperCase() : "";
    if (clockDigits.data !== digits) clockDigits.data = digits;
    if (clockSuffix.textContent !== suffix) clockSuffix.textContent = suffix;
    const dateText = new Intl.DateTimeFormat("en-US", {
      timeZone: timezone,
      weekday: "long",
      month: "long",
      day: "numeric",
      year: "numeric",
    }).format(now);
    if (dateElement.textContent !== dateText) dateElement.textContent = dateText;
    applyNightTheme(window.currentDashboardData);
  }

  function applyNightTheme(data) {
    const theme = data && data.theme;
    if (!theme || !theme.night_enabled) {
      document.body.classList.remove("night-theme");
      return;
    }
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: timezone,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date());
    const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
    const current = Number(values.hour) * 60 + Number(values.minute);
    const toMinutes = (value) => {
      const [hour, minute] = String(value || "00:00").split(":").map(Number);
      return hour * 60 + minute;
    };
    const start = toMinutes(theme.night_start);
    const end = toMinutes(theme.night_end);
    const night = start > end
      ? current >= start || current < end
      : current >= start && current < end;
    document.body.classList.toggle("night-theme", night);
  }

  function renderWeather(data) {
    weatherPanel.replaceChildren();
    const weather = data.weather;
    if (!weather) {
      weatherPanel.append(element("div", "weather-empty", "Weather unavailable"));
      return;
    }

    const currentRow = element("div", "weather-current");
    const icon = element("img", "weather-icon current-icon");
    icon.src = iconPath(weather.current.icon_key);
    icon.alt = "";
    const reading = element("div", "current-reading");
    const temperature = element("span", "current-temperature", `${Math.round(weather.current.temp)}°`);
    const condition = element("span", "current-condition", weather.current.condition);
    reading.append(temperature, condition);
    const summary = element("div", "today-summary");
    const hi = whole(weather.today.hi);
    const lo = whole(weather.today.lo);
    const precip = whole(weather.today.precip_chance);
    summary.append(
      element("span", "", `Today ${hi}° / ${lo}°`),
      element("span", "", `${precip}% precip`),
    );
    currentRow.append(icon, reading);
    weatherPanel.append(currentRow, summary);

  }

  function renderCalendar(data) {
    calendarPanel.querySelectorAll(".week-grid, .calendar-empty").forEach((node) => node.remove());
    const calendar = data.calendar;
    if (!calendar || !Array.isArray(calendar.weeks) || calendar.weeks.length === 0) {
      calendarPanel.prepend(element("div", "calendar-empty", "No calendar events"));
      return;
    }

    const staleSources = new Map(
      ((data.status && data.status.sources) || [])
        .filter((source) => source.kind === "calendar" && source.state !== "ok")
        .map((source) => [String(source.id), String(source.name)]),
    );
    const statusPanel = document.getElementById("calendar-status");
    statusPanel.replaceChildren();
    staleSources.forEach((sourceName, sourceId) => {
      const chip = element("span", "stale-source");
      chip.dataset.source = sourceId;
      chip.title = `${sourceName} data may be stale`;
      chip.append(element("span", "stale-dot"));
      chip.append(document.createTextNode(sourceName));
      statusPanel.append(chip);
    });

    const forecasts = new Map(
      ((data.weather && data.weather.daily) || []).map((item) => [String(item.date), item]),
    );
    calendar.weeks.forEach((week) => {
      const weekGrid = element("section", "week-grid");
      const laneCount = Number(week.lanes) || 0;
      weekGrid.style.setProperty("--lanes", laneCount);
      // Spell the rows out so the grid stays valid with zero bar lanes (repeat(0, ...) is invalid).
      weekGrid.style.gridTemplateRows =
        `var(--date-row-height) auto${" var(--lane-height)".repeat(laneCount)} 1fr`;
      weekGrid.setAttribute("aria-label", `Week beginning ${week.start}`);

      const backgrounds = element("div", "day-backgrounds");
      backgrounds.setAttribute("aria-hidden", "true");
      const monthParity = (day) => (Number(String(day.date).slice(5, 7)) % 2 ? "month-odd" : "month-even");
      week.days.forEach((day, index) => {
        const background = element("div", `day-background ${monthParity(day)}`);
        background.style.gridColumn = String(index + 1);
        background.style.gridRow = `1 / span ${laneCount + 3}`;
        backgrounds.append(background);
      });
      weekGrid.append(backgrounds);

      week.days.forEach((day, index) => {
        const dateCell = element("div", `date-cell ${monthParity(day)}${day.is_today ? " is-today" : ""}`);
        dateCell.style.gridColumn = String(index + 1);
        dateCell.style.gridRow = "1";
        dateCell.append(element("span", "date-number", String(day.date).slice(-2)));
        if (day.is_first_of_month) {
          const month = new Intl.DateTimeFormat("en-US", {
            month: "short",
            timeZone: "UTC",
          }).format(new Date(`${String(day.date)}T12:00:00Z`));
          dateCell.append(element("span", "month-marker", month));
        }
        const forecast = forecasts.get(String(day.date));
        if (forecast && !day.is_today) {
          const forecastElement = element("span", "day-forecast");
          forecastElement.setAttribute(
            "aria-label",
            `Forecast ${whole(forecast.hi)} high, ${whole(forecast.lo)} low`,
          );
          const forecastIcon = element("img");
          forecastIcon.src = iconPath(forecast.icon_key);
          forecastIcon.alt = "";
          const values = element("span", "day-forecast-values");
          values.append(
            element(
              "span",
              "",
              `${whole(forecast.hi)}°/${whole(forecast.lo)}°`,
            ),
            element(
              "span",
              "",
              `${whole(forecast.precip_chance)}% precip`,
            ),
          );
          forecastElement.append(forecastIcon, values);
          dateCell.append(forecastElement);
        }
        weekGrid.append(dateCell);
      });

      (week.bars || []).forEach((bar) => {
        const palette = paletteFor(data, bar.calendar);
        const barElement = element(
          "div",
          `event-bar status-${bar.status}${bar.continues_left ? " continues-left" : ""}${bar.continues_right ? " continues-right" : ""}`,
        );
        barElement.dataset.calendar = bar.calendar;
        barElement.style.setProperty("--bar-bg", palette.bg);
        barElement.style.setProperty("--bar-fg", palette.fg);
        barElement.style.gridColumn = `${bar.col_start + 1} / span ${bar.col_span}`;
        barElement.style.gridRow = String(bar.lane + 3);
        barElement.append(element("span", "bar-title", bar.title));
        weekGrid.append(barElement);
      });

      week.days.forEach((day, index) => {
        const pinned = (day.chips || []).filter((chip) => chip.pinned);
        if (pinned.length) {
          const holidayCell = element("div", "holiday-cell");
          holidayCell.style.gridColumn = String(index + 1);
          holidayCell.style.gridRow = "2";
          pinned.forEach((chip) => {
            const palette = paletteFor(data, chip.calendar);
            const chipElement = element("div", `event-chip status-${chip.status}`);
            chipElement.dataset.calendar = chip.calendar;
            chipElement.style.setProperty("--chip-bg", palette.bg);
            chipElement.style.setProperty("--chip-fg", palette.fg);
            chipElement.style.setProperty("--tentative-border", palette.bg);
            chipElement.append(element("span", "chip-title", chip.title));
            holidayCell.append(chipElement);
          });
          weekGrid.append(holidayCell);
        }
        const cell = element("div", "chip-cell");
        cell.style.gridColumn = String(index + 1);
        const firstRow = (week.bars || []).reduce(
          (row, bar) =>
            bar.col_start <= index && index < bar.col_start + bar.col_span
              ? Math.max(row, bar.lane + 4)
              : row,
          3,
        );
        cell.style.gridRow = `${firstRow} / ${laneCount + 4}`;
        (day.chips || []).filter((chip) => !chip.pinned).forEach((chip) => {
          const palette = paletteFor(data, chip.calendar);
          const tentative = chip.status === "tentative";
          const chipElement = element("div", `event-chip status-${chip.status}`);
          chipElement.dataset.calendar = chip.calendar;
          chipElement.style.setProperty("--chip-bg", tentative ? palette.tentative_bg : palette.bg);
          chipElement.style.setProperty("--chip-fg", tentative ? palette.tentative_fg : palette.fg);
          chipElement.style.setProperty("--tentative-border", palette.bg);
          if (chip.time_label) chipElement.append(element("span", "chip-time", chip.time_label));
          chipElement.append(element("span", "chip-title", chip.title));
          if (chip.location) chipElement.append(element("span", "chip-location", chip.location));
          cell.append(chipElement);
        });
        if (day.more_count) {
          const more = element("div", "more-count", `+${day.more_count} more`);
          more.dataset.baseCount = String(day.more_count);
          cell.append(more);
        }
        weekGrid.append(cell);
      });
      calendarPanel.insertBefore(weekGrid, statusPanel);
    });
    fitRenderedWeeks();
  }

  function updateDashboard(data) {
    if (!data || typeof data !== "object") return;
    window.currentDashboardData = data;
    renderWeather(data);
    renderCalendar(data);
    offlineIndicator.classList.toggle("is-hidden", !(data.status && data.status.offline));
    applyNightTheme(data);
  }

  let dataFailures = 0;

  async function pollData() {
    try {
      const response = await fetch(`data.json?ts=${Date.now()}`, { cache: "no-store" });
      if (!response.ok) throw new Error(`data.json returned ${response.status}`);
      updateDashboard(await response.json());
      dataFailures = 0;
    } catch (error) {
      dataFailures += 1;
      console.warn(`data.json poll failed (${dataFailures} in a row):`, error);
      // One missed poll is common (re-render, Wi-Fi blip); only flag offline on repeated failures.
      if (dataFailures >= 2) offlineIndicator.classList.remove("is-hidden");
    }
    await pollClientConfig();
  }

  // The page is never reloaded, so new background images, month folders, and settings arrive here.
  async function pollClientConfig() {
    try {
      const response = await fetch(`client.json?ts=${Date.now()}`, { cache: "no-store" });
      if (!response.ok) return;
      const next = await response.json();
      const backgroundsChanged =
        JSON.stringify(next.backgrounds) !== JSON.stringify(config.backgrounds)
        || next.backgroundChangeMinutes !== config.backgroundChangeMinutes;
      const weeksChanged = next.minWeeks !== config.minWeeks;
      Object.assign(config, next);
      if (backgroundsChanged) rotateBackground();
      if (weeksChanged) fitRenderedWeeks();
    } catch (_error) {
      // Keep the current settings; data.json polling already reports connectivity problems.
    }
  }

  let backgroundTimer = null;
  let currentBackground = null;

  function rotateBackground() {
    if (backgroundTimer !== null) {
      window.clearInterval(backgroundTimer);
      backgroundTimer = null;
    }
    const backgrounds = config.backgrounds || [];
    if (!backgroundElement) return;
    if (backgrounds.length === 0) {
      currentBackground = null;
      backgroundElement.style.backgroundImage = "";
      return;
    }
    // Random pick that never repeats the image on screen (when there is more than one).
    const change = () => {
      const choices = backgrounds.length > 1
        ? backgrounds.filter((url) => url !== currentBackground)
        : backgrounds;
      currentBackground = choices[Math.floor(Math.random() * choices.length)];
      backgroundElement.style.backgroundImage = `url("${currentBackground}")`;
    };
    if (currentBackground === null || !backgrounds.includes(currentBackground)) change();
    backgroundTimer = window.setInterval(change, Math.max(1, Number(config.backgroundChangeMinutes) || 60) * 60000);
  }

  function scheduleClock() {
    updateClock();
    window.setInterval(updateClock, 1000);
  }

  scheduleClock();
  rotateBackground();
  pollData();
  window.setInterval(pollData, 60000);
  window.addEventListener("resize", fitRenderedWeeks);
  if ("ResizeObserver" in window) {
    new ResizeObserver(fitRenderedWeeks).observe(calendarPanel);
  }
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(fitRenderedWeeks);
  }
})();
