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

const pendingRequest = { id: "rq-1", producer: "zagros", requester_id: "alice",
  grantee_kind: "org", grantee_id: "acme", justification: "" };
const activeGrant = { id: "gr-1", producer: "zagros", grantee_kind: "org", grantee_id: "acme",
  granted_by: "alice", status: "active" };

for (const list of [
  { name: "inbox", path: "/api/access/requests", body: { requests: [pendingRequest] }, act: "Approve", write: "/api/access/requests/rq-1/approve" },
  { name: "grants", path: "/api/access/grants", body: { grants: [activeGrant] }, act: "Revoke", write: "/api/access/grants/gr-1/revoke" },
]) {
  test(`a failed refresh of the ${list.name} keeps its button until one succeeds`, async ({ page }) => {
    let reads = 0;
    let writes = 0;
    let down = false;
    await page.route("**/api/**", async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path === "/api/whoami") return route.fulfill({ json: { kind: "operator" } });
      if (path === list.write) {
        writes++;
        return route.fulfill({ status: 409, json: { error: { code: "not_pending", message: "Already decided." } } });
      }
      if (path === list.path && req.method() === "GET") {
        reads++;
        return down ? route.fulfill({ status: 503, json: {} }) : route.fulfill({ json: list.body });
      }
      await route.fulfill({ json: {} });
    });
    page.on("dialog", dialog => dialog.accept());

    await page.goto("/data-access.html");
    await page.getByRole("button", { name: list.act, exact: true }).click();
    const refresh = page.getByRole("button", { name: `Refresh ${list.name}`, exact: true });
    await expect(refresh).toHaveCount(1);

    down = true;
    for (const want of [2, 3]) {
      await refresh.click();
      await expect.poll(() => reads).toBe(want);
      await expect(page.locator(`#${list.name}`)).toContainText("The portal is having trouble.");
      await expect(refresh).toHaveCount(1);
    }

    down = false;
    await refresh.click();
    await expect(page.getByRole("button", { name: list.act, exact: true })).toBeVisible();
    await expect(refresh).toHaveCount(0);
    expect(writes).toBe(1);
  });
}

// Holds each POST to path until the test answers it.
async function holdPosts(page, path: string) {
  const held: { answer: (response: object) => Promise<void> }[] = [];
  await page.route("**/api/**", async route => {
    const req = route.request();
    const at = new URL(req.url()).pathname;
    if (at === "/api/whoami") return route.fulfill({ json: { kind: "operator" } });
    if (at === "/api/orgs") return route.fulfill({ json: { orgs: [{ prefix: "zagros", effective_access: "org" }] } });
    if (at === path && req.method() === "POST") {
      held.push({ answer: response => route.fulfill(response) });
      return;
    }
    await route.fulfill({ json: {} });
  });
  return held;
}

const refused = { status: 400, contentType: "application/problem+json", body: JSON.stringify(refusals.unknownOrg) };

for (const form of [
  { name: "grant", path: "/api/access/grants", button: "Grant", grantee: "#p-grantee", message: "#preempt-msg", done: "#preempt-msg", success: "Granted.",
    open: page => page.locator("#p-producer").fill("zagros") },
  { name: "request", path: "/api/access/requests", button: "Submit request", grantee: "#rq-grantee", message: "#rq-msg", done: "#request-status", success: "Requested",
    open: page => page.getByRole("button", { name: "Request access", exact: true }).click() },
]) {
  test(`a late refusal does not mark a corrected ${form.name} field`, async ({ page }) => {
    const held = await holdPosts(page, form.path);
    await page.goto("/data-access.html");
    await form.open(page);
    const grantee = page.locator(form.grantee);
    await grantee.fill("zagros-missing");
    await page.getByRole("button", { name: form.button, exact: true }).click();
    await expect.poll(() => held.length).toBe(1);
    await grantee.fill("zagros");
    await held[0].answer(refused);
    await expect(page.locator(form.message)).toContainText(refusals.unknownOrg.detail);
    await expect(grantee).not.toHaveAttribute("aria-invalid", "true");
    await expect(page.locator(".portal-field-error")).toHaveCount(0);
  });

  test(`an answer to an earlier ${form.name} submission is ignored`, async ({ page }) => {
    const held = await holdPosts(page, form.path);
    await page.goto("/data-access.html");
    await form.open(page);
    const grantee = page.locator(form.grantee);
    const submit = page.getByRole("button", { name: form.button, exact: true });
    await grantee.fill("zagros-missing");
    await submit.click();
    await expect.poll(() => held.length).toBe(1);
    await submit.click();
    await expect.poll(() => held.length).toBe(2);
    const late = page.waitForResponse(r => r.status() === 400);
    await held[0].answer(refused);
    await (await late).finished();
    await page.evaluate(() => new Promise(done => setTimeout(done)));
    await expect(page.locator(form.message)).toBeEmpty();
    await expect(page.locator(".portal-field-error")).toHaveCount(0);
    await held[1].answer({ status: 201, json: { id: "fixture" } });
    await expect(page.locator(form.done)).toContainText(form.success);
    await expect(page.locator("body")).not.toContainText(refusals.unknownOrg.detail);
    await expect(page.locator(".portal-field-error")).toHaveCount(0);
  });
}
