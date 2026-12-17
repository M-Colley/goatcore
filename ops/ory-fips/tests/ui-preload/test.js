// SPDX-License-Identifier: Apache-2.0
// Run by run.sh in a directory holding preload.js and the certificates it makes.
"use strict"
const test = require("node:test")
const assert = require("node:assert")
const fs = require("fs")
const https = require("https")
const path = require("path")
const { spawn } = require("child_process")

// The test servers run in this process, so a child is awaited, never run synchronously.
function run(args, env) {
  return new Promise((resolve) => {
    const c = spawn(process.execPath, args, { env: Object.assign({ PATH: process.env.PATH }, env) })
    let stdout = ""
    let stderr = ""
    c.stdout.on("data", (d) => (stdout += d))
    c.stderr.on("data", (d) => (stderr += d))
    c.on("close", (status) => resolve({ status, stdout, stderr }))
  })
}

const D = process.cwd()
const f = (n) => fs.readFileSync(path.join(D, n))

// A server presenting <name>.crt, asking for a client certificate from bundle.pem
// (optional), and answering with the client's URI SAN or "none".
function server(name, extra = {}) {
  return new Promise((resolve) => {
    const s = https.createServer(
      Object.assign(
        { cert: f(`${name}.crt`), key: f(`${name}.key`), ca: f("bundle.pem"), requestCert: true, rejectUnauthorized: false },
        extra,
      ),
      (req, res) => {
        const peer = req.socket.getPeerCertificate()
        const uri = peer && peer.subjectaltname ? peer.subjectaltname.replace(/^.*URI:/, "") : "none"
        res.end(`client=${uri} proto=${req.socket.getProtocol()}`)
      },
    )
    s.listen(0, "127.0.0.1", () => resolve(s))
  })
}

// A child node with the preload, fetching https://<host>:<port>/ through the
// global agent as axios does. Prints the body, or ERR <message>.
const SVID = path.join(D, "svid")
function fetch(port, env, opts = {}) {
  const code = `
    const https = require("https")
    https.get(${JSON.stringify(Object.assign({ host: "127.0.0.1", port, path: "/" }, opts))}, (r) => {
      let b = ""; r.on("data", (c) => (b += c)); r.on("end", () => console.log(b))
    }).on("error", (e) => console.log("ERR " + e.message))`
  return run(["--require", path.join(D, "preload.js"), "-e", code], env)
}
function envFor(port, id = "spiffe://example.org/kratos") {
  return {
    GOAT_TLS_UPSTREAM_CERT_FILE: path.join(SVID, "svid.pem"),
    GOAT_TLS_UPSTREAM_KEY_FILE: path.join(SVID, "svid-key.pem"),
    GOAT_TLS_UPSTREAM_CA_FILE: path.join(SVID, "bundle.pem"),
    GOAT_TLS_UPSTREAM_SPIFFE_IDS: `127.0.0.1:${port}=${id}`,
  }
}
function placeSvid(name) {
  fs.mkdirSync(SVID, { recursive: true })
  fs.copyFileSync(path.join(D, `${name}.crt`), path.join(SVID, "svid.pem.tmp"))
  fs.renameSync(path.join(SVID, "svid.pem.tmp"), path.join(SVID, "svid.pem"))
  fs.copyFileSync(path.join(D, `${name}.key`), path.join(SVID, "svid-key.pem.tmp"))
  fs.renameSync(path.join(SVID, "svid-key.pem.tmp"), path.join(SVID, "svid-key.pem"))
  fs.copyFileSync(path.join(D, "bundle.pem"), path.join(SVID, "bundle.pem"))
}
placeSvid("ui")

test("a listed host: presents the SVID, accepts the server's SPIFFE ID, TLS 1.3", async () => {
  const s = await server("kratos")
  const r = await fetch(s.address().port, envFor(s.address().port))
  s.close()
  assert.match(r.stdout, /^client=spiffe:\/\/example\.org\/selfservice-ui proto=TLSv1\.3$/m, r.stdout + r.stderr)
})

