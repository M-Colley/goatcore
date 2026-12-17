// SPDX-License-Identifier: Apache-2.0
//
// Loaded into the selfservice-ui container (oryd/kratos-selfservice-ui-node)
// with NODE_OPTIONS=--require, so the UI presents its X.509-SVID to the Ory
// listeners that require a client certificate (row 7 of
// docs/design/validated-encryption-every-hop.md, §1.2). The image is unchanged.
//
// The UI calls Kratos and Hydra through @ory/client on axios, which passes no
// agent, so Node's https.globalAgent makes every connection. This replaces
// https.globalAgent with an agent that, for each host:port it lists:
//
//   - presents the certificate and key in GOAT_TLS_UPSTREAM_CERT_FILE and
//     GOAT_TLS_UPSTREAM_KEY_FILE (spiffe-helper's svid.pem and svid-key.pem);
//   - accepts the server only if its chain ends at a CA in
//     GOAT_TLS_UPSTREAM_CA_FILE (spiffe-helper's bundle.pem) and its
//     certificate carries exactly one URI SAN, the SPIFFE ID listed for it;
//   - offers TLS 1.3 only, with the groups P-256 and P-384.
//
// The three files are read again at the next connection after their
// modification time or size changes, so a rotated SVID or bundle needs no
// restart. spiffe-helper rewrites each file in place, one after the other:
// a read that finds a PEM block cut short keeps the last complete copy, and a
// new certificate is presented only once the key file holds its key; until
// then the last certificate and key that match are presented.
// Every other host keeps Node's default behaviour.
//
//   GOAT_TLS_UPSTREAM_SPIFFE_IDS  comma-separated host:port=SPIFFE ID, for example
//                                 kratos:4433=spiffe://example.org/kratos
//
// All four set: on. None set: nothing changes. Some but not all, a malformed
// entry or a file that cannot be read: the process stops as it starts.

"use strict"

const crypto = require("crypto")
const fs = require("fs")
const https = require("https")
const tls = require("tls")

const VARS = [
  "GOAT_TLS_UPSTREAM_CERT_FILE",
  "GOAT_TLS_UPSTREAM_KEY_FILE",
  "GOAT_TLS_UPSTREAM_CA_FILE",
  "GOAT_TLS_UPSTREAM_SPIFFE_IDS",
]

function refuse(msg) {
  process.stderr.write(`goat upstream mTLS: refusing to start: ${msg}\n`)
  process.exit(2)
}

function parseIds(value) {
  const ids = new Map()
  for (const raw of value.split(",")) {
    const entry = raw.trim()
    if (entry === "") continue
    const eq = entry.indexOf("=")
    const hostPort = eq > 0 ? entry.slice(0, eq) : ""
    const id = eq > 0 ? entry.slice(eq + 1) : ""
    if (!/^[A-Za-z0-9.-]+:[0-9]{1,5}$/.test(hostPort)) {
      refuse(`GOAT_TLS_UPSTREAM_SPIFFE_IDS entry ${JSON.stringify(entry)} is not host:port=spiffe://<trust domain>/<path>`)
    }
    if (!/^spiffe:\/\/[a-z0-9.-]+\/[^\s,]+$/.test(id)) {
      refuse(`GOAT_TLS_UPSTREAM_SPIFFE_IDS entry ${JSON.stringify(entry)}: ${JSON.stringify(id)} is not a SPIFFE ID`)
    }
    ids.set(hostPort.toLowerCase(), id)
  }
  if (ids.size === 0) refuse("GOAT_TLS_UPSTREAM_SPIFFE_IDS lists no host")
  return ids
}

// Throws unless data is one or more complete PEM certificates, each of which
// parses: a file read while spiffe-helper rewrites it can end mid-block.
function completeCerts(data) {
  const text = data.toString("latin1")
  const blocks = text.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g) || []
  const begins = (text.match(/-----BEGIN /g) || []).length
  if (blocks.length === 0 || blocks.length !== begins) throw new Error("not complete PEM certificates")
  for (const b of blocks) new crypto.X509Certificate(b)
}

// Throws unless data is one complete PEM private key.
function completeKey(data) {
  const text = data.toString("latin1")
  if ((text.match(/-----BEGIN /g) || []).length !== 1 || !/-----END [A-Z ]*PRIVATE KEY-----/.test(text)) {
    throw new Error("not one complete PEM private key")
  }
  crypto.createPrivateKey(data)
}

