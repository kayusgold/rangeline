const HOST_NAME = "com.kayusgold.dl_grabber";

const DEFAULT_SETTINGS = {
  autoIntercept: true,
  minSizeMB: 10,
  concurrency: "auto",
  speedLimitKbps: 0,
  autoUnpack: false,
  showInPageButton: true,
  quality: "best",
  downloadDir: "~/Downloads"
};

const els = {
  hostStatus: document.getElementById("hostStatus"),
  settingsToggle: document.getElementById("settingsToggle"),
  settingsDrawer: document.getElementById("settingsDrawer"),
  settingsSummary: document.getElementById("settingsSummary"),
  autoIntercept: document.getElementById("autoIntercept"),
  minSizeMB: document.getElementById("minSizeMB"),
  concurrency: document.getElementById("concurrency"),
  speedLimitKbps: document.getElementById("speedLimitKbps"),
  quality: document.getElementById("quality"),
  autoUnpack: document.getElementById("autoUnpack"),
  showInPageButton: document.getElementById("showInPageButton"),
  downloadDir: document.getElementById("downloadDir"),
  addForm: document.getElementById("addForm"),
  urlInput: document.getElementById("urlInput"),
  grabTabBtn: document.getElementById("grabTabBtn"),
  probeQualitiesBtn: document.getElementById("probeQualitiesBtn"),
  qualityPicker: document.getElementById("qualityPicker"),
  clearBtn: document.getElementById("clearBtn"),
  swapBanner: document.getElementById("swapBanner"),
  swapText: document.getElementById("swapText"),
  swapForm: document.getElementById("swapForm"),
  swapUrlInput: document.getElementById("swapUrlInput"),
  cancelSwapBtn: document.getElementById("cancelSwapBtn"),
  downloadsList: document.getElementById("downloadsList")
};

const openDetailsGids = new Set();

