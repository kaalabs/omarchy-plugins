.pragma library

// Optional, private mailfilter sidecar. Scores are display metadata, never an
// amendment to a message resource, cached original subject, or outgoing reply.
function parse(text) {
  try {
    var value = JSON.parse(String(text || ""))
    return value && value.version === 1 && value.scores ? value : ({})
  } catch (e) { return ({}) }
}

// The optional index selects a private per-account sidecar. Old installations
// keep their root catalog; the subject gate below still checks its identity.
function parseIndex(text) {
  try {
    var value = JSON.parse(String(text || ""))
    return value && value.version === 1 && value.accounts
      && typeof value.accounts === "object" && !Array.isArray(value.accounts) ? value : ({})
  } catch (e) { return ({}) }
}

function catalogFile(index, accountId) {
  var entries = index && index.version === 1 ? index.accounts : null
  var path = entries && entries[String(accountId || "")]
  // Never turn an account-controlled setting into an arbitrary file read.
  return typeof path === "string" && /^(?:[a-zA-Z0-9_-]+\/)*quarantine-scores\.json$/.test(path)
    ? path : "quarantine-scores.json"
}

function score(value, nonnegative) {
  return typeof value === "number" && isFinite(value) && (!nonnegative || value >= 0)
    ? value.toFixed(1) : "n/a"
}

function subject(message, catalog, accountId, providerId, settings, validities) {
  var original = message ? String(message.subject || "") : ""
  var source = catalog || ({})
  var connection = settings || ({})
  var loopback = ["127.0.0.1", "localhost", "::1"]
  if (!message || source.version !== 1 || providerId !== "imap"
      || accountId !== source.accountId || loopback.indexOf(String(connection.imapHost || "")) < 0
      || loopback.indexOf(String(source.imapHost || "")) < 0
      || Number(connection.imapPort) !== Number(source.imapPort)
      || String(connection.username || "") !== String(source.username || "")
      || connection.insecure === true) return original
  var id = String(message.id || "")
  var colon = id.indexOf(":")
  if (colon < 1 || !/^\d+$/.test(id.substring(0, colon))
      || id.substring(colon + 1) !== source.quarantineFolder) return original
  var validity = Number(validities && validities[source.quarantineFolder])
  if (!isFinite(validity) || validity <= 0 || validity !== Number(source.uidValidity)) return original
  var entry = source.scores && source.scores[id]
  if (!entry) return original
  return "[Spam: " + score(entry.spam, false) + " | Phishing: "
    + score(entry.phishing, true) + "] " + original
}

// Read-only runtime verification: counts only, never original/display subjects.
function displayStatus(messages, catalog, accountId, providerId, settings, validities) {
  var rows = Array.isArray(messages) ? messages : []
  var labelled = 0
  for (var i = 0; i < rows.length; i++) {
    if (subject(rows[i], catalog, accountId, providerId, settings, validities)
        !== String(rows[i].subject || "")) labelled++
  }
  return { rows: rows.length, labelled: labelled,
    catalogEntries: catalog && catalog.scores ? Object.keys(catalog.scores).length : 0,
    uidValidity: Number(validities && catalog && validities[catalog.quarantineFolder]) || 0 }
}
