const HOST_NAME = "com.kayusgold.dl_grabber";

const DEFAULT_SETTINGS = {
  autoIntercept: true,
  minSizeMB: 10,
  concurrency: "auto",
  speedLimitKbps: 0,
  autoUnpack: false,
  downloadDir: "~/Downloads"
};

const els = {
  hostStatus: document.getElementById("hostStatus"),
  autoIntercept: document.getElementById("autoIntercept"),
  minSizeMB: document.getElementById("minSizeMB"),
  concurrency: document.getElementById("concurrency"),
  speedLimitKbps: document.getElementById("speedLimitKbps"),
  autoUnpack: document.getElementById("autoUnpack"),
  downloadDir: document.getElementById("downloadDir"),
  addForm: document.getElementById("addForm"),
  urlInput: document.getElementById("urlInput"),
  clearBtn: document.getElementById("clearBtn"),
  swapBanner: document.getElementById("swapBanner"),
  swapText: document.getElementById("swapText"),
  swapForm: document.getElementById("swapForm"),
  swapUrlInput: document.getElementById("swapUrlInput"),
  cancelSwapBtn: document.getElementById("cancelSwapBtn"),
  downloadsList: document.getElementById("downloadsList")
};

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

async function loadSettings() {
  const data = await chrome.storage.local.get(DEFAULT_SETTINGS);
  const s = { ...DEFAULT_SETTINGS, ...data };
  els.autoIntercept.checked = Boolean(s.autoIntercept);
  els.minSizeMB.value = String(s.minSizeMB);
  els.concurrency.value = String(s.concurrency);
  els.speedLimitKbps.value = String(s.speedLimitKbps || 0);
  els.autoUnpack.checked = Boolean(s.autoUnpack);
  els.downloadDir.value = s.downloadDir;
}

async function saveSettings() {
  await chrome.storage.local.set({
    autoIntercept: els.autoIntercept.checked,
    minSizeMB: Number(els.minSizeMB.value),
    concurrency: els.concurrency.value === "auto" ? "auto" : Number(els.concurrency.value),
    speedLimitKbps: Number(els.speedLimitKbps.value || 0),
    autoUnpack: els.autoUnpack.checked,
    downloadDir: els.downloadDir.value.trim() || "~/Downloads"
  });
}

