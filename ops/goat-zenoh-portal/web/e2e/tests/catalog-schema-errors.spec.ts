import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

type Fixture = {
  operation: string;
  status: number;
  headers: Record<string, string>;
  body: { detail?: string; field_errors?: Array<{ field: string; message: string }> };
  apiCode: string;
  guidance: string;
};

const fixtures: Fixture[] = JSON.parse(readFileSync(
  new URL("../fixtures/catalog-schema-errors.json", import.meta.url), "utf8",
));
const key = "zagros/weather/observations";
const endpoints: Record<string, [string, string]> = {
  schema_upload: ["POST", "/api/orgs/zagros/topics/17/schemas"],
  schema_compile: ["POST", "/api/orgs/zagros/topics/17/schemas"],
  topic_import: ["POST", "/api/orgs/zagros/topics/import"],
  topic_import_scope: ["POST", "/api/orgs/zagros/topics/import"],
  schema_show: ["GET", `/api/schemas/render/${key}`],
  catalog: ["GET", "/api/catalog"],
  topic_export: ["GET", "/api/orgs/zagros/topics/export"],
  topic_retire: ["DELETE", "/api/orgs/zagros/topics/17"],
};

for (const fixture of fixtures) {
  test(`${fixture.operation} shows the shared portal refusal`, async ({ page }) => {
    let refused = 0;
    await page.route("**/api/**", route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const [verb, endpoint] = endpoints[fixture.operation];
      if (request.method() === verb && path === endpoint) {
        refused++;
        return route.fulfill({
          status: fixture.status, headers: fixture.headers, body: JSON.stringify(fixture.body),
        });
      }
      if (path === "/api/orgs") return route.fulfill({ json: { orgs: [{ prefix: "zagros", approved: true }] } });
      if (path === "/api/orgs/zagros/topics") {
        return route.fulfill({ json: { topics: [{ id: 17, key_pattern: key, format: "protobuf:Observation" }] } });
      }
      return route.fulfill({ json: {} });
    });

    const operation = fixture.operation;
    let result;
    if (operation === "catalog") {
      await page.goto("/vendor.html");
      result = page.locator("#cards");
    } else if (operation === "schema_show") {
      await page.goto(`/schema.html?key=${encodeURIComponent(key)}`);
      result = page.locator("#error");
      await expect(page.locator("#meta")).toBeHidden();
      await expect(page.locator("#empty-hint")).toBeVisible();
    } else {
      await page.goto("/topics.html");
      await expect(page.locator("#vendor-select")).toHaveValue("zagros");
      if (operation === "schema_upload" || operation === "schema_compile") {
        await page.getByRole("button", { name: "upload schema", exact: true }).click();
        await page.locator("#schema-version").fill("v1");
        const file = page.locator("#schema-file");
        const malformed = operation === "schema_compile";
        await file.setInputFiles({
          name: malformed ? "broken.proto" : "mismatch.proto",
          mimeType: "text/plain",
          buffer: Buffer.from(malformed ? 'syntax = "proto3"; message Observation {' : 'syntax = "proto3"; message Status {}'),
        });
        await page.getByRole("button", { name: "Upload", exact: true }).click();
        await expect(file).toBeFocused();
        await expect(file).toHaveAccessibleDescription(fixture.body.field_errors![0].message);
        await expect(page.locator("#schema-version")).toHaveValue("v1");
        result = page.locator("#schema-upload-result");
      } else if (operation === "topic_import" || operation === "topic_import_scope") {
        await page.locator("#import-open").click();
        await page.locator("#bulk-file").setInputFiles({
          name: "topics.json", mimeType: "application/json", buffer: Buffer.from("{}"),
        });
        await page.getByRole("button", { name: "Preview diff" }).click();
        result = page.locator("#bulk-result");
        for (const field of fixture.body.field_errors ?? []) {
          await expect(result).toContainText(field.message);
          await expect(result).not.toContainText(field.field);
        }
      } else {
        const messages: string[] = [];
        page.on("dialog", async dialog => {
          if (dialog.type() === "confirm") await dialog.accept();
          else {
            messages.push(dialog.message());
            await dialog.dismiss();
          }
        });
        await page.locator(operation === "topic_export" ? "#export-yaml" : ".retire-btn").click();
        await expect.poll(() => messages.join("\n")).toContain(`API code: ${fixture.apiCode}`);
        expect(messages.join("\n")).toContain(fixture.guidance);
        expect(refused).toBe(1);
        return;
      }
    }

    await expect(result).toBeVisible();
    if (fixture.body.detail) await expect(result).toContainText(fixture.body.detail);
    await expect(result).toContainText(`API code: ${fixture.apiCode}`);
    await expect(result).toContainText(fixture.guidance, { ignoreCase: true });
    const requestId = fixture.headers["X-Request-Id"];
    if (requestId) await expect(result).toContainText(`Request ID: ${requestId}`);
    const shown = await result.innerText();
    expect(shown.toLowerCase().indexOf(fixture.guidance.toLowerCase())).toBeLessThan(shown.indexOf("API code:"));
    expect(refused).toBe(1);
  });
}

test("a missing schema download shows the portal refusal and keeps the rendered schema", async ({ page }) => {
  const missing = fixtures.find(fixture => fixture.operation === "schema_show")!;
  await page.route("**/api/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/schemas/render/${key}`) {
      return route.fulfill({ json: {
        key, format: "protobuf:Observation", vendor: "zagros",
        schema: { version: "v1", format_storage: "protobuf-fds", all_versions: ["v1"] },
        rendered: { files: [], messages: [], enums: [] }, proto_source: {}, examples: [],
      } });
    }
    if (path === `/api/schemas/${key}`) {
      return route.fulfill({ status: missing.status, headers: missing.headers, body: JSON.stringify(missing.body) });
    }
    return route.fulfill({ json: {} });
  });
  let downloads = 0;
  page.on("download", () => { downloads++; });
  await page.goto(`/schema.html?key=${encodeURIComponent(key)}`);
  const download = page.getByRole("link", { name: "Download .fds" });
  await download.click();
  await expect(page.locator("#error")).toContainText("API code: notfound");
  await expect(page.locator("#error")).toContainText(missing.guidance);
  await expect(page.locator("#m-version")).toHaveText("v1");
  await expect(download).not.toHaveAttribute("aria-disabled", "true");
  expect(downloads).toBe(0);
});
