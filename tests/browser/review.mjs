// E-REV-01 (REV-01 to REV-04): an officer signs in, opens the list, opens a loan, records a decision and sees it.
// E-REV-02 (REV-06): then dismisses the loan, which hides it, and brings it back with another decision.
// Also fails if a page asks any other host for anything (SEC-04).
//   BASE_URL=http://127.0.0.1:8000 OFFICER=name PASSWORD=... node tests/browser/review.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");

const { BASE_URL, OFFICER, PASSWORD, SHOTS } = process.env;
const browser = await chromium.launch();
const page = await browser.newPage({ ignoreHTTPSErrors: true, viewport: { width: 1360, height: 900 } });
const outside = [], problems = [];
page.on("request", (r) => { if (!r.url().startsWith(BASE_URL) && !r.url().startsWith("data:")) outside.push(r.url()); });
page.on("pageerror", (e) => problems.push(String(e)));
page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("401")) problems.push(m.text()); });
const shot = (name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });

try {
  await page.goto(BASE_URL);
  await page.getByLabel("Username").fill(OFFICER);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();

  await page.getByRole("heading", { name: /loans? (to review|reviewed)$/ }).waitFor();
  const rows = page.locator("table.list tbody tr");
  await rows.first().waitFor();
  const total = await rows.count();
  const ranks = await page.locator("table.list td.rank").allInnerTexts();
  assert.deepEqual(ranks.map(Number), ranks.map((_, i) => i + 1), "the list is in rank order");
  await shot("list");

  const sector = await page.getByLabel("Sector").locator("option").nth(1).getAttribute("value");
  await page.getByLabel("Sector").selectOption(sector);
  await page.getByText(new RegExp(`of ${total} loans?$`)).waitFor();
  assert.ok((await rows.count()) <= total);
  await page.getByRole("button", { name: "Clear" }).click();
  await page.waitForFunction((n) => document.querySelectorAll("table.list tbody tr").length === n, total);

  const loan = await rows.first().getByRole("link").innerText();
  const main = await rows.first().locator(".why").innerText();
  await rows.first().getByRole("link").click();
  await page.getByRole("heading", { name: loan }).waitFor();
  assert.equal(await page.locator(".reasons li p").first().innerText(), main, "the main reason comes first");
  await page.locator("figure").getByText("Days late", { exact: true }).waitFor();

  const note = `Checked ${Date.now()}`;
  await page.getByRole("radio", { name: "Contact borrower" }).check();
  await page.keyboard.press("Tab");
  assert.ok(await page.getByLabel("Note").evaluate((e) => e === document.activeElement), "Tab goes from the choice to the note");
  await page.getByLabel("Note").fill(note);
  await page.getByRole("button", { name: "Save decision" }).click();
  await page.locator(".history li", { hasText: note }).filter({ hasText: OFFICER }).filter({ hasText: "Contact borrower" }).waitFor();
  await shot("loan");

  await page.getByRole("link", { name: "Weekly list" }).first().click();
  await rows.first().getByText("Contact borrower").waitFor();
  await page.getByText(new RegExp(`^[1-9]\\d* of ${total} reviewed$`)).waitFor();

  const open = page.locator("table.list").getByRole("link", { name: loan, exact: true });
  await open.click();
  await page.getByRole("radio", { name: "Not a concern" }).check();
  await page.getByRole("button", { name: "Save decision" }).click();
  await page.getByText("Hidden from the weekly list").waitFor();
  await page.getByRole("link", { name: "Weekly list" }).first().click();
  await page.getByText("Hidden as not a concern").click();
  assert.equal(await open.count(), 0, "a dismissed loan leaves the list");
  await shot("hidden");
  await page.getByRole("link", { name: loan, exact: true }).click();
  await page.getByRole("radio", { name: "Keep watching" }).check();
  await page.getByRole("button", { name: "Save decision" }).click();
  await page.getByText("Hidden from the weekly list").waitFor({ state: "detached" });
  await page.getByRole("link", { name: "Weekly list" }).first().click();
  await open.waitFor();

  assert.deepEqual(outside, [], "no request leaves the server");
  assert.deepEqual(problems, [], "no browser errors");
  console.log(`PASS E-REV-01, E-REV-02: ${total} loans listed; ${loan} was decided, hidden and brought back`);
} catch (e) {
  await shot("failure");
  throw e;
} finally {
  await browser.close();
}
