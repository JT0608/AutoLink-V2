import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { resolve } from "node:path";
import { existsSync, readFileSync } from "node:fs";
const url = "http://127.0.0.1:18765";
const mode = process.argv.includes("--live") ? "live" : "replay";
const live = mode === "live";
const focused = process.argv.includes("--scenes");
const voice = process.argv.includes("--voice");
if ((focused || voice) && live) throw Error("场景测试仅支持本地回放");
const ledger = resolve("../reports/phase35_amap_attempts.txt");
if (live && existsSync(ledger))
  throw Error("本阶段已有高德请求记录，请复用原始结果，不要重跑");
const server = spawn(
  process.platform === "win32"
    ? resolve("../.venv/Scripts/python.exe")
    : "python",
  ["-m", "uvicorn", "autolink.api:app", "--port", "18765", "--no-access-log"],
  {
    cwd: "..",
    windowsHide: true,
    env: {
      ...process.env,
      AUTOLINK_MODE: mode,
      AUTOLINK_PHASE35_SMOKE: live ? "1" : "0",
      AUTOLINK_DB: ".local/smoke-" + Date.now() + ".sqlite",
    },
  },
);
try {
  await Promise.race([
    new Promise((resolve, reject) => {
      server.stderr.on("data", (s) => {
        if (s.toString().includes("Uvicorn running")) resolve(true);
      });
      server.on("exit", () =>
        reject(Error("测试服务启动失败，请检查 18765 端口")),
      );
    }),
    new Promise((_, reject) =>
      setTimeout(() => reject(Error("启动超时")), 15000).unref(),
    ),
  ]);
  const browser = await chromium.launch({
    channel: process.platform === "win32" ? "msedge" : undefined,
    headless: true,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
    });
    const errors = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push("browser console.error");
    });
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(mode === "live" ? 90000 : 8000);
    assert.deepEqual(await (await page.request.get(url + "/health")).json(), {
      mode,
      configured: true,
    });
    const assets = new Set();
    if (!live) {
      await page.route("**/*", (route) => {
        const req = route.request();
        if (new URL(req.url()).origin !== url) {
          errors.push("unexpected external request");
          return route.abort();
        }
        return route.continue();
      });
      page.on("response", (res) => {
        const type = res.request().resourceType();
        if (["script", "stylesheet"].includes(type)) {
          if (
            res.status() !== 200 ||
            !res
              .headers()
              ["content-type"]?.includes(
                type === "script" ? "javascript" : "css",
              )
          )
            errors.push("invalid " + type);
          else assets.add(type);
        }
      });
    }
    if (voice)
      await page.addInitScript(() => {
        Object.defineProperty(window, "SpeechRecognition", {
          value: class {
            start() {
              window.listener = this;
            }
            abort() {
              window.listener = null;
            }
          },
        });
        Object.defineProperty(window, "SpeechSynthesisUtterance", {
          value: class {
            constructor(text) {
              this.text = text;
            }
          },
        });
        Object.defineProperty(window, "speechSynthesis", {
          value: {
            cancel() {},
            speak(u) {
              window.spoken = u.text;
              setTimeout(() => u.onend(), 40);
            },
          },
        });
      });
    await page.goto(url);
    if (!live) assert.equal(assets.size, 2);
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).first().click();
    if (voice) {
      const hear = async (text) => {
        await page.waitForFunction(() => !!window.listener);
        await page.evaluate((t) => {
          const result = [{ transcript: t }];
          result.isFinal = true;
          window.listener.onresult({ resultIndex: 0, results: [result] });
        }, text);
      };
      await page.locator(".saveDrive:enabled").waitFor();
      for (const width of [1440, 390, 320]) {
        await page.setViewportSize({
          width,
          height: width === 1440 ? 900 : 780,
        });
        assert(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        );
        await page.screenshot({
          path: "../.local/drive-" + width + ".png",
          fullPage: true,
        });
      }
      await click("开启免提");
      await hear("你好车机，直接回家");
      await page.waitForFunction(
        () => window.spoken?.includes("确认保存") && !!window.listener,
      );
      assert.match(await page.evaluate(() => window.spoken), /18点35分/);
      await hear("取消保存");
      await hear("确认保存");
      assert.equal(await page.locator(".saveDrive:enabled").count(), 1);
      await hear("你好车机，播报行程");
      await hear("确认保存。");
      await page.locator(".saveDrive").filter({ hasText: "已保存" }).waitFor();
      await page.waitForFunction(
        () => window.spoken?.includes("已保存") && !!window.listener,
      );
      await click("关闭免提");
      await page.evaluate(() => document.activeElement.blur());
      await page.keyboard.press("Space");
      await page.waitForFunction(() => !!window.listener);
      await page.evaluate(() =>
        window.listener.onerror({ error: "not-allowed" }),
      );
      await page.getByText(/麦克风未授权/).waitFor();
      await click("文字输入");
      assert.deepEqual(errors, []);
      console.log("Voice simulation passed");
    } else {
      await click("详情");
      if (focused) {
        const waitText = (selector, text) =>
          page.locator(selector).filter({ hasText: text }).first().waitFor();
        const scenes = [
          "多任务规划",
          "多轮修改",
          "强制顺序冲突",
          "偏好纠错",
          "部分查询失败",
          "历史版本恢复",
        ];
        async function ready() {
          await page.locator("button[aria-label='场景演示']:enabled").waitFor();
          assert.equal(await page.locator("[role=alert]").count(), 0);
          assert(
            await page.evaluate(
              () => document.documentElement.scrollWidth <= innerWidth,
            ),
          );
        }
        const capture = async (name) => {
          if (process.env.CAPTURE) {
            await page.waitForTimeout(350);
            await page.screenshot({
              path: "../.local/phase54-" + name + ".png",
              fullPage: true,
            });
          }
        };
        await waitText(".headline", "推荐行程");
        await ready();
        await capture("desktop");
        const ids = new Set();
        for (const [i, name] of scenes.entries()) {
          await click("场景演示");
          assert.equal(await page.locator(".scenes button").count(), 6);
          if (!i) await capture("menu");
          await click(name);
          await waitText(".sceneLabel", name);
          await ready();
          const sid = await page.evaluate(() =>
            localStorage.getItem("auto-replay"),
          );
          assert(sid && !ids.has(sid));
          ids.add(sid);
          const answer = await (
            await page.request.get(url + "/sessions/" + sid)
          ).json();
          assert.equal(answer.mode, "replay");
          assert.equal(answer.model_calls, 0);
          assert.equal(answer.revision, i === 1 || i === 5 ? 2 : 1);
          assert.equal(
            answer.status,
            [
              "recommended",
              "recommended",
              "no_feasible",
              "recommended",
              "partial",
              "recommended",
            ][i],
          );
          assert.equal(await page.locator(".rail li").count(), 7);
          if (i === 0) {
            const path = page.locator(".activePath").first();
            const d = await path.getAttribute("d");
            await click("预览快充 A");
            await waitText(".warn", "迟到");
            assert.notEqual(await path.getAttribute("d"), d);
            assert(
              await page.getByRole("button", { name: "确认行程" }).isDisabled(),
            );
            await click("快充 B");
            assert.equal(await path.getAttribute("d"), d);
            await page.setViewportSize({ width: 390, height: 844 });
            await ready();
            await capture("mobile");
            for (const width of [320, 768, 1024]) {
              await page.setViewportSize({ width, height: 768 });
              await ready();
              assert(
                await page
                  .locator(".trace")
                  .evaluate((el) => el.scrollWidth <= el.clientWidth),
              );
            }
            await page.setViewportSize({ width: 1440, height: 900 });
          }
          if (i === 1) {
            assert(
              !answer.intent.pickup && answer.intent.charge_minutes === 15,
            );
            await page.locator(".query").click();
            assert.equal(await page.locator("dialog section").count(), 2);
            await capture("context");
            await click("查看第 1 轮路线与轨迹");
            await ready();
            await waitText(".headline", "历史版本");
            await click("恢复最新会话");
            await ready();
            await waitText(".query", "第 2 轮");
          }
          if (i === 2) {
            assert.equal(answer.execution.source, "probe-02");
            assert(
              await page.getByRole("button", { name: "确认行程" }).isDisabled(),
            );
            await waitText(".tags", "必须先充电");
            await waitText(".arrival", "18:59");
            await waitText(".headline", "18:56");
            await capture("strict");
          }
          if (i === 3) {
            await waitText(".execution", "probe-01");
            await waitText(".correction", "charge_first");
            assert.equal(answer.coverage.total, 4);
            await waitText(".arrival", "18:55");
            await waitText(".headline", "18:56");
            await capture("trace");
          }
          if (i === 4) {
            assert.equal(answer.coverage.failed, 1);
            await capture("partial");
            await click("重新查询");
            await ready();
            await waitText(".headline", "推荐行程");
          }
          if (i === 5) {
            await waitText(".headline", "历史版本");
            await waitText(".query", "第 1 轮");
            await capture("history");
            await click("恢复最新会话");
            await ready();
            await waitText(".query", "第 2 轮");
            await waitText(".timeline", "10 分钟");
          }
          console.log(name, "passed");
        }
        assert.deepEqual(errors, []);
        console.log("6/6 scenes and assets passed, no console errors");
      } else {
        if (mode === "replay") {
          await page.getByText("18:59", { exact: true }).first().waitFor();
          await page
            .locator(".city title")
            .filter({ hasText: "快递点" })
            .waitFor({ state: "attached" });
          if (process.env.CAPTURE)
            await page.screenshot({ path: "../.local/cockpit.png" });
          await click("快充 A");
          assert.equal(
            await page.getByRole("button", { name: "确认行程" }).isEnabled(),
            false,
          );
          await click("快充 B");
          await click("确认行程");
          await click("确认保存");
          await page.getByText("已保存", { exact: true }).first().waitFor();
          await click("模拟拥堵");
          await page
            .locator(".headline")
            .filter({ hasText: "暂无可行方案" })
            .waitFor();
          await click("取消取件");
          await page.getByText("18:56", { exact: true }).first().waitFor();
          await page.reload();
          await page.getByText("18:56", { exact: true }).first().waitFor();
          await click("新会话");
          await click("历史会话");
          await page.locator("dialog .record").first().click();
          await page.getByText("18:56", { exact: true }).first().waitFor();
          await click("我的行程");
          await page.locator("dialog .record").first().click();
          await page.getByText("18:59", { exact: true }).first().waitFor();
          await page.setViewportSize({ width: 390, height: 844 });
          await page
            .locator(".city title")
            .filter({ hasText: "快递点" })
            .waitFor({ state: "attached" });
          assert(
            await page.evaluate(
              () => document.documentElement.scrollWidth <= innerWidth,
            ),
          );
          if (process.env.CAPTURE)
            await page.screenshot({
              path: "../.local/mobile.png",
              fullPage: true,
            });
          assert.deepEqual(errors, []);
          console.log("Cockpit replay passed");
          await page.setViewportSize({ width: 1440, height: 900 });
          await click("恢复最新会话");
          await page.getByText("18:56", { exact: true }).first().waitFor();
          await click("新会话");
          await click("回执纠错演示");
          await page
            .locator(".execution")
            .filter({ hasText: "probe-01" })
            .waitFor();
          assert.match(await page.locator(".execution").innerText(), /1262/);
          assert.match(
            await page.locator(".correction").first().innerText(),
            /charge_first/,
          );
          await page.setViewportSize({ width: 390, height: 844 });
          await page.locator(".execution summary").click();
          assert(
            await page
              .locator(".trace")
              .evaluate((el) => el.scrollWidth <= el.clientWidth),
          );
          await page.setViewportSize({ width: 1440, height: 900 });
          await page.locator(".trace button").click();
          await click("新会话");
          await click("取件充电回家");
          await click("模拟缺失");
          await page
            .locator(".headline")
            .filter({ hasText: "路线查询不完整" })
            .waitFor();
          assert.equal(
            await page.getByRole("button", { name: "确认行程" }).isEnabled(),
            false,
          );
          await click("重新查询");
          await page
            .locator(".headline")
            .filter({ hasText: "推荐行程" })
            .waitFor();
          await click("新会话");
        }
        async function submit(text, revision, expected) {
          const input = page.getByRole("textbox");
          await input.fill(text);
          const response = page.waitForResponse((x) =>
            x.url().endsWith("/sessions/stream"),
          );
          await click("发送");
          const res = await response;
          assert(
            res.ok() &&
              res.headers()["content-type"].startsWith("text/event-stream"),
          );
          const frames = (await res.text())
            .trim()
            .split("\n\n")
            .map((x) => JSON.parse(x.split("\n")[1].slice(6)));
          const result = frames.at(-1),
            steps = frames.slice(1, -1);
          await page.locator(".query").filter({ hasText: text }).waitFor();
          const timing = await page.evaluate(() =>
            Object.fromEntries(
              ["first", "end"].map((name) => [
                name,
                Math.round(
                  performance.getEntriesByName("sse-" + name).at(-1)?.duration,
                ),
              ]),
            ),
          );
          assert(timing.first >= 0 && timing.end >= timing.first);
          console.log(
            JSON.stringify({
              revision,
              status: result.status,
              steps,
              model: result.model_calls,
              map: result.map_calls,
              warnings: result.warnings?.length,
              timing,
              coverage: result.coverage,
              calls: result.calls,
            }),
          );
          assert.equal(result.revision, revision);
          assert.equal(result.coverage.failed, 0);
          assert.equal(result.coverage.total, result.coverage.succeeded);
          assert.equal(
            result.calls.length,
            result.model_calls + result.map_calls,
          );
          assert(expected.includes(result.status));
          assert.equal(steps[0].node, "interpret");
          assert.equal(frames[0].session_id, result.session_id);
          if (result.status !== "cancelled") {
            await page
              .locator(".city title")
              .first()
              .waitFor({ state: "attached" });
            console.log(await page.locator(".maplabel").innerText());
            assert.equal(steps.at(-1).node, "calculate");
          }
          return result;
        }
        const first = await submit(
          live
            ? "先去北京南站取快递，取件5分钟，再充电15分钟，最后回家，最多绕120分钟，今天23:59前到家"
            : "先取快递，再快充15分钟，回家，最多绕10分钟，19:00前到家",
          1,
          ["recommended", "no_feasible"],
        );
        const intent = first.intent;
        assert.equal(intent.max_extra_minutes, live ? 120 : 10);
        assert.equal(intent.stop, live ? "charge" : "fast_charge");
        assert.equal(intent.destination, "家");
        assert.equal(intent.pickup, live ? "北京南站" : "快递点");
        assert.equal(intent.pickup_minutes, 5);
        assert.equal(intent.charge_minutes, 15);
        assert.equal(intent.order, "pickup_first");
        assert.equal(intent.deadline, live ? "23:59" : "19:00");
        assert(
          first.options.length > 0 &&
            first.coverage.total === first.options.length,
        );
        assert(first.map_calls <= 7);
        const cutoff = Date.parse(
          first.departure.slice(0, 11) + intent.deadline + ":00+08:00",
        );
        for (const o of first.options) {
          assert.equal(o.stops.length, 2);
          assert(o.stops[0].includes(intent.pickup));
          assert.equal(
            o.extra_seconds,
            Math.max(0, o.drive_seconds - first.direct_seconds),
          );
          assert.equal(
            Date.parse(o.arrival) - Date.parse(first.departure),
            (o.drive_seconds + 1200) * 1000,
          );
          assert.equal(
            o.slack_seconds,
            (cutoff - Date.parse(o.arrival)) / 1000,
          );
          assert.equal(
            o.feasible,
            o.slack_seconds >= 0 &&
              o.extra_seconds <= intent.max_extra_minutes * 60,
          );
        }
        if (first.status === "recommended") {
          assert(
            first.options.some((o) => o.id === first.best_id && o.feasible),
          );
          await click("确认行程");
          await click("确认保存");
          await page.getByText("已保存", { exact: true }).first().waitFor();
          await page.reload();
          await page.getByText("已保存", { exact: true }).first().waitFor();
        } else {
          assert(!first.best_id && !first.options.some((o) => o.feasible));
          assert.equal(
            await page.getByRole("button", { name: "确认行程" }).isEnabled(),
            false,
          );
        }
        const cancelled = await submit("取消整个行程", 2, ["cancelled"]);
        assert.equal(cancelled.session_id, first.session_id);
        assert.equal(cancelled.map_calls, 0);
        await page
          .locator(".headline")
          .filter({ hasText: "行程已取消" })
          .waitFor();
        assert.equal(
          await page.getByRole("button", { name: "确认行程" }).count(),
          0,
        );
        assert.deepEqual(errors, []);
        console.log("SSE and itinerary check passed", mode, first.status);
      }
    }
  } finally {
    await browser.close();
  }
} finally {
  server.kill();
  if (live)
    console.log(
      "高德请求预留次数",
      existsSync(ledger)
        ? readFileSync(ledger, "ascii").trim().split(/\r?\n/).length
        : 0,
    );
}
