(() => {
  if (window.__rangelineInjected) return;
  window.__rangelineInjected = true;

  const HOST_ID = "rangeline-video-overlay";
  let enabled = true;
  let activeVideo = null;
  let hideTimer = null;
  let menuOpen = false;
  let cachedFormats = null;
  let cachedUrl = "";

  chrome.storage.local.get({ showInPageButton: true }, (res) => {
    enabled = Boolean(res.showInPageButton);
    if (!enabled) removeOverlay();
  });

  chrome.storage.onChanged.addListener((changes) => {
    if (changes.showInPageButton) {
      enabled = Boolean(changes.showInPageButton.newValue);
      if (!enabled) removeOverlay();
    }
  });

  function formatBytes(num) {
    if (!num || num <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let val = num;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `~${idx === 0 ? Math.round(val) : val.toFixed(1)} ${units[idx]}`;
  }

  function resolveMediaUrl(video) {
    const host = window.location.hostname.toLowerCase();
    const isSocial = [
      "youtube.com", "youtu.be", "x.com", "twitter.com",
      "tiktok.com", "instagram.com", "facebook.com", "fb.watch", "reddit.com"
    ].some((d) => host === d || host.endsWith("." + d));

    if (isSocial) {
      // Try finding the specific post/video link in the nearest card/article (for feeds)
      const card = video.closest("article, [data-e2e='recommend-list-item-container'], [role='article'], ytd-rich-item-renderer, ytd-video-renderer");
      if (card) {
        const selectors = [
          'a[href*="/status/"]',
          'a[href*="/video/"]',
          'a[href*="/reel/"]',
          'a[href*="/videos/"]',
          'a[href*="/watch"]',
          'a[href*="/shorts/"]',
          'a[href*="/p/"]'
        ];
        for (const sel of selectors) {
          const link = card.querySelector(sel);
          if (link && link.href) return link.href;
        }
      }
      return window.location.href;
    }

    const src = video.currentSrc || video.src || "";
    if (src.startsWith("http://") || src.startsWith("https://")) {
      return src;
    }
    return window.location.href;
  }

  function ensureOverlay() {
    let host = document.getElementById(HOST_ID);
    if (host) return host;

    host = document.createElement("div");
    host.id = HOST_ID;
    host.style.cssText =
      "position:fixed;top:0;left:0;z-index:2147483646;display:none;pointer-events:auto;";
    const shadow = host.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = `
      .rl-wrap {
        position: relative;
        font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
        font-size: 12px;
        user-select: none;
      }
      .rl-pill {
        display: inline-flex;
        align-items: center;
        background: rgba(16, 24, 32, 0.92);
        backdrop-filter: blur(8px);
        border: 1px solid rgba(22, 188, 232, 0.55);
        border-radius: 8px;
        box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
        overflow: hidden;
      }
      .rl-main {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: transparent;
        color: #f8fafc;
        border: none;
        padding: 5px 9px;
        font-size: 11px;
        font-weight: 600;
        cursor: pointer;
      }
      .rl-main:hover {
        background: rgba(22, 188, 232, 0.16);
      }
      .rl-logo {
        width: 16px;
        height: 16px;
        border-radius: 4px;
      }
      .rl-caret {
        background: transparent;
        color: #16bce8;
        border: none;
        border-left: 1px solid rgba(37, 54, 70, 0.9);
        padding: 5px 7px;
        font-size: 10px;
        cursor: pointer;
      }
      .rl-caret:hover {
        background: rgba(22, 188, 232, 0.16);
      }
      .rl-menu {
        position: absolute;
        top: calc(100% + 5px);
        right: 0;
        min-width: 195px;
        background: #0b1117;
        border: 1px solid #253646;
        border-radius: 8px;
        padding: 4px;
        box-shadow: 0 12px 28px rgba(0, 0, 0, 0.6);
        display: none;
        flex-direction: column;
        gap: 2px;
      }
      .rl-menu.open {
        display: flex;
      }
      .rl-opt {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 10px;
        width: 100%;
        background: transparent;
        color: #f8fafc;
        border: none;
        border-radius: 5px;
        padding: 6px 8px;
        font-size: 11px;
        cursor: pointer;
        text-align: left;
      }
      .rl-opt:hover {
        background: #182631;
        color: #16bce8;
      }
      .rl-size {
        color: #94a3b8;
        font-size: 10px;
      }
      .rl-msg {
        padding: 6px 8px;
        font-size: 11px;
        color: #94a3b8;
      }
    `;

    const wrap = document.createElement("div");
    wrap.className = "rl-wrap";

    const pill = document.createElement("div");
    pill.className = "rl-pill";

    const mainBtn = document.createElement("button");
    mainBtn.className = "rl-main";
    mainBtn.type = "button";
    const img = document.createElement("img");
    img.className = "rl-logo";
    img.src = chrome.runtime.getURL("icons/icon-48.png");
    img.alt = "Rangeline";
    const lbl = document.createElement("span");
    lbl.textContent = "Download";
    mainBtn.appendChild(img);
    mainBtn.appendChild(lbl);

    const caretBtn = document.createElement("button");
    caretBtn.className = "rl-caret";
    caretBtn.type = "button";
    caretBtn.title = "Choose quality";
    caretBtn.textContent = "▾";

    const menu = document.createElement("div");
    menu.className = "rl-menu";

    pill.appendChild(mainBtn);
    pill.appendChild(caretBtn);
    wrap.appendChild(pill);
    wrap.appendChild(menu);
    shadow.appendChild(style);
    shadow.appendChild(wrap);
    document.documentElement.appendChild(host);

    host.addEventListener("mouseenter", () => {
      if (hideTimer) clearTimeout(hideTimer);
    });
    host.addEventListener("mouseleave", () => {
      if (!menuOpen) scheduleHide();
    });

    mainBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!activeVideo) return;
      const url = resolveMediaUrl(activeVideo);
      menuOpen = false;
      menu.classList.remove("open");
      chrome.runtime.sendMessage({
        type: "grab_media",
        url,
        quality: "best",
        referer: window.location.href
      });
    });

    caretBtn.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!activeVideo) return;
      menuOpen = !menuOpen;
      menu.classList.toggle("open", menuOpen);
      if (!menuOpen) return;

      const targetUrl = resolveMediaUrl(activeVideo);
      if (cachedUrl === targetUrl && cachedFormats) {
        renderFormats(menu, targetUrl, cachedFormats);
        return;
      }

      menu.innerHTML = `<div class="rl-msg">Detecting qualities…</div>`;
      try {
        const resp = await chrome.runtime.sendMessage({
          type: "probe_formats",
          url: targetUrl,
          referer: window.location.href
        });
        if (resp && resp.ok && resp.formats) {
          cachedUrl = targetUrl;
          cachedFormats = resp.formats;
          renderFormats(menu, targetUrl, resp.formats);
        } else {
          menu.innerHTML = `<div class="rl-msg">${(resp && resp.error) || "Could not detect formats"}</div>`;
        }
      } catch {
        menu.innerHTML = `<div class="rl-msg">Host unavailable</div>`;
      }
    });

    document.addEventListener("click", (e) => {
      if (menuOpen && !host.contains(e.target)) {
        menuOpen = false;
        menu.classList.remove("open");
      }
    });

    return host;
  }

  function renderFormats(menu, url, formats) {
    menu.innerHTML = "";
    for (const f of formats) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "rl-opt";
      const left = document.createElement("span");
      left.textContent = f.label;
      const right = document.createElement("span");
      right.className = "rl-size";
      right.textContent = formatBytes(f.size);
      btn.appendChild(left);
      btn.appendChild(right);
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        menuOpen = false;
        menu.classList.remove("open");
        chrome.runtime.sendMessage({
          type: "grab_media",
          url,
          quality: f.id,
          referer: window.location.href
        });
      });
      menu.appendChild(btn);
    }
  }

  function positionOverlay(video) {
    const host = ensureOverlay();
    const rect = video.getBoundingClientRect();
    if (rect.width < 140 || rect.height < 90 || rect.bottom < 0 || rect.top > window.innerHeight) {
      host.style.display = "none";
      return;
    }
    host.style.display = "block";
    const top = Math.max(8, rect.top + 10);
    const rightGap = Math.max(8, window.innerWidth - rect.right + 10);
    host.style.left = "auto";
    host.style.right = `${rightGap}px`;
    host.style.top = `${top}px`;
  }

  function scheduleHide() {
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      if (menuOpen) return;
      const host = document.getElementById(HOST_ID);
      if (host) host.style.display = "none";
      activeVideo = null;
    }, 300);
  }

  function removeOverlay() {
    const host = document.getElementById(HOST_ID);
    if (host) host.remove();
    activeVideo = null;
    menuOpen = false;
  }

  // Track pointer over any <video> (or element covering a <video>, like custom player controls)
  document.addEventListener(
    "mousemove",
    (e) => {
      if (!enabled) return;
      const videos = document.querySelectorAll("video");
      let hit = null;
      for (const v of videos) {
        const r = v.getBoundingClientRect();
        if (r.width >= 140 && r.height >= 90) {
          if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) {
            hit = v;
            break;
          }
        }
      }
      if (hit) {
        if (hideTimer) clearTimeout(hideTimer);
        if (activeVideo !== hit) {
          activeVideo = hit;
          menuOpen = false;
          const host = ensureOverlay();
          const menu = host.shadowRoot && host.shadowRoot.querySelector(".rl-menu");
          if (menu) menu.classList.remove("open");
        }
        positionOverlay(hit);
      } else if (activeVideo && !menuOpen) {
        const host = document.getElementById(HOST_ID);
        if (host && !host.matches(":hover")) {
          scheduleHide();
        }
      }
    },
    { passive: true }
  );

  window.addEventListener(
    "scroll",
    () => {
      if (activeVideo && enabled) positionOverlay(activeVideo);
    },
    { passive: true }
  );
})();
