import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const base = new URL(process.argv[2] || "http://127.0.0.1:8708/");
const paths = [
  ...readFileSync("dist/sitemap.xml", "utf8").matchAll(/<loc>(.*?)<\/loc>/g),
].map((m) => new URL(m[1]).pathname);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
try {
  const page = await browser.newPage({
    permissions: ["clipboard-read", "clipboard-write"],
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text().slice(0, 200));
  });
  for (const width of [1360, 390]) {
    await page.setViewportSize({ width, height: 840 });
    for (const path of paths) {
      const response = await page.goto(new URL(path, base).href);
      assert.equal(response.status(), 200, path);
      await page.evaluate(() => document.fonts.ready);
      assert.equal(
        await page.evaluate(() => document.body.scrollWidth <= innerWidth),
        true,
        path + " overflows",
      );
      assert.equal(await page.locator("h1:visible").count(), 1, path);
      assert.equal(
        await page.locator("nav a[aria-current]").getAttribute("href"),
        path,
      );
    }
    await page.goto(base.href);
    const code = page.locator("pre code").first();
    await page.locator(".copy").first().click();
    assert.equal(
      await page.evaluate(() => navigator.clipboard.readText()),
      await code.textContent(),
    );
    await page.keyboard.press("/");
    await page.locator("input").fill("placement");
    await page.waitForSelector(".match", { timeout: 5000 });
    await page.keyboard.press("Enter");
    await page.waitForURL("**/getting-started/#select-a-deployment-profile");
    if (width < 600) await page.click("#menu");
    await page.click('#sidebar a[href="/experiments/"]');
    await page.waitForURL("**/experiments/");
    await page.click("#theme");
    console.log(
      width +
        "px: " +
        paths.length +
        " pages, code copy, search and navigation passed",
    );
  }
  assert.deepEqual([...new Set(errors)], []);
} finally {
  await browser.close();
}
