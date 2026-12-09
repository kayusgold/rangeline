const HOST_NAME = "com.kayusgold.dl_grabber";

const DEFAULT_SETTINGS = {
  autoIntercept: true,
  minSizeMB: 10,
  concurrency: "auto",
  speedLimitKbps: 0,
  autoUnpack: false,
  quality: "best",
  showInPageButton: true,
  downloadDir: "~/Downloads"
};

async function getSettings() {
  const data = await chrome.storage.local.get(DEFAULT_SETTINGS);
  return { ...DEFAULT_SETTINGS, ...data };
}

async function getCookieHeader(url) {
  try {
    const cookies = await chrome.cookies.getAll({ url });
    if (!cookies || cookies.length === 0) return "";
    return cookies.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch {
    return "";
  }
}

async function sendToHost(payload) {
  return await chrome.runtime.sendNativeMessage(HOST_NAME, payload);
}

async function getActiveTabInfo() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab && tab.url && (tab.url.startsWith("http://") || tab.url.startsWith("https://"))) {
      return { tabUrl: tab.url, tabId: tab.id };
    }
  } catch {
    // ignore
  }
  return { tabUrl: "", tabId: null };
}

async function showInTabToast(tabId, title, subtitle) {
  try {
    let targetTabId = tabId;
    if (!targetTabId) {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      targetTabId = tab && tab.id;
    }
    if (!targetTabId) return;

    const iconUrl = chrome.runtime.getURL("icons/icon-48.png");
    await chrome.scripting.executeScript({
      target: { tabId: targetTabId },
      func: (t, s, imgSrc) => {
        const hostId = "dl-grabber-toast-host";
        const prev = document.getElementById(hostId);
        if (prev) prev.remove();

        const host = document.createElement("div");
        host.id = hostId;
        host.style.cssText =
          "position:fixed;right:20px;bottom:20px;z-index:2147483647;pointer-events:none;";
        const shadow = host.attachShadow({ mode: "open" });

        const pill = document.createElement("div");
        pill.style.cssText = [
          "display:flex",
          "align-items:center",
          "gap:10px",
          "padding:10px 14px",
          "border-radius:10px",
          "background:rgba(16,24,32,0.96)",
          "color:#f8fafc",
          "border:1px solid #16bce8",
          "box-shadow:0 12px 30px rgba(0,0,0,0.45)",
          "font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text',sans-serif",
          "font-size:12px",
          "max-width:320px",
          "opacity:0",
          "transform:translateY(10px)",
          "transition:opacity 0.2s ease, transform 0.2s ease"
        ].join(";");

        const icon = document.createElement("img");
        icon.src = imgSrc;
        icon.alt = "Rangeline";
        icon.style.cssText =
          "width:28px;height:28px;border-radius:6px;flex-shrink:0;object-fit:cover;";

        const textWrap = document.createElement("div");
        textWrap.style.cssText = "min-width:0;";

        const titleEl = document.createElement("div");
        titleEl.textContent = t;
        titleEl.style.cssText =
          "font-weight:700;color:#f8fafc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";

        const subEl = document.createElement("div");
        subEl.textContent = s;
        subEl.style.cssText =
          "font-size:11px;color:#94a3b8;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";

        textWrap.appendChild(titleEl);
        textWrap.appendChild(subEl);
        pill.appendChild(icon);
        pill.appendChild(textWrap);
        shadow.appendChild(pill);
        document.documentElement.appendChild(host);

        requestAnimationFrame(() => {
          pill.style.opacity = "1";
          pill.style.transform = "translateY(0)";
        });
        setTimeout(() => {
          pill.style.opacity = "0";
          pill.style.transform = "translateY(8px)";
          setTimeout(() => host.remove(), 220);
        }, 3500);
      },
      args: [title, subtitle, iconUrl]
    });
  } catch {
    // Fallback quietly on restricted pages (chrome://, Web Store, etc.)
  }
}