for (const [name, why] of [
  ["wrongid", /server SPIFFE ID spiffe:\/\/example\.org\/other is not spiffe:\/\/example\.org\/kratos/],
  ["twouri", /carries 2 URI SANs/],
  ["otherca", /^ERR /],
]) {
  test(`refuses a server presenting ${name}`, async () => {
    const s = await server(name)
    const r = await fetch(s.address().port, envFor(s.address().port))
    s.close()
    assert.match(r.stdout, /^ERR /m, r.stdout)
    assert.match(r.stdout, why, r.stdout)
  })
}

test("refuses a server that offers only TLS 1.2", async () => {
  const s = await server("kratos", { maxVersion: "TLSv1.2" })
  const r = await fetch(s.address().port, envFor(s.address().port))
  s.close()
  assert.match(r.stdout, /^ERR /m, r.stdout)
})

test("an unlisted host keeps the default agent: no client certificate", async () => {
  const s = await server("kratos")
  const port = s.address().port
  const env = envFor(port)
  env.GOAT_TLS_UPSTREAM_SPIFFE_IDS = "kratos:4433=spiffe://example.org/kratos"
  const r = await fetch(port, env, { rejectUnauthorized: false })
  s.close()
  assert.match(r.stdout, /^client=none /m, r.stdout + r.stderr)
})

test("a rotated SVID is presented at the next connection, without a restart", async () => {
  const s = await server("kratos")
  const port = s.address().port
  const code = `
    const https = require("https"), fs = require("fs")
    const get = () => new Promise((ok) => https.get({ host: "127.0.0.1", port: ${port}, path: "/" }, (r) => {
      let b = ""; r.on("data", (c) => (b += c)); r.on("end", () => ok(b))
    }).on("error", (e) => ok("ERR " + e.message)))
    ;(async () => {
      console.log(await get())
      for (const [src, dst] of [["ui2.crt", "svid.pem"], ["ui2.key", "svid-key.pem"]]) {
        fs.copyFileSync(${JSON.stringify(D)} + "/" + src, ${JSON.stringify(SVID)} + "/" + dst + ".tmp")
        fs.renameSync(${JSON.stringify(SVID)} + "/" + dst + ".tmp", ${JSON.stringify(SVID)} + "/" + dst)
      }
      console.log(await get())
    })()`
  const r = await run(["--require", path.join(D, "preload.js"), "-e", code], envFor(port))
  s.close()
  placeSvid("ui")
  const lines = r.stdout.trim().split("\n")
  assert.match(lines[0], /^client=spiffe:\/\/example\.org\/selfservice-ui proto/, r.stdout + r.stderr)
  assert.match(lines[1], /^client=spiffe:\/\/example\.org\/selfservice-ui-rotated proto/, r.stdout + r.stderr)
})

test("none set: nothing changes", async () => {
  const r = await fetch(9, {})
  assert.strictEqual(r.status, 0)
  assert.match(r.stdout, /^ERR /m)
  assert.doesNotMatch(r.stderr, /goat upstream mTLS/)
})

for (const [what, env, msg] of [
  ["some but not all", { GOAT_TLS_UPSTREAM_CERT_FILE: "/x" }, /set together or not at all; missing GOAT_TLS_UPSTREAM_KEY_FILE/],
  ["a malformed entry", Object.assign(envFor(1), { GOAT_TLS_UPSTREAM_SPIFFE_IDS: "kratos=spiffe://example.org/kratos" }), /is not host:port=/],
  ["an ID that is not SPIFFE", Object.assign(envFor(1), { GOAT_TLS_UPSTREAM_SPIFFE_IDS: "kratos:4433=https://kratos" }), /is not a SPIFFE ID/],
  ["a file that cannot be read", Object.assign(envFor(1), { GOAT_TLS_UPSTREAM_KEY_FILE: "/nonexistent" }), /cannot be used: \/nonexistent/],
]) {
  test(`refuses to start with ${what}`, async () => {
    const r = await fetch(1, env)
    assert.strictEqual(r.status, 2, r.stderr)
    assert.match(r.stderr, /goat upstream mTLS: refusing to start: /)
    assert.match(r.stderr, msg)
  })
}

