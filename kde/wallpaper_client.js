// Desktop wallpaper integration. The installer substitutes a per-user secret
// into the installed copy only; no wallpaper or secret is committed.
(function cleanestDesktopWallpaper() {
  const token = "__CLEANEST_WALLPAPER_TOKEN__";
  if (!/^[a-f0-9]{64}$/.test(token)) return;
  const endpoint = "http://127.0.0.1:8788/wallpaper/" + token;
  const root = document.documentElement;
  let etag = null;
  let objectUrl = null;
  let busy = false;
  let generation = 0;
  let controller = null;
  const enabled = () => localStorage.getItem("UseDesktopWallpaper") !== "false";
  function clear() {
    root.style.removeProperty("--cleanest-desktop-wallpaper");
    root.dataset.cleanestWallpaperStatus = "fallback";
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = etag = null;
  }
  async function refresh() {
    if (!enabled()) {
      clear();
      return;
    }
    if (busy) return;
    busy = true;
    const revision = generation;
    controller = new AbortController();
    const timeout = setTimeout(() => controller?.abort(), 10000);
    let nextUrl = null;
    try {
      const res = await fetch(endpoint, {
        signal: controller.signal, cache: "no-store", credentials: "omit",
        referrerPolicy: "no-referrer",
        headers: etag ? {"If-None-Match": etag} : {},
      });
      if (revision !== generation || !enabled()) return;
      if (res.status === 304 && objectUrl) return;
      if (!res.ok || !res.headers.get("Content-Type")?.startsWith("image/")) {
        clear();
        return;
      }
      const blob = await res.blob();
      if (!blob.size || blob.size > 24 * 1024 * 1024) throw new Error("Invalid wallpaper");
      nextUrl = URL.createObjectURL(blob);
      const img = new Image();
      img.src = nextUrl;
      await img.decode();
      if (revision !== generation || !enabled()) return;
      const previous = objectUrl;
      objectUrl = nextUrl;
      nextUrl = null;
      root.style.setProperty("--cleanest-desktop-wallpaper", 'url("' + objectUrl + '")');
      root.dataset.cleanestWallpaperStatus = "connected";
      etag = res.headers.get("ETag");
      if (previous) setTimeout(() => URL.revokeObjectURL(previous), 3000);
    } catch {
      if (revision === generation) clear();
    } finally {
      if (nextUrl) URL.revokeObjectURL(nextUrl);
      clearTimeout(timeout);
      controller = null;
      busy = false;
    }
  }
  document.addEventListener("cleanest-settings-changed", () => {
    if (!enabled()) {
      generation++;
      controller?.abort();
      clear();
    } else {
      refresh();
    }
  });
  const timer = setInterval(refresh, 5000);
  window.addEventListener("pagehide", () => {
    clearInterval(timer);
    generation++;
    controller?.abort();
    clear();
  }, {once: true});
  refresh();
})();
