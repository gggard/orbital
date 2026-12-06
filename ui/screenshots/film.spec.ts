import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { expect, test, type BrowserContext, type Locator, type Page } from "@playwright/test";
import { createAppViaApi, openTab, stateChip, waitForAppState } from "../e2e/helpers";
import { CONSOLE_URL } from "../playwright.screenshots.config";

// The landing page's demo film (docs/index.html, the README): one deploy,
// recorded from the real console on the demo platform at a film's pace
// (playwright.film.config.ts). Regenerate with `make docs-film`, which runs
// this and then screenshots/film.sh to encode docs/images/deploy-demo.*.
//
// Paced for people: every step waits for what the viewer should see (a UI
// state), then holds it for a moment (`pause`) so it can be read.
//
// The camera is Chromium's screencast (crisp JPEG frames, each with its
// time) rather than Playwright's video, whose bitrate blurs small text:
// test-results/film/frames/ holds the frames and frames.txt an ffmpeg concat
// list with each frame's duration.

const FILM_DIR = "test-results/film";
const SIZE = { width: 1280, height: 720 };

// A visible pointer, a click ripple and the shortcut being pressed: headless
// Chromium draws no cursor of its own. pointer-events: none, above everything.
const OVERLAY = `
(() => {
  const css = \`
    #film-cursor { position: fixed; left: 0; top: 0; width: 22px; height: 22px;
      z-index: 2147483647; pointer-events: none; transform: translate(-100px, -100px);
      transition: transform 40ms linear; }
    #film-cursor svg { filter: drop-shadow(0 1px 2px rgba(0,0,0,.35)); }
    .film-ripple { position: fixed; z-index: 2147483646; pointer-events: none;
      width: 36px; height: 36px; margin: -18px 0 0 -18px; border-radius: 50%;
      border: 3px solid rgba(37, 99, 235, .75); animation: film-ripple .5s ease-out forwards; }
    @keyframes film-ripple { from { transform: scale(.3); opacity: 1 } to { transform: scale(1.4); opacity: 0 } }
    #film-keys { position: fixed; left: 50%; bottom: 48px; transform: translateX(-50%);
      z-index: 2147483647; pointer-events: none; padding: 10px 18px; border-radius: 12px;
      background: rgba(15, 23, 42, .85); color: #fff; font: 600 22px/1 system-ui, sans-serif;
      letter-spacing: .04em; opacity: 0; transition: opacity .2s; }
  \`;
  const install = () => {
    const style = document.createElement("style");
    style.textContent = css;
    document.head.appendChild(style);
    const cursor = document.createElement("div");
    cursor.id = "film-cursor";
    cursor.innerHTML = '<svg width="22" height="22" viewBox="0 0 22 22"><path d="M3 2l14 8.5-6.2 1.3L7.6 18z" fill="#111827" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/></svg>';
    document.body.appendChild(cursor);
    const keys = document.createElement("div");
    keys.id = "film-keys";
    document.body.appendChild(keys);
    const last = sessionStorage.getItem("film-cursor");
    if (last) cursor.style.transform = last;
    addEventListener("mousemove", (e) => {
      cursor.style.transform = "translate(" + (e.clientX - 3) + "px, " + (e.clientY - 2) + "px)";
      sessionStorage.setItem("film-cursor", cursor.style.transform);
    }, true);
    addEventListener("mousedown", (e) => {
      const r = document.createElement("div");
      r.className = "film-ripple";
      r.style.left = e.clientX + "px";
      r.style.top = e.clientY + "px";
      document.body.appendChild(r);
      setTimeout(() => r.remove(), 600);
    }, true);
    let hide;
    addEventListener("keydown", (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.length !== 1) return;
      keys.textContent = (e.metaKey ? "⌘ " : "Ctrl ") + e.key.toUpperCase();
      keys.style.opacity = "1";
      clearTimeout(hide);
      hide = setTimeout(() => (keys.style.opacity = "0"), 1100);
    }, true);
  };
  if (document.body) install();
  else addEventListener("DOMContentLoaded", install);
})();
`;

/** Records the page's frames, from start() to stop(). */
async function camera(context: BrowserContext, page: Page) {
  const dir = `${FILM_DIR}/frames`;
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const cdp = await context.newCDPSession(page);
  const frames: { file: string; t: number }[] = [];
  cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
    const file = `frame-${String(frames.length).padStart(5, "0")}.jpg`;
    writeFileSync(`${dir}/${file}`, Buffer.from(data, "base64"));
    frames.push({ file, t: metadata.timestamp ?? Date.now() / 1000 });
    void cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });
  return {
    start: () =>
      cdp.send("Page.startScreencast", {
        format: "jpeg",
        quality: 92,
        maxWidth: SIZE.width,
        maxHeight: SIZE.height,
      }),
    async stop() {
      const end = Date.now() / 1000;
      await cdp.send("Page.stopScreencast");
      expect(frames.length, "the screencast sent no frames").toBeGreaterThan(10);
      // the concat demuxer: each frame lasts until the next one (the last one
      // until the end), then the last frame again, as the format wants
      const list = frames.flatMap((f, i) => [
        `file 'frames/${f.file}'`,
        `duration ${Math.max((frames[i + 1]?.t ?? end) - f.t, 0.001).toFixed(3)}`,
      ]);
      list.push(`file 'frames/${frames.at(-1)!.file}'`);
      writeFileSync(`${FILM_DIR}/frames.txt`, list.join("\n") + "\n");
    },
  };
}