test("a new SVID whose key is not written yet is held back: the last matching pair is presented", async () => {
  const s = await server("kratos")
  const port = s.address().port
  const code = `
    const https = require("https"), fs = require("fs")
    const get = () => new Promise((ok) => https.get({ host: "127.0.0.1", port: ${port}, path: "/" }, (r) => {
      let b = ""; r.on("data", (c) => (b += c)); r.on("end", () => ok(b))
    }).on("error", (e) => ok("ERR " + e.message)))
    const put = (src, dst) => {
      fs.copyFileSync(${JSON.stringify(D)} + "/" + src, ${JSON.stringify(SVID)} + "/" + dst + ".tmp")
      fs.renameSync(${JSON.stringify(SVID)} + "/" + dst + ".tmp", ${JSON.stringify(SVID)} + "/" + dst)
    }
    ;(async () => {
      console.log(await get())
      put("ui2.crt", "svid.pem")
      console.log(await get())
      put("ui2.key", "svid-key.pem")
      console.log(await get())
    })()`
  const r = await run(["--require", path.join(D, "preload.js"), "-e", code], envFor(port))
  s.close()
  placeSvid("ui")
  const lines = r.stdout.trim().split("\n")
  assert.match(lines[0], /^client=spiffe:\/\/example\.org\/selfservice-ui proto/, r.stdout + r.stderr)
  assert.match(lines[1], /^client=spiffe:\/\/example\.org\/selfservice-ui proto/, r.stdout + r.stderr)
  assert.match(lines[2], /^client=spiffe:\/\/example\.org\/selfservice-ui-rotated proto/, r.stdout + r.stderr)
  assert.match(r.stderr, /do not match yet/, r.stderr)
})

test("a bundle or key read mid-write is not adopted: the last complete copy is used", async () => {
  const s = await server("kratos")
  const port = s.address().port
  const code = `
    const https = require("https"), fs = require("fs")
    const get = () => new Promise((ok) => https.get({ host: "127.0.0.1", port: ${port}, path: "/" }, (r) => {
      let b = ""; r.on("data", (c) => (b += c)); r.on("end", () => ok(b))
    }).on("error", (e) => ok("ERR " + e.message)))
    // In place, as spiffe-helper's os.WriteFile does: the first half, then the whole file.
    const half = (f) => { const d = fs.readFileSync(f); fs.writeFileSync(f, d.subarray(0, d.length >> 1)); return d }
    ;(async () => {
      console.log(await get())
      const bundle = half(${JSON.stringify(SVID)} + "/bundle.pem")
      console.log(await get())
      fs.writeFileSync(${JSON.stringify(SVID)} + "/bundle.pem", bundle)
      const key = half(${JSON.stringify(SVID)} + "/svid-key.pem")
      console.log(await get())
      fs.writeFileSync(${JSON.stringify(SVID)} + "/svid-key.pem", key)
      console.log(await get())
    })()`
  const r = await run(["--require", path.join(D, "preload.js"), "-e", code], envFor(port))
  s.close()
  placeSvid("ui")
  const lines = r.stdout.trim().split("\n")
  assert.strictEqual(lines.length, 4, r.stdout + r.stderr)
  for (const l of lines) assert.match(l, /^client=spiffe:\/\/example\.org\/selfservice-ui proto/, r.stdout + r.stderr)
  assert.match(r.stderr, /bundle\.pem cannot be used/, r.stderr)
  assert.match(r.stderr, /svid-key\.pem cannot be used/, r.stderr)
})
