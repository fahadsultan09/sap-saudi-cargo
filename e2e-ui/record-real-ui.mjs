/**
 * Real browser automation (Playwright) with on-disk video recording.
 * Records Keycloak login → notifications → Assigned to Me → open case → Approve.
 */
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import crypto from "crypto";
import { spawnSync } from "child_process";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.join(__dirname, "output");
const VIDEO_DIR = path.join(OUT_DIR, "video");
const FINAL_MP4 = path.join(
  "/Users/muhammadumair/Desktop/Saudi Cargo/docs",
  "AP_Real_UI_Automation.mp4"
);
const DESKTOP_MP4 = "/Users/muhammadumair/Desktop/AP_Real_UI_Automation.mp4";

const BASE = "http://localhost:8000";
const AP_CORE = "http://127.0.0.1:8002";
const AP_KEY = "local-dev-key-de2c9a51d1000cc5736354bb";

const APPROVER = { user: "faizan.saleem", pass: "faizan" };
const PROCESSOR = { user: "faizan", pass: "faizan" };

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function seedPendingFirstApproval() {
  // Use Python/httpx (same as API E2E) so multipart matches AP Core expectations.
  const py = `
import hashlib, uuid, json, httpx
BASE=${JSON.stringify(AP_CORE)}
KEY=${JSON.stringify(AP_KEY)}
SERVICE={"x-ap-core-key": KEY}
PROC={**SERVICE, "X-User-Id": "faizan", "X-User-Role": "AP_PROCESSOR"}
pdf=b"%PDF-1.4 playwright-"+uuid.uuid4().bytes
c=httpx.Client(base_url=BASE, timeout=30)
up=c.post("/api/v1/cases/upload", headers=PROC, files={"file":("playwright-demo.pdf", pdf, "application/pdf")}, data={"source":"frontend"})
up.raise_for_status()
case=up.json()["case_id"]
inv="PW-"+case[:6].upper()
r=c.post(f"/internal/v1/cases/{case}/extraction-result", headers=SERVICE, json={
  "fields":{"invoice_number":inv,"supplier_name":"PLAYWRIGHT DEMO VENDOR","supplier_id":"PW-1","company_code":"1000","currency":"SAR","total_amount":"2500.00","invoice_date":"2026-12-04","po_number":"4500123456"},
  "validation":{"awaiting_first_approval":True,"resume_state":{"stage":"after_scanner","source":"playwright"},"confidence":0.93},
  "idempotency_key":f"pw-extract-{case}"
})
r.raise_for_status()
assert r.json()["status"]=="PENDING_APPROVAL", r.text
print(json.dumps({"caseId": case, "invoice": inv}))
`;
  const res = spawnSync(
    "/Users/muhammadumair/Desktop/Saudi Cargo/ap-core-service/.venv/bin/python",
    ["-c", py],
    { encoding: "utf8" }
  );
  if (res.status !== 0) throw new Error(`seed failed: ${res.stderr || res.stdout}`);
  return JSON.parse(res.stdout.trim().split("\n").filter(Boolean).at(-1));
}

async function keycloakLogin(page, { user, pass }) {
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  const userBox = page.locator("#username, input[name='username']");
  const shellReady = page.locator(".ref-notify-btn");
  await Promise.race([
    userBox.waitFor({ state: "visible", timeout: 45000 }),
    shellReady.waitFor({ state: "visible", timeout: 45000 }),
  ]);
  if (await userBox.isVisible().catch(() => false)) {
    await userBox.fill(user);
    await page.locator("#password, input[name='password']").fill(pass);
    await page.locator("#kc-login, button[type='submit']").click();
  }
  await shellReady.waitFor({ state: "visible", timeout: 60000 });
  await sleep(1500);
  console.log(`  logged in @ ${page.url()}`);
}

async function logout(page) {
  const pill = page.getByRole("button", { name: /Finance Manager|AP Processor|Administrator|User/i }).first();
  if (await pill.count()) {
    await pill.click();
    const signOut = page.getByRole("button", { name: /Sign out|Sign Out|Logout/i });
    if (await signOut.count()) {
      await signOut.click();
      await sleep(1500);
      return;
    }
  }
  await page.goto(`${BASE}/auth/logout`, { waitUntil: "domcontentloaded" });
  await sleep(1500);
}

