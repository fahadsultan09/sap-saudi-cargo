/**
 * Playwright recording: ADMIN branding page — edit titles/colors, upload logo, verify header.
 */
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { spawnSync } from "child_process";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.join(__dirname, "output-admin");
const VIDEO_DIR = path.join(OUT_DIR, "video");
const FINAL_MP4 = path.join(
  "/Users/muhammadumair/Desktop/Saudi Cargo/docs",
  "AP_Admin_Branding_UI_Automation.mp4"
);
const DESKTOP_MP4 = "/Users/muhammadumair/Desktop/AP_Admin_Branding_UI_Automation.mp4";
const CLIENT_JSON = path.join(
  "/Users/muhammadumair/Desktop/Saudi Cargo/clients/national-foods/client.json"
);
const PROFILE_DIR = path.dirname(CLIENT_JSON);
const BASE = "http://localhost:8000";
const ADMIN = { user: "admin", pass: "admin" };

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function keycloakLogin(page, { user, pass }) {
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  const userBox = page.locator("#username, input[name='username']");
  const shellReady = page.locator(".ref-notify-btn, .ref-brand, .ref-shell");
  await Promise.race([
    userBox.waitFor({ state: "visible", timeout: 45000 }),
    shellReady.first().waitFor({ state: "visible", timeout: 45000 }),
  ]);
  if (await userBox.isVisible().catch(() => false)) {
    await userBox.fill(user);
    await page.locator("#password, input[name='password']").fill(pass);
    await page.locator("#kc-login, button[type='submit']").click();
  }
  await page.waitForURL((u) => u.origin === BASE && !u.pathname.includes("/auth/"), {
    timeout: 60000,
  });
  await sleep(1800);
  console.log(`  logged in @ ${page.url()}`);
}

async function main() {
  fs.mkdirSync(VIDEO_DIR, { recursive: true });
  const backup = CLIENT_JSON + ".bak-playwright";
  fs.copyFileSync(CLIENT_JSON, backup);
  const logoFiles = ["custom-logo.svg", "custom-logo.png", "custom-logo.jpg"];
  const existingLogos = logoFiles
    .map((n) => path.join(PROFILE_DIR, n))
    .filter((p) => fs.existsSync(p));

  const browser = await chromium.launch({
    headless: false,
    slowMo: 500,
    args: ["--window-size=1440,900"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: VIDEO_DIR, size: { width: 1440, height: 900 } },
  });
  const page = await context.newPage();

  try {
    console.log("Step 1: Login as ADMIN");
    await keycloakLogin(page, ADMIN);
    await sleep(1000);

    // Confirm Branding Admin nav is visible
    const adminNav = page.getByRole("link", { name: /Branding Admin/i });
    await adminNav.waitFor({ state: "visible", timeout: 20000 });
    await page.screenshot({ path: path.join(OUT_DIR, "01-nav.png") });

    console.log("Step 2: Open /admin branding page");
    await adminNav.click();
    await page.waitForURL(/\/admin/, { timeout: 20000 });
    await page.getByRole("heading", { name: /^Branding$/i }).waitFor({ timeout: 20000 });
    await sleep(1500);
    await page.screenshot({ path: path.join(OUT_DIR, "02-admin.png") });

    console.log("Step 3: Update branding fields");
    await page.locator('label:has-text("Organization name") input').fill("E2E Foods Limited");
    await page.locator('label:has-text("App title") input').fill("E2E Foods");
    await page.locator('label:has-text("App subtitle") input').fill("PLAYWRIGHT BRANDING DEMO");
    await page.locator('label:has-text("Mark text") input').fill("E2");
    // Color inputs
    await page.locator('label:has-text("Brand color") input[type="color"]').fill("#0B6E4F");
    await page.locator('label:has-text("Brand dark") input[type="color"]').fill("#084C37");
    await sleep(1000);

    console.log("Step 4: Save branding");
    await page.getByRole("button", { name: /Save branding/i }).click();
    await sleep(2500);
    await page.screenshot({ path: path.join(OUT_DIR, "03-saved.png") });

    console.log("Step 5: Upload logo");
    const svgPath = path.join(OUT_DIR, "demo-logo.svg");
    fs.writeFileSync(
      svgPath,
      `<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120" viewBox="0 0 120 120">
  <rect width="120" height="120" rx="24" fill="#0B6E4F"/>
  <text x="60" y="72" text-anchor="middle" font-size="42" font-family="Arial" fill="#fff" font-weight="700">E2</text>
</svg>`
    );
    await page.locator('input[type="file"]').setInputFiles(svgPath);
    await sleep(3000);
    await page.screenshot({ path: path.join(OUT_DIR, "04-logo.png") });

    console.log("Step 6: Verify header reflects new branding");
    await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
    await sleep(2000);
    // Title / subtitle should show E2E Foods
    await page.getByText("E2E Foods", { exact: false }).first().waitFor({ timeout: 15000 });
    await sleep(2000);
    await page.screenshot({ path: path.join(OUT_DIR, "05-header.png") });

    console.log("Step 7: Return to admin page once more");
    await page.goto(`${BASE}/admin`, { waitUntil: "domcontentloaded" });
    await sleep(2000);
    await page.screenshot({ path: path.join(OUT_DIR, "06-admin-final.png") });

    console.log("Recording complete");
  } finally {
    await context.close();
    await browser.close();
    // Restore client profile so the repo stays clean
    if (fs.existsSync(backup)) {
      fs.copyFileSync(backup, CLIENT_JSON);
      fs.unlinkSync(backup);
    }
    for (const name of logoFiles) {
      const p = path.join(PROFILE_DIR, name);
      if (fs.existsSync(p) && !existingLogos.includes(p)) fs.unlinkSync(p);
    }
    console.log("Restored clients/national-foods/client.json");
  }

  const videos = fs
    .readdirSync(VIDEO_DIR)
    .filter((f) => f.endsWith(".webm"))
    .map((f) => ({ f, t: fs.statSync(path.join(VIDEO_DIR, f)).mtimeMs }))
    .sort((a, b) => b.t - a.t);
  if (!videos.length) throw new Error("No Playwright video written");
  const webm = path.join(VIDEO_DIR, videos[0].f);
  const conv = spawnSync(
    "ffmpeg",
    ["-y", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", FINAL_MP4],
    { encoding: "utf8" }
  );
  if (conv.status !== 0) {
    const fallback = FINAL_MP4.replace(/\.mp4$/, ".webm");
    fs.copyFileSync(webm, fallback);
    fs.copyFileSync(webm, DESKTOP_MP4.replace(/\.mp4$/, ".webm"));
    console.log(`Saved WebM: ${fallback}`);
    return;
  }
  fs.copyFileSync(FINAL_MP4, DESKTOP_MP4);
  console.log(`\nVIDEO READY:\n  ${FINAL_MP4}\n  ${DESKTOP_MP4}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
