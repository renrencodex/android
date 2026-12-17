// Run against a single, already running preview. See README section 6.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFileSync} from "node:fs";
import chromium from "@sparticuz/chromium";
import {chromium as playwright} from "playwright-core";

const origin = "http://127.0.0.1:" + (process.env.PORT || 8766);
const engine = process.argv[2];
assert(["grpc", "scrcpy"].includes(engine), "node benchmark.mjs grpc|scrcpy");
const processes = Object.entries({python: process.env.PREVIEW_PID, qemu: process.env.EMULATOR_PID})
  .filter(([, pid]) => pid);
const hz = Number(execFileSync("getconf", ["CLK_TCK"]));
const frames = [];

function sample() {
  return processes.map(([, pid]) => {
    const stat = readFileSync("/proc/" + pid + "/stat", "utf8").split(" ");
    const rss = readFileSync("/proc/" + pid + "/status", "utf8").match(/VmRSS:\s+(\d+)/);
    return {ticks: Number(stat[13]) + Number(stat[14]), rssMiB: Math.round(rss[1] / 1024)};
  });
}

async function measure(run) {
  frames.length = 0;
  const start = sample(), time = performance.now();
  await run();
  const seconds = (performance.now() - time) / 1000, end = sample();
  const bytes = frames.reduce((total, frame) => total + frame, 0);
  const stats = {seconds: +seconds.toFixed(2), frames: frames.length, bytes,
                 kbps: Math.round(8 * bytes / seconds / 1000),
                 fps: +(frames.length / seconds).toFixed(1)};
  processes.forEach(([name], i) => {
    stats[name] = {cpuPercent: Math.round(100 * (end[i].ticks - start[i].ticks) / hz / seconds),
                   rssMiB: end[i].rssMiB};
  });
  return stats;
}

function distribution(values) {
  const a = values.slice().sort((x, y) => x - y);
  return {p50: (a[a.length / 2 - 1] + a[a.length / 2]) / 2, p95: a[Math.ceil(.95 * a.length) - 1]};
}

const browser = await playwright.launch({args: chromium.args, executablePath: await chromium.executablePath()});
try {
  const page = await browser.newPage({viewport: {width: 520, height: 900}});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("websocket", ws => ws.on("framereceived", ({payload}) => {
    if (typeof payload !== "string") frames.push(payload.length);
  }));
  await page.goto(origin);
  await page.locator("#screen").waitFor({state: "visible", timeout: 120000});
  async function check() {
    const status = await (await page.request.get(origin + "/api/status")).json();
    assert.equal(status.transport, engine, JSON.stringify(status));
    assert.equal(status.error, "");
    return status;
  }
  const {quality, codec, width, height, max_fps} = await check();
  await page.evaluate(() => {
    const screen = document.getElementById("screen");
    const sample = document.createElement("canvas");
    sample.width = 144;
    sample.height = 64;
    const g = sample.getContext("2d", {willReadFrequently: true});
    const read = () => {
      g.drawImage(screen, .25 * screen.width, .395 * screen.height, .56 * screen.width,
                  .22 * screen.height, 0, 0, 144, 64);
      return g.getImageData(0, 0, 144, 64).data;
    };
    // A background pixel outside the dialog follows the dimming animation.
    window.shade = () => {
      g.drawImage(screen, Math.floor(.065 * screen.width), Math.floor(.35 * screen.height), 1, 1, 0, 0, 1, 1);
      return g.getImageData(0, 0, 1, 1).data[0];
    };
    window.addEventListener("click", () => {
      window.result = null;
      const start = performance.now(), before = read(), opening = shade() > 175;
      let first;
      function compare() {
        const elapsed = Math.round(performance.now() - start);
        if (!first) {
          const after = read();
          let diff = 0;
          for (let i = 0; i < after.length; i += 4) {
            if (Math.abs(after[i] - before[i]) > 6 || Math.abs(after[i+1] - before[i+1]) > 6 ||
                Math.abs(after[i+2] - before[i+2]) > 6) diff++;
          }
          if (diff > 25) first = elapsed;
        }
        if (first && (opening ? shade() < 160 : shade() > 195)) {
          window.result = {first, dialog: elapsed, opening};
        } else if (elapsed < 7000) requestAnimationFrame(compare);
      }
      requestAnimationFrame(compare);
    }, true);
  });
  const clicks = [];
  async function click(opening) {
    const box = await page.locator("#screen").boundingBox();
    await page.mouse.click(box.x + box.width * (opening ? .5 : 768 / 1080),
                           box.y + box.height * (opening ? .525 : 1327 / 2400));
    const result = await page.waitForFunction(() => window.result, null, {timeout: 7500});
    const value = await result.jsonValue();
    assert.equal(value.opening, opening);
    clicks.push(value);
    await page.waitForTimeout(220);
  }
  await page.waitForTimeout(1200);
  if (await page.evaluate(() => shade() < 175)) await click(false);
  await click(true);
  await click(false);
  clicks.length = 0;
  const idle = await measure(() => page.waitForTimeout(5000));
  const active = await measure(async () => {
    for (let i = 0; i < 20; i++) {
      await click(true);
      await click(false);
    }
  });
  await check();
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({engine, quality, codec, width, height, max_fps,
                              clicks: clicks.length, firstMs: distribution(clicks.map(c => c.first)),
                              dialogMs: distribution(clicks.map(c => c.dialog)), idle, active}, null, 2));
} finally {
  await browser.close();
}
