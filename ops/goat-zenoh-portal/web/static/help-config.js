// SPDX-License-Identifier: Apache-2.0

export function renderPortalURL(url = window.location.origin) {
  const base = url.replace(/\/+$/, "") || window.location.origin;
  const shellValue = "'" + base.replaceAll("'", "'\"'\"'") + "'";
  for (const field of document.querySelectorAll("[data-portal-url]")) {
    field.textContent = shellValue;
  }
}
