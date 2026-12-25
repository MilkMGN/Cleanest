const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "../kde/wallpaper_client.js"), "utf8");
const script = source.replace("__CLEANEST_WALLPAPER_TOKEN__", "a".repeat(64));

function response(status, tag, bytes = 8) {
    return {
        status, ok: status === 200,
        headers: { get: (key) => key === "ETag" ? tag : "image/png" },
        blob: async () => ({ size: bytes }),
    };
}
function harness(initial, installed = true) {
    let setting = initial;
    let timer;
    let count = 0;
    const events = new Map();
    const outputs = new Map();
    const revoked = [];
    const fetches = [];
    const queue = [];
    const root = {
        dataset: {},
        style: { setProperty: (key, val) => outputs.set(key, val), removeProperty: (key) => outputs.delete(key) }
    };
    const ctx = {
        document: { documentElement: root, addEventListener: (name, cb) => events.set(name, cb) },
        window: { addEventListener: (name, cb) => events.set(name, cb) },
        localStorage: { getItem: () => setting },
        URL: { createObjectURL: () => 'blob:wallpaper-' + (++count), revokeObjectURL: (url) => revoked.push(url) },
        Image: class { async decode() {} },
        AbortController,
        fetch: async (endpoint, opts) => {
            fetches.push({ endpoint, opts });
            if (!queue.length) return response(404);
            const val = queue.shift();
            if (val instanceof Error) throw val;
            return val;
        },
        setInterval: (cb) => { timer = cb; return 1; },
        clearInterval() {},
        setTimeout: (cb, ms) => { if (ms === 3000) cb(); return 2; },
        clearTimeout() {},
    };
    const flush = () => new Promise((resolve) => setImmediate(resolve));
    return {
        queue, root, outputs, revoked, fetches,
        start: async () => { vm.runInNewContext(installed ? script : source, ctx); await flush(); },
        tick: async () => { await timer(); await flush(); },
        setting: async (val) => { setting = val; events.get("cleanest-settings-changed")(); await flush(); }
    };
}
const variable = "--cleanest-desktop-wallpaper";

test("wallpaper follows changes and retains previous image on 304", async () => {
    const h = harness(null);
    h.queue.push(response(200, "v1"));
    await h.start();
    assert.equal(h.outputs.get(variable), 'url("blob:wallpaper-1")');
    h.queue.push(response(304, "v1"));
    await h.tick();
    assert.equal(h.outputs.get(variable), 'url("blob:wallpaper-1")');
    assert.equal(h.fetches[1].opts.headers["If-None-Match"], "v1");
    h.queue.push(response(200, "v2"));
    await h.tick();
    assert.equal(h.outputs.get(variable), 'url("blob:wallpaper-2")');
    assert.ok(h.revoked.includes("blob:wallpaper-1"));
});

test("turn off wallpaper and regain normal theme fallback", async () => {
    const h = harness(null);
    h.queue.push(response(200, "v1"));
    await h.start();
    await h.setting("false");
    assert.equal(h.outputs.has(variable), false);
    await h.tick();
    assert.equal(h.fetches.length, 1);
    h.queue.push(response(200, "v2"));
    await h.setting("true");
    assert.equal(h.outputs.get(variable), 'url("blob:wallpaper-2")');
    h.queue.push(Error("bridge disconnected"));
    await h.tick();
    assert.equal(h.outputs.has(variable), false);
    assert.equal(h.root.dataset.cleanestWallpaperStatus, "fallback");
});

test("uninstalled public client never attempts localhost connection", async () => {
    const h = harness(null, false);
    await h.start();
    assert.equal(h.fetches.length, 0);
});

test("theme CSS uses wallpaper on both background layers with album-art fallback", () => {
    const css = fs.readFileSync(path.join(__dirname, "../user.css"), "utf8");
    assert.equal(css.match(/background-image: var\(--cleanest-desktop-wallpaper, var\(--image_url\)\);/g).length, 2);
});