// A file read again when its modification time or size changes. A read that
// fails, or whose contents do not pass check, keeps the last good contents and
// says so once; the file is read again at the next call.
class Watched {
  constructor(path, check) {
    this.path = path
    this.check = check
    this.stamp = ""
    this.data = null
    this.warned = false
  }
  // The stamp and the contents come from one open descriptor, so a file
  // replaced between the two cannot pair one file's stamp with another's bytes.
  get() {
    let fd
    try {
      fd = fs.openSync(this.path, "r")
    } catch (err) {
      return this.keep(err)
    }
    try {
      const st = fs.fstatSync(fd)
      const stamp = `${st.mtimeMs}:${st.size}`
      if (stamp !== this.stamp) {
        const data = fs.readFileSync(fd)
        if (data.length === 0) throw new Error("empty")
        if (this.check) this.check(data)
        this.data = data
        this.stamp = stamp
        this.warned = false
      }
    } catch (err) {
      return this.keep(err)
    } finally {
      fs.closeSync(fd)
    }
    return this.data
  }
  keep(err) {
    if (this.data === null) throw new Error(`${this.path}: ${err.message}`)
    if (!this.warned) {
      process.stderr.write(`goat upstream mTLS: ${this.path} cannot be used (${err.message}); keeping the last good copy\n`)
      this.warned = true
    }
    return this.data
  }
}

function uriSans(cert) {
  // subjectaltname: "DNS:kratos, URI:spiffe://example.org/kratos"
  const alt = cert && cert.subjectaltname ? cert.subjectaltname : ""
  return alt
    .split(/,\s*/)
    .filter((s) => s.startsWith("URI:"))
    .map((s) => s.slice(4))
}

function checkSpiffeId(want) {
  return (_host, cert) => {
    const uris = uriSans(cert)
    if (uris.length !== 1) {
      return new Error(`server certificate carries ${uris.length} URI SANs, want exactly one (${want})`)
    }
    if (uris[0] !== want) {
      return new Error(`server SPIFFE ID ${uris[0]} is not ${want}`)
    }
    return undefined
  }
}

function install(env) {
  const set = VARS.filter((v) => (env[v] || "") !== "")
  if (set.length === 0) return null
  if (set.length !== VARS.length) {
    const missing = VARS.filter((v) => !set.includes(v))
    refuse(`${VARS.join(", ")} are set together or not at all; missing ${missing.join(", ")}`)
  }
  const ids = parseIds(env.GOAT_TLS_UPSTREAM_SPIFFE_IDS)
  const cert = new Watched(env.GOAT_TLS_UPSTREAM_CERT_FILE, completeCerts)
  const key = new Watched(env.GOAT_TLS_UPSTREAM_KEY_FILE, completeKey)
  const ca = new Watched(env.GOAT_TLS_UPSTREAM_CA_FILE, completeCerts)
  let pair
  try {
    pair = { cert: cert.get(), key: key.get() }
    tls.createSecureContext({ cert: pair.cert, key: pair.key, ca: ca.get() })
  } catch (err) {
    refuse(`the SVID, key or bundle cannot be used: ${err.message}`)
  }
  // The certificate and key to present: a newly read pair replaces the last
  // one only if the key belongs to the certificate.
  let mismatchWarned = false
  const currentPair = () => {
    const c = cert.get()
    const k = key.get()
    if (c === pair.cert && k === pair.key) return pair
    try {
      tls.createSecureContext({ cert: c, key: k })
    } catch (err) {
      if (!mismatchWarned) {
        process.stderr.write(
          `goat upstream mTLS: the new SVID and key do not match yet (${err.message}); presenting the last matching pair\n`,
        )
        mismatchWarned = true
      }
      return pair
    }
    pair = { cert: c, key: k }
    mismatchWarned = false
    return pair
  }
  const debug = (env.GOAT_TLS_UPSTREAM_DEBUG || "") === "1"

  class GoatAgent extends https.Agent {
    createConnection(options, cb) {
      const host = String(options.host || options.hostname || "").toLowerCase()
      const want = ids.get(`${host}:${options.port || 443}`)
      if (!want) return super.createConnection(options, cb)
      const { cert: c, key: k } = currentPair()
      const opts = Object.assign({}, options, {
        cert: c,
        key: k,
        ca: ca.get(),
        rejectUnauthorized: true,
        minVersion: "TLSv1.3",
        ecdhCurve: "P-256:P-384",
        checkServerIdentity: checkSpiffeId(want),
        // A session resumed after the bundle changed would skip the chain check.
        session: undefined,
      })
      const sock = super.createConnection(opts, cb)
      if (debug) {
        sock.once("secureConnect", () => {
          const k = sock.getEphemeralKeyInfo() || {}
          process.stderr.write(
            `goat upstream mTLS: ${host}:${options.port} ${want} ${sock.getProtocol()} group ${k.name || k.type || "?"}\n`,
          )
        })
      }
      return sock
    }
    // Pooled sockets and cached sessions are keyed by the request's options,
    // which do not carry the SVID: no TLS session is reused across a rotation.
    getName(options) {
      return `${super.getName(options)}:goat`
    }
  }

  const agent = new GoatAgent({ maxCachedSessions: 0 })
  https.globalAgent = agent
  return agent
}

module.exports = { install, parseIds, uriSans, checkSpiffeId }

if (require.main !== module) {
  install(process.env)
}