async function main() {
  fs.mkdirSync(VIDEO_DIR, { recursive: true });
  fs.mkdirSync(path.dirname(FINAL_MP4), { recursive: true });

  console.log("Seeding a first-approval case…");
  const seeded = await seedPendingFirstApproval();
  console.log(`Seeded case ${seeded.caseId} invoice ${seeded.invoice}`);

  const browser = await chromium.launch({
    headless: false,
    slowMo: 450,
    args: ["--window-size=1440,900"],
  });

  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    recordVideo: {
      dir: VIDEO_DIR,
      size: { width: 1440, height: 900 },
    },
  });

  const page = await context.newPage();

  try {
    // --- Step 1: Approver login ---
    console.log("Step 1: Login as first approver (faizan.saleem)");
    await keycloakLogin(page, APPROVER);
    await sleep(1500);

    // --- Step 2: Open notifications ---
    console.log("Step 2: Open notifications bell");
    const bell = page.locator(".ref-notify-btn").first();
    await bell.waitFor({ state: "visible", timeout: 30000 });
    await bell.click();
    await sleep(2500);
    // Keep panel visible in the recording
    await page.screenshot({ path: path.join(OUT_DIR, "01-notifications.png"), fullPage: false });

    // --- Step 3: Assigned to me ---
    console.log("Step 3: Open Assigned to me queue");
    const assignedLink = page.getByRole("button", { name: /Assigned to me/i });
    if (await assignedLink.count()) {
      await assignedLink.click();
    } else {
      await page.goto(`${BASE}/approvals?filter=assigned_to_me`, { waitUntil: "domcontentloaded" });
    }
    await page.waitForURL(/approvals/, { timeout: 20000 });
    await sleep(2000);
    // Ensure filter card active
    const assignedCard = page.getByRole("button", { name: /Assigned to Me/i });
    if (await assignedCard.count()) {
      const pressed = await assignedCard.getAttribute("class");
      if (!pressed?.includes("active")) await assignedCard.click();
    }
    await sleep(2000);
    await page.screenshot({ path: path.join(OUT_DIR, "02-assigned.png"), fullPage: false });

    // --- Step 4: Open the seeded invoice ---
    console.log(`Step 4: Open invoice ${seeded.invoice}`);
    await page.getByText(seeded.invoice, { exact: false }).first().waitFor({ timeout: 20000 });
    const caseLink = page.locator(`a[href*="/cases/${seeded.caseId}"]`).first();
    if (await caseLink.count()) {
      await caseLink.click();
    } else {
      // Click the eye / row action near the invoice text
      const row = page.locator("tr, [role='row'], .ref-table-row, button, a").filter({ hasText: seeded.invoice }).first();
      await row.click({ force: true });
      await sleep(800);
      if (!page.url().includes("/cases/")) {
        await page.goto(
          `${BASE}/cases/${seeded.caseId}?back=/approvals&backLabel=${encodeURIComponent("Back to Review & Exceptions")}`,
          { waitUntil: "domcontentloaded" }
        );
      }
    }
    await page.waitForURL(/\/cases\//, { timeout: 20000 });
    await sleep(2500);
    await page.screenshot({ path: path.join(OUT_DIR, "03-case.png"), fullPage: false });

    // --- Step 5: Approve ---
    console.log("Step 5: Approve first approval");
    const approve = page.getByRole("button", { name: /^Approve$/i }).first();
    await approve.waitFor({ state: "visible", timeout: 20000 });
    await approve.click();
    await sleep(800);
    // Modal confirm if present
    const modalApprove = page.getByRole("button", { name: /Approve Invoice/i });
    if (await modalApprove.count()) {
      const commentBox = page.locator("textarea").first();
      if (await commentBox.count()) await commentBox.fill("Playwright E2E first approval");
      await modalApprove.click();
    }
    await sleep(2500);
    await page.screenshot({ path: path.join(OUT_DIR, "04-approved.png"), fullPage: false });

    // Back to queue if modal offers it
    const back = page.getByRole("button", { name: /Back to Queue/i });
    if (await back.count()) {
      await back.click();
      await sleep(2000);
    }

    // --- Step 6: Show approvals queue after decision ---
    console.log("Step 6: Return to Review & Exceptions");
    await page.goto(`${BASE}/approvals`, { waitUntil: "domcontentloaded" });
    await sleep(2500);
    await page.screenshot({ path: path.join(OUT_DIR, "05-queue.png"), fullPage: false });

    console.log("Recording complete — closing browser to finalize video file…");
  } finally {
    await context.close();
    await browser.close();
  }

  // Playwright writes webm under VIDEO_DIR; pick newest
  const videos = fs
    .readdirSync(VIDEO_DIR)
    .filter((f) => f.endsWith(".webm"))
    .map((f) => ({ f, t: fs.statSync(path.join(VIDEO_DIR, f)).mtimeMs }))
    .sort((a, b) => b.t - a.t);
  if (!videos.length) throw new Error("No Playwright video was written");

  const webm = path.join(VIDEO_DIR, videos[0].f);
  console.log(`Raw video: ${webm}`);

  // Convert to mp4 for easy sharing
  const conv = spawnSync(
    "ffmpeg",
    ["-y", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", FINAL_MP4],
    { encoding: "utf8" }
  );
  if (conv.status !== 0) {
    console.error(conv.stderr);
    // fallback: copy webm
    const fallback = FINAL_MP4.replace(/\.mp4$/, ".webm");
    fs.copyFileSync(webm, fallback);
    fs.copyFileSync(webm, DESKTOP_MP4.replace(/\.mp4$/, ".webm"));
    console.log(`Saved WebM (ffmpeg failed): ${fallback}`);
    return;
  }
  fs.copyFileSync(FINAL_MP4, DESKTOP_MP4);
  console.log(`\nVIDEO READY:\n  ${FINAL_MP4}\n  ${DESKTOP_MP4}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