async function enqueueDownload({ url, filename, referer, sourcePageUrl, tabId, qualityOverride }) {
  const settings = await getSettings();
  const cookies = await getCookieHeader(url);
  const pageUrl = sourcePageUrl || referer || "";
  const chosenQuality = qualityOverride || settings.quality || "best";

  // Only swap if this download matches the pendingRefresh target (same filename, tab, or referer host)
  const { pendingSwap } = await chrome.storage.local.get("pendingSwap");
  if (pendingSwap && pendingSwap.gid && Date.now() < pendingSwap.expiresAt) {
    let refHost = "";
    try {
      if (pageUrl) refHost = new URL(pageUrl).hostname;
    } catch {
      refHost = "";
    }
    const sameFile = Boolean(filename && pendingSwap.filename && filename === pendingSwap.filename);
    const sameTab = Boolean(tabId && pendingSwap.tabId && tabId === pendingSwap.tabId);
    const sameRef = Boolean(refHost && pendingSwap.refererHost && refHost === pendingSwap.refererHost);

    if (sameFile || sameTab || sameRef) {
      await chrome.storage.local.remove("pendingSwap");
      const swapResp = await sendToHost({
        action: "swap_url",
        gid: pendingSwap.gid,
        url,
        cookies,
        referer: pageUrl,
        userAgent: navigator.userAgent
      });
      if (swapResp && swapResp.ok) {
        await showInTabToast(
          tabId,
          `Resumed: ${pendingSwap.filename || filename || "download"}`,
          "Link refreshed · Rangeline"
        );
        return swapResp;
      }
    }
  }

  const resp = await sendToHost({
    action: "enqueue",
    url,
    filename: filename || "",
    dir: settings.downloadDir,
    concurrency: settings.concurrency,
    autoUnpack: Boolean(settings.autoUnpack),
    quality: chosenQuality,
    cookies,
    referer: pageUrl,
    userAgent: navigator.userAgent
  });

  if (!resp || !resp.ok) {
    throw new Error((resp && resp.error) || "Native host returned an error");
  }

  const concLabel = settings.concurrency === "auto" ? "Auto concurrency" : `${settings.concurrency}x connections`;
  await showInTabToast(
    tabId,
    `Grabbed: ${filename || "download"}`,
    `Rangeline · ${concLabel}`
  );

  return resp;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;
  (async () => {
    try {
      if (msg.type === "probe_formats") {
        const cookies = await getCookieHeader(msg.url);
        const resp = await sendToHost({
          action: "probe_formats",
          url: msg.url,
          cookies,
          referer: msg.referer || "",
          userAgent: navigator.userAgent
        });
        sendResponse(resp);
      } else if (msg.type === "grab_media") {
        const resp = await enqueueDownload({
          url: msg.url,
          filename: "",
          referer: msg.referer || "",
          sourcePageUrl: msg.referer || "",
          tabId: sender.tab && sender.tab.id,
          qualityOverride: msg.quality || "best"
        });
        sendResponse(resp);
      } else {
        sendResponse({ ok: false, error: "Unknown message type" });
      }
    } catch (err) {
      sendResponse({ ok: false, error: String(err.message || err) });
    }
  })();
  return true;
});

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.storage.local.set(await getSettings());
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "dl-grab-link",
      title: "Download with Rangeline",
      contexts: ["link", "image", "video", "audio", "page"]
    });
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "dl-grab-link") return;
  const pageUrl = info.pageUrl || (tab && tab.url) || "";
  let targetUrl = "";

  if (info.linkUrl) {
    targetUrl = info.linkUrl;
  } else if (info.srcUrl && (info.srcUrl.startsWith("http://") || info.srcUrl.startsWith("https://"))) {
    // For social media <video> tags using blob:, fall back to pageUrl for yt-dlp
    targetUrl = info.srcUrl;
  } else {
    targetUrl = pageUrl;
  }

  if (!targetUrl || (!targetUrl.startsWith("http://") && !targetUrl.startsWith("https://"))) {
    return;
  }

  try {
    await enqueueDownload({
      url: targetUrl,
      filename: "",
      referer: pageUrl,
      sourcePageUrl: pageUrl,
      tabId: tab && tab.id
    });
  } catch (err) {
    chrome.notifications.create({
      type: "basic",
      iconUrl: "icons/icon-128.png",
      title: "Rangeline Error",
      message: String(err.message || err)
    });
  }
});

chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  (async () => {
    try {
      const settings = await getSettings();
      const targetUrl = item.finalUrl || item.url || "";

      if (
        !settings.autoIntercept ||
        (!targetUrl.startsWith("http://") && !targetUrl.startsWith("https://")) ||
        item.byExtensionId === chrome.runtime.id
      ) {
        suggest();
        return;
      }

      const minBytes = settings.minSizeMB * 1024 * 1024;
      if (minBytes > 0 && item.fileSize > 0 && item.fileSize < minBytes) {
        suggest();
        return;
      }

      // Cancel Chrome's built-in download and hand off to dl
      await chrome.downloads.cancel(item.id);
      await chrome.downloads.erase({ id: item.id });

      const cleanName = item.filename ? item.filename.split(/[/\\]/).pop() : "";
      const { tabUrl, tabId } = await getActiveTabInfo();
      await enqueueDownload({
        url: targetUrl,
        filename: cleanName,
        referer: item.referrer || "",
        sourcePageUrl: tabUrl || item.referrer || "",
        tabId
      });
    } catch (err) {
      // Fall back to Chrome's download if host is unavailable
      try {
        suggest();
      } catch {
        // ignore if already cancelled
      }
      chrome.notifications.create({
        type: "basic",
        iconUrl: "icons/icon-128.png",
        title: "dl Grabber",
        message: `Fallback to Chrome: ${err.message || err}`
      });
    }
  })();

  return true;
});
