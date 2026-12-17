// SPDX-License-Identifier: Apache-2.0
//
// E2E spec for the topic-registration form's protobuf footgun guard.
// The form's format dropdown used to submit the
// literal placeholder `protobuf:MyMessage`; a vendor shipped exactly that on
// all three of its radar topics and landed in the broken-decode state. The fix
// (topics.html + topics.js): the dropdown carries the bare `protobuf:`
// prefix and reveals a dedicated message-name field; createTopic splices
// the entered name into `protobuf:<name>` and refuses an empty value or
// the literal `MyMessage` client-side.
//
// Backend is mocked end-to-end via page.route — no Go portal, no DB.
// /api/orgs + the topics GET are stubbed so the form initializes;
// the topics POST is captured so we can assert what `format` was sent
// (and, for the guard cases, that NO POST happened).

import { test, expect, type Route, type Request } from "@playwright/test";
import { readFileSync } from "node:fs";

const KEY = "zagros/radar1/RADAR-EXAMPLE/status";

type TopicCreateFixture = {
  name: string;
  status: number;
  headers: Record<string, string>;
  body: {
    field_errors?: Array<{ field: string; message: string }>;
    recovery?: { action: string; message: string };
  };
  apiCode: string;
  guidance: string;
  inputKey?: string;
  inputFormat?: string;
  requestId?: string;
};

const failures: TopicCreateFixture[] = JSON.parse(readFileSync(
  new URL("../fixtures/topic-create-errors.json", import.meta.url), "utf8",
));

// Install the API mocks and return a live array of captured POST bodies.
async function mockPortalApi(page: import("@playwright/test").Page, failure?: TopicCreateFixture): Promise<Array<Record<string, unknown>>> {
  const posts: Array<Record<string, unknown>> = [];

  // Vendor list — populates the vendor-select dropdown on init.
  await page.route("**/api/orgs", (route: Route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ vendors: [{ prefix: "zagros", approved: true }] }),
    }),
  );

  // Topic list (GET refreshTopics) + topic create (POST) share the path.
  await page.route("**/api/orgs/*/topics", (route: Route, req: Request) => {
    if (req.method() === "POST") {
      const body = JSON.parse(req.postData() || "{}");
      posts.push(body);
      if (failure && posts.length === 1) {
        return route.fulfill({
          status: failure.status, headers: failure.headers, body: JSON.stringify(failure.body),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ id: 1, ...body }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ topics: [] }),
    });
  });

  return posts;
}

async function openForm(page: import("@playwright/test").Page) {
  await page.goto("/topics.html");
  // Init fetches /api/orgs and populates the vendor select; wait for it.
  await expect(page.locator("#vendor-select")).toHaveValue("zagros");
}

test.describe("topic-registration protobuf footgun guard", () => {
  test("dropdown carries the bare prefix, not the MyMessage placeholder", async ({ page }) => {
    await mockPortalApi(page);
    await openForm(page);
    const opt = page.locator('#t-format option', { hasText: "protobuf:" });
    await expect(opt).toHaveAttribute("value", "protobuf:");
    // The message-name row is hidden until protobuf is selected.
    await expect(page.locator("#t-format-msg-row")).toBeHidden();
  });

  test("selecting protobuf reveals the message-name field", async ({ page }) => {
    await mockPortalApi(page);
    await openForm(page);
    await page.selectOption("#t-format", "protobuf:");
    await expect(page.locator("#t-format-msg-row")).toBeVisible();
  });

  test("empty message name is rejected client-side with no POST", async ({ page }) => {
    const posts = await mockPortalApi(page);
    await openForm(page);
    await page.selectOption("#t-format", "protobuf:");
    await page.fill("#t-key", KEY);
    await page.fill("#t-format-msgname", "");
    await page.click('#create-topic-form button[type="submit"]');
    await expect(page.locator("#topic-create-result")).toContainText("Enter the protobuf message name");
    expect(posts).toHaveLength(0);
  });

  test("literal MyMessage placeholder is rejected with no POST", async ({ page }) => {
    const posts = await mockPortalApi(page);
    await openForm(page);
    await page.selectOption("#t-format", "protobuf:");
    await page.fill("#t-key", KEY);
    await page.fill("#t-format-msgname", "MyMessage");
    await page.click('#create-topic-form button[type="submit"]');
    await expect(page.locator("#topic-create-result")).toContainText("not the 'MyMessage' placeholder");
    expect(posts).toHaveLength(0);
  });

  test("a real message name POSTs format protobuf:<name>", async ({ page }) => {
    const posts = await mockPortalApi(page);
    await openForm(page);
    await page.selectOption("#t-format", "protobuf:");
    await page.fill("#t-key", KEY);
    await page.fill("#t-format-msgname", "PositionAttitude");
    await page.click('#create-topic-form button[type="submit"]');
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0]).toMatchObject({
      key_pattern: KEY,
      format: "protobuf:PositionAttitude",
    });
  });
});

