// Validate the browser, scrcpy control channel and Android InputDispatcher together.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import chromium from "@sparticuz/chromium";
import {chromium as playwright} from "playwright-core";

const origin = "http://127.0.0.1:" + (process.env.PORT || 8766);
const adb = (process.env.ANDROID_HOME || process.env.HOME + "/Android/Sdk") + "/platform-tools/adb";
const serial = process.env.ANDROID_SERIAL;
assert(serial, "Set ANDROID_SERIAL to the preview emulator");
assert.match(execFileSync(adb, ["-s", serial, "emu", "avd", "name"], {encoding: "utf8"}), /^hello_world_api36\r?$/m);

const browser = await playwright.launch({args: chromium.args, executablePath: await chromium.executablePath()});
try {
  const page = await browser.newPage({viewport: {width: 520, height: 900}, hasTouch: true});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const screen = page.locator("#screen");
  async function ready(engine) {
    const until = Date.now() + 20000;
    while (true) {
      const state = await (await page.request.get(origin + "/api/status")).json();
      if (state.ready && state.transport === engine && await screen.isVisible() &&
          await screen.evaluate(c => c.style.touchAction) === (engine === "scrcpy" ? "none" : "manipulation")) return;
      assert(Date.now() < until, JSON.stringify(state));
      await page.waitForTimeout(100);
    }
  }
  async function dialog(visible) {
    await page.waitForFunction(visible => {
      const canvas = document.querySelector("#screen");
      const value = canvas.getContext("2d").getImageData(.065 * canvas.width, .35 * canvas.height, 1, 1).data[0];
      return visible ? value < 160 : value > 195;
    }, visible, {timeout: 6000});
    await page.waitForTimeout(300);
  }
  async function input() {
    await page.waitForTimeout(180);
    return execFileSync(adb, ["-s", serial, "shell", "dumpsys", "input"], {encoding: "utf8"});
  }
  await page.goto(origin);
  await ready("scrcpy");
  const box = await screen.boundingBox();
  const move = (x, y, steps = 1) => page.mouse.move(box.x + box.width * x, box.y + box.height * y, {steps});

  await move(.25, .7);
  await page.mouse.down();
  await page.waitForTimeout(650);
  assert.doesNotMatch(await input(), /TouchStatesByDisplay: <no displays touched>/);
  await move(.75, .3, 10);
  await page.mouse.up();
  const drag = await input();
  assert.match(drag, /TouchStatesByDisplay: <no displays touched>/);
  const events = drag.split("\n").filter(line => line.includes("MotionEvent("));
  assert.match(events.at(-1), /action=UP,.*pointers=\[0: \(80\d\.0, 7[12]\d\.0\)/);
  assert.match(events.at(-2), /action=MOVE/);

  for (const mode of ["blur", "disconnect"]) {
    await page.mouse.down();
    await page.waitForTimeout(100);
    await page.evaluate(mode => {
      if (mode === "blur") window.dispatchEvent(new Event("blur"));
      else socket.close();
    }, mode);
    if (mode === "disconnect") await screen.waitFor({state: "hidden"});
    const canceled = await input();
    assert.match(canceled, /TouchStatesByDisplay: <no displays touched>/);
    assert.match(canceled.split("\n").filter(line => line.includes("MotionEvent(")).at(-1), /action=CANCEL/);
    await page.mouse.up();
    await ready("scrcpy");
  }
  await dialog(false);
  await page.touchscreen.tap(box.x + box.width * .5, box.y + box.height * .525);
  await dialog(true);
  await page.touchscreen.tap(box.x + box.width * 768 / 1080, box.y + box.height * 1327 / 2400);
  await dialog(false);
  await page.reload();
  await ready("scrcpy");
  console.log("Long press, drag, cancel, reconnect, touch and refresh OK");

  const rotate = (...args) => execFileSync(adb, ["-s", serial, "shell", "wm", "user-rotation", ...args],
                                           {encoding: "utf8"}).trim();
  const previous = rotate().split(/\s+/);
  try {
    for (const rotation of ["1", "0"]) {
      rotate("lock", rotation);
      await page.waitForFunction(landscape => {
        const c = document.querySelector("#screen");
        return c.offsetHeight && (c.width > c.height) === landscape;
      }, rotation === "1", {timeout: 10000});
      await ready("scrcpy");
      const state = await (await page.request.get(origin + "/api/status")).json();
      assert.deepEqual(await screen.evaluate(c => [c.width, c.height]), [state.width, state.height]);
      // Locate the filled button again after Compose lays out the rotated activity.
      await page.waitForTimeout(1000);  // Wait for the Android rotation animation to finish.
      const y = await page.waitForFunction(() => {
        const c = document.querySelector("#screen");
        const line = c.getContext("2d").getImageData(c.width / 2, 0, 1, c.height).data;
        for (let row = Math.floor(c.height * .4); row < c.height * .7; row++) {
          if (line[row * 4 + 2] > line[row * 4] + 50) return (row + 8) / c.height;
        }
      }, null, {timeout: 6000});
      const bounds = await screen.boundingBox();
      const phone = await page.locator(".phone").boundingBox();
      assert(Math.abs(phone.height - bounds.height - 18) < 1);
      await page.touchscreen.tap(bounds.x + bounds.width / 2, bounds.y + bounds.height * await y.jsonValue());
      await dialog(true);
      await page.touchscreen.tap(bounds.x + bounds.width * .1, bounds.y + bounds.height * .2);
      await dialog(false);
      console.log("Rotation and tap OK", state.width, state.height);
    }
  } finally {
    rotate(...previous);
  }

  for (const mode of ["unsupported", "decode", "timeout", "pending", "transient", "overload"]) {
    const other = await browser.newPage();
    await other.addInitScript(mode => {
      if (mode === "unsupported") window.VideoDecoder = undefined;
      if (mode === "decode") VideoDecoder.prototype.decode = () => { throw Error("test"); };
      if (mode === "timeout") VideoDecoder.prototype.decode = () => {};
      if (mode === "pending") VideoDecoder.isConfigSupported = () => new Promise(() => {});
      if (mode === "overload" || mode === "transient") {
        const proto = VideoDecoder.prototype;
        const original = Object.getOwnPropertyDescriptor(proto, "decodeQueueSize");
        Object.defineProperty(proto, "decodeQueueSize", {configurable: true, get() {
          if (mode === "transient") Object.defineProperty(proto, "decodeQueueSize", original);
          return 6;
        }});
      }
    }, mode);
    let resets = 0;
    other.on("websocket", ws => ws.on("framesent", ({payload}) => {
      if (payload === "reset") resets++;
    }));
    await other.goto(origin);
    if (mode === "transient") {
      await other.locator("#screen").waitFor({state: "visible", timeout: 10000});
      assert.equal(await other.locator("#screen").evaluate(c => c.style.touchAction), "none");
      assert.equal(resets, 1);
      await other.close();
      console.log("Transient overload recovered with one reset");
      continue;
    }
    await ready("grpc");
    await other.locator("#screen").waitFor({state: "visible"});
    const status = await (await other.request.get(origin + "/api/status")).json();
    assert.equal(status.fallback_reason, {unsupported: "浏览器不支持 H.264 解码",
      decode: "浏览器解码失败", timeout: "浏览器首帧超时",
      pending: "浏览器首帧超时", overload: "浏览器解码失败"}[mode]);
    if (mode === "overload") assert.equal(resets, 1);
    console.log(mode, status.fallback_reason);
    await other.close();
    await ready("scrcpy");
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
