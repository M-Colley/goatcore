(function () {
  const panel = document.querySelector("[data-private-repository-access]");
  if (!panel) return;

  const error = panel.querySelector("[data-repo-request-error]");
  panel.addEventListener("input", function (event) {
    if (event.target.id === "repo-preview-login") {
      panel.querySelector("[data-repo-grant]")?.remove();
    }
  });

  panel.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (panel.getAttribute("aria-busy") === "true") return;

    const form = event.target;
    const url = new URL(form.action);
    const fields = new URLSearchParams(new FormData(form));
    const post = form.method === "post";
    if (!post) url.search = fields;
    const controls = panel.querySelectorAll("input[type=text], button");
    controls.forEach(control => { control.disabled = true; });
    panel.setAttribute("aria-busy", "true");
    error.hidden = true;

    try {
      const response = await fetch(url, {
        method: form.method, body: post ? fields : undefined,
        credentials: "same-origin", redirect: "error", cache: "no-store",
      });
      if (!(response.headers.get("content-type") || "").startsWith("text/html")) {
        throw new Error("Unexpected response");
      }
      const fragment = document.createElement("template");
      fragment.innerHTML = await response.text();
      const replacement = fragment.content.firstElementChild;
      if (fragment.content.childElementCount !== 1 || !replacement?.matches("[data-private-repository-controls]")) {
        throw new Error("Repository controls unavailable");
      }
      panel.querySelector("[data-private-repository-controls]").replaceWith(replacement);
      (replacement.querySelector("[data-repo-account], [role=alert]") ||
       replacement.querySelector("[role=status]"))?.focus();
    } catch {
      error.textContent = post
        ? "The grant result could not be loaded. Reload the record before retrying."
        : "The GitHub account preview could not be loaded. Try again.";
      error.hidden = false;
    } finally {
      controls.forEach(control => { control.disabled = false; });
      panel.removeAttribute("aria-busy");
    }
  });
})();
