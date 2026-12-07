const HOST_NAME = "com.kayusgold.dl_grabber";

const DEFAULT_SETTINGS = {
  autoIntercept: true,
  minSizeMB: 10,
  concurrency: "auto",
  speedLimitKbps: 0,
  autoUnpack: false,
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

async function enqueueDownload({ url, filename, referer }) {
  const settings = await getSettings();
  const cookies = await getCookieHeader(url);

  // Check if we're waiting to swap an expired download's URL
  const { pendingSwap } = await chrome.storage.local.get("pendingSwap");
  if (pendingSwap && pendingSwap.gid && Date.now() < pendingSwap.expiresAt) {
    await chrome.storage.local.remove("pendingSwap");
    const swapResp = await sendToHost({
      action: "swap_url",
      gid: pendingSwap.gid,
      url,
      cookies,
      referer: referer || "",
      userAgent: navigator.userAgent
    });
    if (swapResp && swapResp.ok) {
      chrome.notifications.create({
        type: "basic",
        iconUrl: "icons/icon-128.png",
        title: "dl Grabber",
        message: `Refreshed link and resumed ${filename || "download"}`
      });
      return swapResp;
    }
  }

  const resp = await sendToHost({
    action: "enqueue",
    url,
    filename: filename || "",
    dir: settings.downloadDir,
    concurrency: settings.concurrency,
    autoUnpack: Boolean(settings.autoUnpack),
    cookies,
    referer: referer || "",
    userAgent: navigator.userAgent
  });

  if (!resp || !resp.ok) {
    throw new Error((resp && resp.error) || "Native host returned an error");
  }

  chrome.notifications.create({
    type: "basic",
    iconUrl: "icons/icon-128.png",
    title: "dl Grabber",
    message: `Started ${filename || "download"} (${settings.concurrency}x connections)`
  });

  return resp;
}

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.storage.local.set(await getSettings());
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "dl-grab-link",
      title: "Download with dl",
      contexts: ["link"]
    });
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "dl-grab-link" || !info.linkUrl) return;
  try {
    await enqueueDownload({
      url: info.linkUrl,
      filename: "",
      referer: info.pageUrl || (tab && tab.url) || ""
    });
  } catch (err) {
    chrome.notifications.create({
      type: "basic",
      iconUrl: "icons/icon-128.png",
      title: "dl Grabber Error",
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
      await enqueueDownload({
        url: targetUrl,
        filename: cleanName,
        referer: item.referrer || ""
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