function formatBytes(num) {
  if (!num || num <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = num;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return idx === 0 ? `${Math.round(val)} B` : `${val.toFixed(2)} ${units[idx]}`;
}

function formatDuration(sec) {
  if (!Number.isFinite(sec) || sec <= 0 || sec > 99 * 3600) return "--:--";
  const total = Math.floor(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
}

async function sendHost(payload) {
  return await chrome.runtime.sendNativeMessage(HOST_NAME, payload);
}

function updateSummaryLine() {
  const minTxt = Number(els.minSizeMB.value) === 0 ? "All files" : `≥${els.minSizeMB.value} MB`;
  const concTxt = els.concurrency.value === "auto" ? "Auto" : `${els.concurrency.value}x`;
  const capVal = Number(els.speedLimitKbps.value || 0);
  const capTxt = capVal === 0 ? "Unlimited" : `${Math.round(capVal / 1024)} MB/s`;
  const dirTxt = els.downloadDir.value.trim() || "~/Downloads";
  els.settingsSummary.textContent = `${concTxt} · ${minTxt} · ${capTxt} · ${dirTxt}`;
}

async function loadSettings() {
  const data = await chrome.storage.local.get(DEFAULT_SETTINGS);
  const s = { ...DEFAULT_SETTINGS, ...data };
  els.autoIntercept.checked = Boolean(s.autoIntercept);
  els.minSizeMB.value = String(s.minSizeMB);
  els.concurrency.value = String(s.concurrency);
  els.speedLimitKbps.value = String(s.speedLimitKbps || 0);
  els.quality.value = s.quality || "best";
  els.autoUnpack.checked = Boolean(s.autoUnpack);
  els.showInPageButton.checked = Boolean(s.showInPageButton);
  els.downloadDir.value = s.downloadDir;
  updateSummaryLine();
}

async function saveSettings() {
  await chrome.storage.local.set({
    autoIntercept: els.autoIntercept.checked,
    minSizeMB: Number(els.minSizeMB.value),
    concurrency: els.concurrency.value === "auto" ? "auto" : Number(els.concurrency.value),
    speedLimitKbps: Number(els.speedLimitKbps.value || 0),
    quality: els.quality.value || "best",
    autoUnpack: els.autoUnpack.checked,
    showInPageButton: els.showInPageButton.checked,
    downloadDir: els.downloadDir.value.trim() || "~/Downloads"
  });
  updateSummaryLine();
}

async function startRefreshLink(item) {
  let refererHost = "";
  let urlHost = "";
  try {
    if (item.referer) refererHost = new URL(item.referer).hostname;
  } catch {
    refererHost = "";
  }
  try {
    if (item.url) urlHost = new URL(item.url).hostname;
  } catch {
    urlHost = "";
  }

  let tabId = null;
  const sameDomain =
    refererHost &&
    urlHost &&
    (refererHost === urlHost ||
      urlHost.endsWith("." + refererHost) ||
      refererHost.split(".").slice(-2).join(".") === urlHost.split(".").slice(-2).join("."));
  if (item.referer && sameDomain) {
    const tab = await chrome.tabs.create({ url: item.referer });
    tabId = tab.id;
  }

  await chrome.storage.local.set({
    pendingSwap: {
      gid: item.gid,
      filename: item.filename,
      refererHost: sameDomain ? refererHost : "",
      tabId,
      expiresAt: Date.now() + 5 * 60 * 1000
    }
  });
  await updateSwapBanner();
  els.swapUrlInput.focus();
}

function renderDownloads(items) {
  // Never blow away the DOM while a ⋮ popover menu is open
  if (document.querySelector(".card-menu:popover-open")) {
    return;
  }

  if (!items || items.length === 0) {
    els.downloadsList.innerHTML = `<div class="empty">No active or recent downloads.</div>`;
    chrome.action.setBadgeText({ text: "" });
    return;
  }

  const activeCount = items.filter((i) => i.status === "active" || i.status === "waiting").length;
  chrome.action.setBadgeText({ text: activeCount > 0 ? String(activeCount) : "" });
  chrome.action.setBadgeBackgroundColor({ color: "#16BCE8" });

  els.downloadsList.innerHTML = "";
  for (const item of items) {
    const pct = item.totalLength > 0 ? Math.min(100, (item.completedLength / item.totalLength) * 100) : 0;
    const eta =
      item.status === "active" && item.totalLength > 0 && item.downloadSpeed > 0
        ? formatDuration((item.totalLength - item.completedLength) / item.downloadSpeed)
        : "--:--";

    const card = document.createElement("div");
    card.className = "card";

    const speedText =
      item.status === "active"
        ? `${formatBytes(item.downloadSpeed)}/s · ${item.connections || 0}x · ETA ${eta}`
        : item.status === "error"
          ? "Failed"
          : item.status;
    const sizeText = `${formatBytes(item.completedLength)} / ${item.totalLength > 0 ? formatBytes(item.totalLength) : "?"}`;

    const menuId = `menu-${item.gid}`;
    const trigId = `trig-${item.gid}`;

    // Header row: filename + badge + 1 primary button + ⋮ overflow trigger
    const top = document.createElement("div");
    top.className = "card-top";

    const nameEl = document.createElement("div");
    nameEl.className = "filename";
    nameEl.title = item.filename;
    nameEl.textContent = item.filename;

    const badge = document.createElement("span");
    badge.className = `badge ${item.status}`;
    badge.textContent = item.status;

    const controls = document.createElement("div");
    controls.className = "card-controls";

    // Single primary action button
    const primaryBtn = document.createElement("button");
    primaryBtn.className = "btn-sm";
    primaryBtn.type = "button";

    if (item.status === "active" || item.status === "waiting") {
      primaryBtn.textContent = "Pause";
      primaryBtn.addEventListener("click", async () => {
        await sendHost({ action: "pause", gid: item.gid });
        await refreshStatus();
      });
      controls.appendChild(primaryBtn);
    } else if (item.status === "paused") {
      primaryBtn.textContent = "Resume";
      primaryBtn.addEventListener("click", async () => {
        await sendHost({ action: "resume", gid: item.gid });
        await refreshStatus();
      });
      controls.appendChild(primaryBtn);
    } else if (item.status === "error") {
      primaryBtn.textContent = item.expired ? "Refresh" : "Retry";
      primaryBtn.addEventListener("click", async () => {
        if (item.expired) {
          await startRefreshLink(item);
        } else {
          await sendHost({ action: "resume", gid: item.gid });
          await refreshStatus();
        }
      });
      controls.appendChild(primaryBtn);
    } else if (item.status === "complete") {
      primaryBtn.textContent = "Finder";
      primaryBtn.addEventListener("click", async () => {
        await sendHost({ action: "open_folder", path: item.path, dir: item.dir });
      });
      controls.appendChild(primaryBtn);
    }

    // ⋮ Overflow Menu Trigger (native commandfor + popover="auto")
    const dotsBtn = document.createElement("button");
    dotsBtn.id = trigId;
    dotsBtn.className = "btn-dots";
    dotsBtn.type = "button";
    dotsBtn.setAttribute("aria-haspopup", "menu");
    dotsBtn.setAttribute("aria-expanded", "false");
    dotsBtn.setAttribute("commandfor", menuId);
    dotsBtn.setAttribute("command", "toggle-popover");
    dotsBtn.title = "More actions";
    dotsBtn.textContent = "⋮";
    controls.appendChild(dotsBtn);

    const popover = document.createElement("div");
    popover.id = menuId;
    popover.className = "card-menu";
    popover.setAttribute("popover", "auto");
    popover.addEventListener("toggle", (e) => {
      dotsBtn.setAttribute("aria-expanded", e.newState === "open" ? "true" : "false");
    });

    // Fallback for browsers (e.g. Firefox) without native `commandfor`
    if (!("commandForElement" in HTMLButtonElement.prototype)) {
      dotsBtn.addEventListener("click", () => {
        if (typeof popover.togglePopover === "function") {
          popover.togglePopover();
        }
      });
    }

    const menuList = document.createElement("div");
    menuList.className = "menu-list";
    menuList.setAttribute("focusgroup", "menu nomemory");
    menuList.setAttribute("aria-labelledby", trigId);

    const addMenuItem = (label, onClick, danger = false) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = danger ? "menu-item danger" : "menu-item";
      btn.textContent = label;
      btn.addEventListener("click", async () => {
        popover.hidePopover();
        await onClick();
      });
      menuList.appendChild(btn);
    };

    if (item.status === "error" && !item.expired) {
      addMenuItem("Refresh Link", () => startRefreshLink(item));
    } else if (item.status === "error" && item.expired) {
      addMenuItem("Retry Same URL", async () => {
        await sendHost({ action: "resume", gid: item.gid });
        await refreshStatus();
      });
    }

    if (item.url) {
      addMenuItem("Copy URL", async () => {
        try {
          await navigator.clipboard.writeText(item.url);
        } catch {
          // ignore
        }
      });
    }

    if (item.gid || item.url) {
      addMenuItem("Open Terminal TUI", () =>
        sendHost({ action: "open_terminal", gid: item.gid, url: item.url, dir: item.dir })
      );
    }

    if (item.status === "complete") {
      if (!item.sha256) {
        addMenuItem("Verify SHA-256", async () => {
          await sendHost({ action: "verify", gid: item.gid });
          await refreshStatus();
        });
      }
      if (/\.(zip|rar|tar|tgz|tar\.gz|tar\.bz2|tar\.xz)$/i.test(item.filename)) {
        addMenuItem("Unpack Archive", async () => {
          await sendHost({ action: "unpack", gid: item.gid });
          await refreshStatus();
        });
      }
    } else {
      addMenuItem("Show in Finder", () =>
        sendHost({ action: "open_folder", path: item.path, dir: item.dir })
      );
    }

    const sep = document.createElement("div");
    sep.className = "menu-sep";
    menuList.appendChild(sep);

    addMenuItem(
      "Remove",
      async () => {
        openDetailsGids.delete(item.gid);
        await sendHost({ action: "remove", gid: item.gid });
        await refreshStatus();
      },
      true
    );

    popover.appendChild(menuList);
    controls.appendChild(popover);

    top.appendChild(nameEl);
    top.appendChild(badge);
    top.appendChild(controls);
    card.appendChild(top);

    // Progress bar + meta row
    const track = document.createElement("div");
    track.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = `progress-fill ${item.status === "complete" ? "complete" : ""}`;
    fill.style.width = `${pct.toFixed(1)}%`;
    track.appendChild(fill);
    card.appendChild(track);

    const meta = document.createElement("div");
    meta.className = "meta-row";
    meta.innerHTML = `<span>${sizeText} (${pct.toFixed(1)}%)</span><span>${speedText}</span>`;
    card.appendChild(meta);

    // Collapsible details if error, sha256, or unpackStatus exists
    if (item.errorMessage || item.sha256 || item.unpackStatus) {
      const det = document.createElement("details");
      det.className = "card-details";
      if (openDetailsGids.has(item.gid) || item.status === "error") {
        det.open = true;
      }
      det.addEventListener("toggle", () => {
        if (det.open) openDetailsGids.add(item.gid);
        else openDetailsGids.delete(item.gid);
      });

      const sum = document.createElement("summary");
      sum.textContent = item.errorMessage ? "Error details" : "Details";
      det.appendChild(sum);

      const body = document.createElement("div");
      body.className = "details-body";
      if (item.errorMessage) {
        const errDiv = document.createElement("div");
        errDiv.className = "err-text";
        errDiv.textContent = item.errorMessage;
        body.appendChild(errDiv);
      }
      if (item.sha256) {
        const hashDiv = document.createElement("div");
        hashDiv.textContent = `SHA-256: ${item.sha256}`;
        body.appendChild(hashDiv);
      }
      if (item.unpackStatus) {
        const upDiv = document.createElement("div");
        upDiv.textContent = item.unpackStatus;
        body.appendChild(upDiv);
      }
      det.appendChild(body);
      card.appendChild(det);
    }

    els.downloadsList.appendChild(card);
  }
}

async function updateSwapBanner() {
  const { pendingSwap } = await chrome.storage.local.get("pendingSwap");
  if (pendingSwap && pendingSwap.gid && Date.now() < pendingSwap.expiresAt) {
    els.swapText.textContent = `Waiting for refreshed link: ${pendingSwap.filename || pendingSwap.gid}`;
    els.swapBanner.classList.remove("hidden");
  } else {
    if (pendingSwap) await chrome.storage.local.remove("pendingSwap");
    els.swapBanner.classList.add("hidden");
  }
}

async function refreshStatus() {
  await updateSwapBanner();
  try {
    const resp = await sendHost({ action: "status" });
    if (resp && resp.ok) {
      els.hostStatus.textContent = "Connected · Rangeline";
      els.hostStatus.className = "status-pill online";
      renderDownloads(resp.items || []);
    } else {
      els.hostStatus.textContent = "Host Error";
      els.hostStatus.className = "status-pill offline";
    }
  } catch {
    els.hostStatus.textContent = "Host Not Installed";
    els.hostStatus.className = "status-pill offline";
    els.downloadsList.innerHTML = `<div class="empty">Run <code>install_host.py</code> to connect Rangeline.</div>`;
  }
}

els.settingsToggle.addEventListener("click", () => {
  const isHidden = els.settingsDrawer.classList.toggle("hidden");
  els.settingsToggle.setAttribute("aria-expanded", String(!isHidden));
});

els.autoIntercept.addEventListener("change", saveSettings);
els.minSizeMB.addEventListener("change", saveSettings);
els.concurrency.addEventListener("change", async () => {
  await saveSettings();
  const conc = els.concurrency.value === "auto" ? "auto" : Number(els.concurrency.value);
  try {
    await sendHost({ action: "set_concurrency", concurrency: conc });
    await refreshStatus();
  } catch {
    // ignore if host offline
  }
});
els.speedLimitKbps.addEventListener("change", async () => {
  await saveSettings();
  try {
    await sendHost({ action: "set_speed_limit", kbps: Number(els.speedLimitKbps.value || 0) });
  } catch {
    // ignore if host offline
  }
});
els.quality.addEventListener("change", saveSettings);
els.autoUnpack.addEventListener("change", saveSettings);
els.showInPageButton.addEventListener("change", saveSettings);
els.downloadDir.addEventListener("change", saveSettings);

async function enqueueUrlFromPopup(url, cookies = "", referer = "", qualityOverride = null) {
  await saveSettings();
  await sendHost({
    action: "enqueue",
    url,
    dir: els.downloadDir.value.trim() || "~/Downloads",
    concurrency: els.concurrency.value === "auto" ? "auto" : Number(els.concurrency.value),
    autoUnpack: els.autoUnpack.checked,
    quality: qualityOverride || els.quality.value || "best",
    cookies,
    referer
  });
  await refreshStatus();
}

els.addForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = els.urlInput.value.trim();
  if (!url) return;
  els.urlInput.value = "";
  els.qualityPicker.classList.add("hidden");
  await enqueueUrlFromPopup(url);
});

