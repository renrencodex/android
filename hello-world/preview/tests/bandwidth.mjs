// Run with a single preview client, starting on the Hello World home screen.
import assert from "node:assert/strict";
import chromium from "@sparticuz/chromium";
import {chromium as playwright} from "playwright-core";

const origin = "http://127.0.0.1:" + (process.env.PORT || 8766);
const browser = await playwright.launch({args: chromium.args, executablePath: await chromium.executablePath()});
try {
  const page = await browser.newPage();
  const screen = page.locator("#screen");
  const errors = [], sockets = [], formats = new Set();
  page.on("pageerror", error => errors.push(error.message));
  page.on("websocket", ws => {
    sockets.push(ws);
    ws.on("framereceived", ({payload}) => {
      if (typeof payload === "string") return;
      formats.add(payload[0] === 0x89 ? "png" : payload.toString("ascii", 8, 12) === "WEBP" ? "webp" : "h264");
    });
  });
  const status = async () => (await page.request.get(origin + "/api/status")).json();
  async function dialog(visible) {
    await page.waitForFunction(visible => {
      const c = document.querySelector("#screen");
      if (!c.offsetHeight) return false;
      const red = c.getContext("2d").getImageData(.065 * c.width, .35 * c.height, 1, 1).data[0];
      return visible ? red < 160 : red > 195;
    }, visible, {timeout: 10000});
  }
  async function hide(hidden) {
    // Headless Chromium does not consistently hide a tab when opening another one.
    await page.evaluate(hidden => {
      if (hidden) Object.defineProperty(document, "hidden", {configurable: true, value: true});
      else delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    }, hidden);
  }

  await page.goto(origin);
  await dialog(false);
  const state = await status();
  assert.equal(state.max_fps, 15);
  assert.deepEqual([...formats], [state.codec]);
  assert.deepEqual(await screen.evaluate(c => [c.width, c.height]), [state.width, state.height]);
  assert.equal(Math.max(state.width, state.height), {low: 640, balanced: 800, high: 1200}[state.quality]);
  const closed = sockets[0].waitForEvent("close", {timeout: 3000});
  await hide(true);
  await closed;
  const tap = await page.request.post(origin + "/api/tap", {data: {x: .5, y: .525}});
  assert.equal(tap.status(), 204);
  await page.waitForTimeout(1200);
  assert.equal(sockets.length, 1, "hidden page reconnected");
  await hide(false);
  await dialog(true);
  assert.equal(sockets.length, 2);
  assert.equal((await status()).transport, state.transport);
  await screen.click({position: {x: 30, y: 100}});
  await dialog(false);
  console.log(state.transport, state.quality, state.codec, "pause, resume with latest frame and tap OK");

  if (state.codec === "webp") {
    await page.addInitScript(() => {
      const decode = window.createImageBitmap.bind(window);
      window.createImageBitmap = blob => blob.type === "image/webp" ?
        Promise.reject(Error("unsupported")) : decode(blob);
    });
    formats.clear();
    await page.reload();
    await dialog(false);
    assert.deepEqual([...formats], ["webp", "png"]);
    assert.equal((await status()).codec, "png");
    console.log("WebP decode failure recovered with PNG");
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
