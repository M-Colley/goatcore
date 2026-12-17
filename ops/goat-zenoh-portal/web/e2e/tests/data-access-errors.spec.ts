// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const refusals = JSON.parse(readFileSync(
  new URL("../fixtures/access-carriage-errors.json", import.meta.url), "utf8",
));

test("a grant refusal identifies the grantee and keeps the entered values", async ({ page }) => {
  const submissions: unknown[] = [];
  await page.route("**/api/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === "/api/whoami") return route.fulfill({ json: { kind: "operator" } });
    if (path === "/api/access/grants" && req.method() === "POST") {
      submissions.push(req.postDataJSON());
      if (submissions.length === 1) {
        return route.fulfill({ status: 400, contentType: "application/problem+json",
          body: JSON.stringify(refusals.unknownOrg) });
      }
      return route.fulfill({ status: 201, json: { id: "grant-fixture" } });
    }
    await route.fulfill({ json: {} });
  });

  await page.goto("/data-access.html");
  await page.getByLabel("Producer", { exact: true }).fill("zagros");
  const grantee = page.getByLabel("Grantee", { exact: true });
  await grantee.fill("zagros-missing");
  await page.getByRole("button", { name: "Grant", exact: true }).click();

  const notice = page.locator("#preempt-msg");
  await expect(notice).toContainText(refusals.unknownOrg.detail);
  await expect(notice).toContainText(refusals.unknownOrg.recovery.message);
  await expect(grantee).toBeFocused();
  await expect(grantee).toHaveAttribute("aria-invalid", "true");
  await expect(grantee).toHaveAccessibleDescription(refusals.unknownOrg.field_errors[0].message);
  await expect(grantee).toHaveValue("zagros-missing");

  await grantee.fill("zagros");
  await page.getByRole("button", { name: "Grant", exact: true }).click();
  await expect(notice).toHaveText("Granted.");
  await expect(grantee).not.toHaveAttribute("aria-invalid", "true");
  expect(submissions).toHaveLength(2);
});

test("a server fault shows the recovery and request id, never the body's text", async ({ page }) => {
  const recovery = "Refresh the grant list and check the current status before trying again.";
  const leaked = 'pq: duplicate key value violates unique constraint "access_grants_pkey"';
  await page.route("**/api/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === "/api/whoami") return route.fulfill({ json: { kind: "operator" } });
    if (path === "/api/access/grants" && req.method() === "POST") {
      return route.fulfill({
        status: 500, contentType: "application/problem+json", headers: { "X-Request-Id": "rq-fault" },
        body: JSON.stringify({
          type: "urn:goat:portal:problem:db", title: "Internal Server Error", status: 500,
          detail: leaked, instance: "rq-fault", code: "db", error: { code: "db", message: leaked },
          recovery: { action: "refresh_grants", message: recovery },
        }),
      });
    }
    await route.fulfill({ json: {} });
  });

  await page.goto("/data-access.html");
  await page.getByLabel("Producer", { exact: true }).fill("zagros");
  await page.getByLabel("Grantee", { exact: true }).fill("zagros");
  await page.getByRole("button", { name: "Grant", exact: true }).click();

  const notice = page.locator("#preempt-msg");
  await expect(notice).toContainText("The portal is having trouble. Please retry.");
  await expect(notice).toContainText(recovery);
  await expect(notice).toContainText("Request ID: rq-fault");
  await expect(page.locator("body")).not.toContainText("duplicate key");
});