els.grabTabBtn.addEventListener("click", async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.url || (!tab.url.startsWith("http://") && !tab.url.startsWith("https://"))) {
    return;
  }
  let cookies = "";
  try {
    const list = await chrome.cookies.getAll({ url: tab.url });
    cookies = list.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch {
    cookies = "";
  }
  els.qualityPicker.classList.add("hidden");
  await enqueueUrlFromPopup(tab.url, cookies, tab.url);
});

els.probeQualitiesBtn.addEventListener("click", async () => {
  let targetUrl = els.urlInput.value.trim();
  let referer = "";
  if (!targetUrl) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab && tab.url && (tab.url.startsWith("http://") || tab.url.startsWith("https://"))) {
      targetUrl = tab.url;
      referer = tab.url;
    }
  }
  if (!targetUrl) return;

  els.qualityPicker.classList.remove("hidden");
  els.qualityPicker.innerHTML = `<div class="quality-picker-title">Detecting available qualities…</div>`;

  let cookies = "";
  try {
    const list = await chrome.cookies.getAll({ url: targetUrl });
    cookies = list.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch {
    cookies = "";
  }

  try {
    const resp = await sendHost({
      action: "probe_formats",
      url: targetUrl,
      cookies,
      referer,
      userAgent: navigator.userAgent
    });
    if (!resp || !resp.ok || !resp.formats) {
      els.qualityPicker.innerHTML = `<div class="quality-picker-title">${(resp && resp.error) || "Could not detect qualities"}</div>`;
      return;
    }
    els.qualityPicker.innerHTML = "";
    const titleEl = document.createElement("div");
    titleEl.className = "quality-picker-title";
    titleEl.textContent = resp.title || targetUrl;
    els.qualityPicker.appendChild(titleEl);

    for (const f of resp.formats) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn-sm";
      const sz = f.size > 0 ? ` (${formatBytes(f.size)})` : "";
      btn.textContent = `${f.label}${sz}`;
      btn.addEventListener("click", async () => {
        els.qualityPicker.classList.add("hidden");
        els.urlInput.value = "";
        await enqueueUrlFromPopup(targetUrl, cookies, referer, f.id);
      });
      els.qualityPicker.appendChild(btn);
    }
  } catch {
    els.qualityPicker.innerHTML = `<div class="quality-picker-title">Host unavailable</div>`;
  }
});

els.clearBtn.addEventListener("click", async () => {
  await sendHost({ action: "clear_completed" });
  await refreshStatus();
});

els.cancelSwapBtn.addEventListener("click", async () => {
  await chrome.storage.local.remove("pendingSwap");
  els.swapUrlInput.value = "";
  await updateSwapBanner();
});

els.swapForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const newUrl = els.swapUrlInput.value.trim();
  if (!newUrl) return;
  const { pendingSwap } = await chrome.storage.local.get("pendingSwap");
  if (!pendingSwap || !pendingSwap.gid) return;
  await sendHost({ action: "swap_url", gid: pendingSwap.gid, url: newUrl });
  await chrome.storage.local.remove("pendingSwap");
  els.swapUrlInput.value = "";
  await updateSwapBanner();
  await refreshStatus();
});

(async () => {
  await loadSettings();
  await refreshStatus();
  setInterval(refreshStatus, 750);
})();
