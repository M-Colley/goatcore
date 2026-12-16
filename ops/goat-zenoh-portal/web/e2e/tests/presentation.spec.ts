import { test, expect, type Page } from "@playwright/test";

async function mockShell(page: Page) {
  await page.addInitScript(() => localStorage.setItem("portalApiKey", "vp_test"));
  await page.route("**/api/branding", (r) => r.fulfill({ json: { product_name: "Test Fabric", org: "slot", orgs: "slots" } }));
  await page.route("**/api/whoami", (r) => r.fulfill({ json: { kind: "vendor", visible_orgs: 4 } }));
}

test("Home formats wire uptime and orders names with prefix fallback and tie-break", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/health", (r) => r.fulfill({ json: { version: "0.2.0", uptime: "187h44m28.847029146s" } }));
  await page.route("**/api/orgs", (r) => r.fulfill({ json: { orgs: [
    { prefix: "0000", display_name: "Zulu", created_at: 0 },
    { prefix: "ffff", display_name: "Alpha", created_at: 0 },
    { prefix: "cccc", display_name: "Alpha", created_at: 0 },
    { prefix: "bbbb", display_name: "", created_at: 0 },
  ] } }));
  await page.goto("/index.html");
  await expect(page.locator("#health")).toHaveText("portal v0.2.0 • uptime 7 d 19 h 44 min");
  await expect(page.locator("#vendors-table tbody tr td:first-child code")).toHaveText(["cccc", "ffff", "bbbb", "0000"]);
});

test("unknown uptime is explicit and health metadata remains text", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/health", (r) => r.fulfill({ json: { version: "<b>example</b>", uptime: "bad duration" } }));
  await page.route("**/api/orgs", (r) => r.fulfill({ json: { orgs: [] } }));
  await page.goto("/index.html");
  await expect(page.locator("#health")).toHaveText("portal v<b>example</b> • uptime unavailable");
  await expect(page.locator("#health b")).toHaveCount(0);
});

test("schema download follows the selected schema and version", async ({ page }) => {
  await mockShell(page);
  let storage = "xsd";
  let language = "xsd";
  await page.route("**/api/schemas/render/**", (r) => r.fulfill({ json: {
    key: "slot/topic/v1", format: storage === "xsd" ? "xml:Track" : "protobuf:Track",
    vendor: "slot", schema: { version: "v2", format_storage: storage, all_versions: ["v1", "v2"] },
    source_lang: language, rendered: { files: [], messages: [], enums: [] }, proto_source: {}, examples: [],
  } }));
  await page.goto("/schema.html?key=slot/topic/v1");
  await expect(page.locator("#m-download")).toHaveText("Download .xsd");
  await expect(page.locator("#m-download")).toHaveAttribute("href", "/api/schemas/slot/topic/v1?version=v2");
  storage = "protobuf-fds";
  language = "proto";
  await page.click("#load-schema");
  await expect(page.locator("#m-download")).toHaveText("Download .fds");
  storage = "future-format";
  await page.click("#load-schema");
  await expect(page.locator("#m-download")).toHaveText("Download schema");
});

test("shared copy button confirms without an exclamation and resets", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", { value: { writeText: async () => {} } });
  });
  await page.route("**/api/branding", (r) => r.fulfill({ json: {} }));
  await page.route("**/api/health", (r) => r.fulfill({ json: { uptime: "0s", version: "test" } }));
  await page.goto("/docs.html");
  // Exercise the same data-copy-target contract used by the Home success card.
  await page.evaluate(async () => {
    const source = document.createElement("code"); source.id = "copy-fixture"; source.textContent = "example";
    const button = document.createElement("button"); button.textContent = "Copy";
    button.className = "copy-btn"; button.dataset.copyTarget = source.id;
    document.body.append(source, button);
    const { wireCopyButtons } = await import("/app.js");
    wireCopyButtons();
  });
  const button = page.locator('button[data-copy-target="copy-fixture"]');
  await button.click();
  await expect(button).toHaveText("Copied");
  await expect(button).toBeDisabled();
  await expect(button).toHaveText("Copy");
  await expect(button).toBeEnabled();
});

test("portal help uses configured endpoints and marks legacy API paths", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/fabric/config", (r) => r.fulfill({ json: {
    fabric_name: "Example Fabric",
    router: { endpoint: "tls/router.example.org:7448" },
    registration: {
      portal_url: "https://portal.example.org/",
      cert_mint_endpoint: "POST /api/orgs",
      topic_registration_endpoint: "POST /api/orgs/{prefix}/topics",
      schema_upload_endpoint: "POST /api/orgs/{prefix}/topics/{id}/schemas",
    },
  } }));

  await page.goto("/docs.html");
  await expect(page.locator("[data-portal-url]")).toHaveText("'https://portal.example.org'");
  await expect(page.locator("#api pre")).toContainText("$PORTAL/api/orgs/$ORG_PREFIX/topics/export");
  await expect(page.locator("#api")).toContainText("deprecated /api/vendors");
  await expect(page.locator("#acl")).toContainText("Open sealed data");

  await page.goto("/peering/guide.html");
  await expect(page.locator("[data-portal-url]")).toHaveText("'https://portal.example.org'");
  await expect(page.locator("#flavor-a")).toContainText("$PORTAL/api/orgs/$ORG_PREFIX/topics/$TOPIC_ID/schemas");

  await page.goto("/peering/our-config.html");
  await expect(page.getByRole("heading", { name: "Example Fabric Configuration" })).toBeVisible();
  await expect(page.getByText("tls/router.example.org:7448", { exact: true })).toBeVisible();
  await expect(page.getByText("POST /api/orgs", { exact: true })).toBeVisible();
});

test("portal docs use the page origin when the fabric endpoint is unavailable", async ({ page, baseURL }) => {
  await mockShell(page);
  await page.route("**/api/fabric/config", (r) => r.fulfill({ status: 503 }));
  await page.goto("/docs.html");
  await expect(page.locator("[data-portal-url]")).toHaveText("'" + baseURL + "'");
});