/** Holds the picture for people to read it. */
const pause = (page: Page, ms: number) => page.waitForTimeout(ms);

/** Moves the pointer to the element at a human pace, and clicks it. */
async function glideClick(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded();
  const box = (await target.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 24 });
  await pause(page, 250);
  await target.click();
}

test("demo film", async ({ browser, playwright }) => {
  const request = await playwright.request.newContext({ baseURL: CONSOLE_URL });
  // a small fleet, built before the camera rolls
  const fleet = [
    {
      slug: "sales-dashboard",
      repo_url: "https://github.com/acme/sales-dashboard",
      main_file: "dashboard.py",
      tags: ["finance"],
    },
    {
      slug: "handbook",
      repo_url: "https://github.com/acme/handbook",
      app_type: "static",
      build_command: "npm run build",
      output_dir: "dist",
      tags: ["docs"],
    },
    {
      slug: "support-assistant",
      repo_url: "https://github.com/acme/support-assistant",
      app_type: "python",
      start_command: "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py",
      tags: ["ml"],
    },
  ];
  const apps = [];
  for (const body of fleet) apps.push(await createAppViaApi(request, body));
  // and one for "Needs attention" (the simulated build of "broken" fails)
  const failing = await createAppViaApi(request, {
    slug: "churn-model",
    repo_url: "https://github.com/acme/churn-model",
    branch: "broken",
    tags: ["ml"],
  });
  for (const app of apps) await waitForAppState(request, app.id, "running");
  await waitForAppState(request, failing.id, "build_failed");

  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    viewport: SIZE,
    deviceScaleFactor: 1,
    colorScheme: "light",
    locale: "en-US",
    timezoneId: "UTC",
  });
  await context.addInitScript(OVERLAY);
  const page = await context.newPage();
  const film = await camera(context, page);

  // -- the apps overview ---------------------------------------------------------------
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "sales-dashboard" })).toBeVisible();
  await expect(page.getByText(/^Needs attention/).first()).toBeVisible();
  // the cards' CPU and memory, from the metrics the demo feeds
  await expect(page.locator("body")).toContainText(/CPU\s*\d+m/);
  await page.waitForLoadState("networkidle");
  await page.mouse.move(980, 420);
  await pause(page, 300);
  await film.start(); // no blank first frames
  await pause(page, 2200);

  // -- New app: the repository first ---------------------------------------------------
  await glideClick(page, page.getByRole("button", { name: "New app", exact: true }));
  const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
  await expect(dialog).toBeVisible();
  await pause(page, 700);
  const repoUrl = dialog.getByLabel("Git repository URL");
  await glideClick(page, repoUrl);
  await pause(page, 400);
  // pasted, as the dialog asks (typed, the name would follow every keystroke)
  await repoUrl.fill("https://github.com/acme/forecast");
  // the check finds a Streamlit app and fills in the name
  await expect(dialog.locator("#new-app-repo-check")).toContainText("found app.py");
  await expect(dialog.getByLabel(/^Name/)).toHaveValue("forecast");
  await pause(page, 2600);
  const deploy = dialog.getByRole("button", { name: "Deploy forecast" });
  await expect(deploy).toBeEnabled();
  await glideClick(page, deploy);

  // -- the app page: building ---------------------------------------------------------
  await expect(page).toHaveURL(/\/apps\/[^/]+$/);
  await expect(page.getByRole("heading", { name: "forecast" })).toBeVisible();
  await expect(stateChip(page)).toHaveText("building");
  await pause(page, 600);
  const buildsTab = page.getByRole("tab", { name: "Builds", exact: true });
  await glideClick(page, buildsTab);
  await openTab(page, "Builds");
  // the running build opens by itself; its log grows stage by stage
  await expect(page.getByText("--- detect ---").or(page.getByText(/^detect/i)).first()).toBeVisible();
  await page.mouse.move(1150, 640, { steps: 20 });
  // until the image is pushed and the app rolls out
  await expect(stateChip(page)).toHaveText(/deploying|running/, { timeout: 60_000 });
  await pause(page, 1500);
  await expect(stateChip(page)).toHaveText("running", { timeout: 30_000 });
  // the build's row and log catch up (they refresh on their own)
  await expect(page.getByText("building…")).toHaveCount(0, { timeout: 15_000 });
  await pause(page, 1200);
  // fold the build's output: the last stage says the image is serving
  await glideClick(page, page.getByRole("button", { name: /^done: Build\b/, expanded: true }));
  await expect(page.getByText("serving now")).toBeVisible();
  await pause(page, 2200);

  // -- the Overview's Live card ---------------------------------------------------------
  await glideClick(page, page.getByRole("tab", { name: "Overview", exact: true }));
  await openTab(page, "Overview");
  await expect(page.getByRole("heading", { name: "Live", exact: true })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.mouse.move(1000, 600, { steps: 20 });
  await pause(page, 3000);

  // -- ⌘K: back to the apps -------------------------------------------------------------
  await page.keyboard.press("Control+k");
  const palette = page.getByRole("combobox", { name: "Jump to an app or page" });
  await expect(palette).toBeFocused();
  await pause(page, 600);
  await palette.pressSequentially("apps", { delay: 110 });
  await expect(page.getByRole("option").first()).toContainText("Apps");
  await pause(page, 700);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "forecast" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await pause(page, 3000);

  await film.stop();
  await context.close();
  await request.dispose();
});