for (const fixture of failures) {
  test(`topic creation displays ${fixture.name}`, async ({ page }) => {
    const posts = await mockPortalApi(page, fixture);
    await openForm(page);
    const form = page.locator("#create-topic-form");
    const result = page.locator("#topic-create-result");
    const format = form.locator("#t-format");
    const formatName = form.locator("#t-format-msgname");
    const xmlName = form.locator("#t-format-elname");
    const keyInput = form.locator("#t-key");
    const description = form.locator("#t-desc");
    const invalid = fixture.body.field_errors;
    const correctAndRetry = invalid?.length === 2;
    const key = fixture.inputKey || KEY;
    await keyInput.fill(key);
    if (correctAndRetry) {
      await format.selectOption("protobuf:");
      await formatName.fill("a".repeat(24));
      await description.fill("a".repeat(2001));
    } else if (fixture.inputFormat?.startsWith("xml:")) {
      await format.selectOption("xml:");
      await xmlName.fill(fixture.inputFormat.slice("xml:".length));
    }
    await form.getByRole("button", { name: "Register topic" }).click();
    await expect(result).toContainText(`API code: ${fixture.apiCode}`);
    await expect(result).toContainText(fixture.guidance, { ignoreCase: true });
    await expect(result).toContainText("Error:");
    await expect(keyInput).toHaveValue(key);
    await expect(form.getByRole("button", { name: "Register topic" })).toBeEnabled();
    expect(posts).toHaveLength(1);

    const inspect = result.getByRole("link", { name: "Open topic in Inspector" });
    if (fixture.body.recovery?.action === "inspect_existing_topic") {
      await expect(inspect).toHaveAttribute("href", `/inspector.html?key=${encodeURIComponent(key)}`);
    } else {
      await expect(inspect).toHaveCount(0);
    }
    if (fixture.requestId) {
      await expect(result).toContainText(`Request ID: ${fixture.requestId}`);
    }
    if (invalid) {
      const fields = {
        key_pattern: keyInput,
        format: correctAndRetry ? formatName : xmlName,
        description,
      };
      for (const [index, violation] of invalid.entries()) {
        const control = fields[violation.field as keyof typeof fields];
        await expect(control).toHaveAttribute("aria-invalid", "true");
        await expect(control).toHaveAccessibleDescription(violation.message);
        if (index === 0) await expect(control).toBeFocused();
      }
    }
    if (correctAndRetry) {
      await expect(formatName).toHaveValue("a".repeat(24));
      await expect(description).toHaveValue("a".repeat(2001));
      await formatName.fill("PositionAttitude");
      await description.fill("Corrected");
      await form.getByRole("button", { name: "Register topic" }).click();
      await expect(result).toContainText('"id": 1');
      await expect(form.locator("[aria-invalid]")).toHaveCount(0);
      expect(posts).toHaveLength(2);
    }
  });
}