function renderDownloads(items) {
  if (!items || items.length === 0) {
    els.downloadsList.innerHTML = `<div class="empty">No active or recent downloads.</div>`;
    chrome.action.setBadgeText({ text: "" });
    return;
  }

  const activeCount = items.filter((i) => i.status === "active" || i.status === "waiting").length;
  chrome.action.setBadgeText({ text: activeCount > 0 ? String(activeCount) : "" });
  chrome.action.setBadgeBackgroundColor({ color: "#0284c7" });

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
        : item.errorMessage || item.status;
    const sizeText = `${formatBytes(item.completedLength)} / ${item.totalLength > 0 ? formatBytes(item.totalLength) : "?"}`;

    const extraNotes = [];
    if (item.sha256) extraNotes.push(`SHA-256: ${item.sha256.slice(0, 16)}…`);
    if (item.unpackStatus) extraNotes.push(item.unpackStatus);

    card.innerHTML = `
      <div class="card-top">
        <div class="filename" title="${item.filename}">${item.filename}</div>
        <span class="badge ${item.status}">${item.status}</span>
      </div>
      <div class="progress-track">
        <div class="progress-fill ${item.status === "complete" ? "complete" : ""}" style="width: ${pct.toFixed(1)}%"></div>
      </div>
      <div class="meta-row">
        <span>${sizeText} (${pct.toFixed(1)}%)</span>
        <span>${speedText}</span>
      </div>
      ${extraNotes.length ? `<div class="extra-info">${extraNotes.join(" · ")}</div>` : ""}
      <div class="actions"></div>
    `;

    const actions = card.querySelector(".actions");

    if (item.status === "active" || item.status === "waiting") {
      const pauseBtn = document.createElement("button");
      pauseBtn.className = "btn-sm";
      pauseBtn.textContent = "Pause";
      pauseBtn.addEventListener("click", async () => {
        await sendHost({ action: "pause", gid: item.gid });
        await refreshStatus();
      });
      actions.appendChild(pauseBtn);
    } else if (item.status === "paused" || item.status === "error") {
      const resumeBtn = document.createElement("button");
      resumeBtn.className = "btn-sm";
      resumeBtn.textContent = "Resume";
      resumeBtn.addEventListener("click", async () => {
        await sendHost({ action: "resume", gid: item.gid });
        await refreshStatus();
      });
      actions.appendChild(resumeBtn);

      if (item.expired || item.status === "error") {
        const refreshBtn = document.createElement("button");
        refreshBtn.className = "btn-sm";
        refreshBtn.textContent = "Refresh Link";
        refreshBtn.title = item.referer
          ? "Opens source page in Chrome; next download swaps URL and resumes"
          : "Re-grab link from Chrome to resume existing .dlpart";
        refreshBtn.addEventListener("click", async () => {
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
          // Only auto-open referer if it's a valid page and not a mismatched host from another download
          const sameDomain = refererHost && urlHost && (
            refererHost === urlHost ||
            urlHost.endsWith("." + refererHost) ||
            refererHost.split(".").slice(-2).join(".") === urlHost.split(".").slice(-2).join(".")
          );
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
        });
        actions.appendChild(refreshBtn);
      }
    }

    if (item.status === "complete") {
      if (!item.sha256) {
        const verifyBtn = document.createElement("button");
        verifyBtn.className = "btn-sm";
        verifyBtn.textContent = "SHA-256";
        verifyBtn.addEventListener("click", async () => {
          verifyBtn.textContent = "Hashing…";
          await sendHost({ action: "verify", gid: item.gid });
          await refreshStatus();
        });
        actions.appendChild(verifyBtn);
      }

      if (/\.(zip|rar|tar|tgz|tar\.gz|tar\.bz2|tar\.xz)$/i.test(item.filename)) {
        const unpackBtn = document.createElement("button");
        unpackBtn.className = "btn-sm";
        unpackBtn.textContent = "Unpack";
        unpackBtn.addEventListener("click", async () => {
          unpackBtn.textContent = "Unpacking…";
          await sendHost({ action: "unpack", gid: item.gid });
          await refreshStatus();
        });
        actions.appendChild(unpackBtn);
      }
    }

    const folderBtn = document.createElement("button");
    folderBtn.className = "btn-sm";
    folderBtn.textContent = "Finder";
    folderBtn.addEventListener("click", async () => {
      await sendHost({ action: "open_folder", path: item.path, dir: item.dir });
    });
    actions.appendChild(folderBtn);

    if (item.url) {
      const copyBtn = document.createElement("button");
      copyBtn.className = "btn-sm";
      copyBtn.textContent = "Copy URL";
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(item.url);
          copyBtn.textContent = "Copied!";
          setTimeout(() => {
            copyBtn.textContent = "Copy URL";
          }, 1200);
        } catch {
          // ignore clipboard errors
        }
      });
      actions.appendChild(copyBtn);
    }

    if (item.gid || item.url) {
      const termBtn = document.createElement("button");
      termBtn.className = "btn-sm";
      termBtn.textContent = "Terminal TUI";
      termBtn.addEventListener("click", async () => {
        await sendHost({ action: "open_terminal", gid: item.gid, url: item.url, dir: item.dir });
      });
      actions.appendChild(termBtn);
    }

    const removeBtn = document.createElement("button");
    removeBtn.className = "btn-sm";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", async () => {
      await sendHost({ action: "remove", gid: item.gid });
      await refreshStatus();
    });
    actions.appendChild(removeBtn);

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
      els.hostStatus.textContent = "Connected · work-steal";
      els.hostStatus.className = "status-pill online";
      renderDownloads(resp.items || []);
    } else {
      els.hostStatus.textContent = "Host Error";
      els.hostStatus.className = "status-pill offline";
    }
  } catch {
    els.hostStatus.textContent = "Host Not Installed";
    els.hostStatus.className = "status-pill offline";
    els.downloadsList.innerHTML = `<div class="empty">Run <code>install_host.py</code> to connect Chrome to dl.</div>`;
  }
}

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
els.autoUnpack.addEventListener("change", saveSettings);
els.downloadDir.addEventListener("change", saveSettings);

els.addForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = els.urlInput.value.trim();
  if (!url) return;
  await saveSettings();
  await sendHost({
    action: "enqueue",
    url,
    dir: els.downloadDir.value.trim() || "~/Downloads",
    concurrency: els.concurrency.value === "auto" ? "auto" : Number(els.concurrency.value),
    autoUnpack: els.autoUnpack.checked
  });
  els.urlInput.value = "";
  await refreshStatus();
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