test.describe("a format field error follows the selected format", () => {
  const xmlFailure = failures.find((f) => f.name === "XML name too long")!;
  const xmlMessage = xmlFailure.body.field_errors![0].message;

  test("changing the format after the answer removes its error", async ({ page }) => {
    await mockPortalApi(page, xmlFailure);
    await openForm(page);
    const form = page.locator("#create-topic-form");
    const xmlName = form.locator("#t-format-elname");
    await form.locator("#t-key").fill(KEY);
    await form.locator("#t-format").selectOption("xml:");
    await xmlName.fill("a".repeat(29));
    await form.getByRole("button", { name: "Register topic" }).click();
    await expect(xmlName).toHaveAttribute("aria-invalid", "true");
    await expect(form.getByText(xmlMessage)).toBeVisible();
    await form.locator("#t-format").selectOption("json");
    await expect(form.locator(".portal-field-error")).toHaveCount(0);
    await expect(xmlName).not.toHaveAttribute("aria-invalid");
    await expect(xmlName).not.toHaveAttribute("aria-describedby");
  });

  test("an answer that arrives after the format changed keeps only the errors that still apply", async ({ page }) => {
    await page.route("**/api/orgs", (route: Route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ vendors: [{ prefix: "zagros", approved: true }] }),
      }),
    );
    let answer!: () => void;
    const answered = new Promise<void>((resolve) => { answer = resolve; });
    const keyMessage = "The key must start with the org prefix.";
    await page.route("**/api/orgs/*/topics", async (route: Route, req: Request) => {
      if (req.method() !== "POST") {
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ topics: [] }) });
      }
      await answered;
      return route.fulfill({
        status: 400,
        headers: xmlFailure.headers,
        body: JSON.stringify({
          ...xmlFailure.body,
          field_errors: [
            { field: "key_pattern", code: "invalid", message: keyMessage },
            ...xmlFailure.body.field_errors!,
          ],
        }),
      });
    });
    await openForm(page);
    const form = page.locator("#create-topic-form");
    const xmlName = form.locator("#t-format-elname");
    const keyInput = form.locator("#t-key");
    await keyInput.fill(KEY);
    await form.locator("#t-format").selectOption("xml:");
    await xmlName.fill("a".repeat(29));
    await form.getByRole("button", { name: "Register topic" }).click();
    await expect(page.locator("#topic-create-result")).toContainText("Registering...");
    await form.locator("#t-format").selectOption("json");
    answer();
    await expect(page.locator("#topic-create-result")).toContainText("API code: validate");
    await expect(keyInput).toHaveAttribute("aria-invalid", "true");
    await expect(keyInput).toHaveAccessibleDescription(keyMessage);
    await expect(form.getByText(xmlMessage)).toHaveCount(0);
    await expect(xmlName).not.toHaveAttribute("aria-invalid");
  });

  test("an answer that arrives after a field was corrected keeps only the errors for unchanged fields", async ({ page }) => {
    await page.route("**/api/orgs", (route: Route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ vendors: [{ prefix: "zagros", approved: true }] }),
      }),
    );
    let answer!: () => void;
    const answered = new Promise<void>((resolve) => { answer = resolve; });
    const keyMessage = "The key must start with the org prefix.";
    await page.route("**/api/orgs/*/topics", async (route: Route, req: Request) => {
      if (req.method() !== "POST") {
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ topics: [] }) });
      }
      await answered;
      return route.fulfill({
        status: 400,
        headers: xmlFailure.headers,
        body: JSON.stringify({
          ...xmlFailure.body,
          field_errors: [
            { field: "key_pattern", code: "invalid", message: keyMessage },
            ...xmlFailure.body.field_errors!,
          ],
        }),
      });
    });
    await openForm(page);
    const form = page.locator("#create-topic-form");
    const xmlName = form.locator("#t-format-elname");
    const keyInput = form.locator("#t-key");
    await keyInput.fill(KEY);
    await form.locator("#t-format").selectOption("xml:");
    await xmlName.fill("a".repeat(29));
    await form.getByRole("button", { name: "Register topic" }).click();
    await expect(page.locator("#topic-create-result")).toContainText("Registering...");
    await xmlName.fill("Root");
    answer();
    await expect(page.locator("#topic-create-result")).toContainText("API code: validate");
    await expect(keyInput).toHaveAttribute("aria-invalid", "true");
    await expect(keyInput).toHaveAccessibleDescription(keyMessage);
    await expect(form.getByText(xmlMessage)).toHaveCount(0);
    await expect(xmlName).not.toHaveAttribute("aria-invalid");
    await expect(keyInput).toBeFocused();
  });
});
