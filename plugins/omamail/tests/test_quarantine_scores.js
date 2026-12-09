const assert = require("assert")
const { load } = require("./load")
const scores = load("providers/QuarantineScores.js")
const message = { id: "42:Mailfilter/Quarantine", subject: "Original subject" }
const catalog = { version: 1, accountId: "imap:me@example.com", imapHost: "127.0.0.1", imapPort: 1993,
  username: "me@example.com", quarantineFolder: "Mailfilter/Quarantine", uidValidity: 10,
  scores: { "42:Mailfilter/Quarantine": { spam: 5.7, phishing: 4 } } }
const connection = { imapHost: "127.0.0.1", imapPort: 1993, username: "me@example.com", insecure: false }
const label = (msg = message, data = catalog, account = "imap:me@example.com", settings = connection, validity = { "Mailfilter/Quarantine": 10 }) =>
  scores.subject(msg, data, account, "imap", settings, validity)
assert.strictEqual(label(), "[Spam: 5.7 | Phishing: 4.0] Original subject")
assert.strictEqual(message.subject, "Original subject", "display never mutates the original or reply subject")
assert.strictEqual(scores.displayStatus([message], catalog, catalog.accountId, "imap", connection,
  { "Mailfilter/Quarantine": 10 }).labelled, 1)
assert.strictEqual(label({ ...message, id: "42:INBOX" }), "Original subject", "released/Inbox mail is never decorated")
assert.strictEqual(label(message, catalog, "imap:another@example.com"), "Original subject")
assert.strictEqual(label(message, catalog, "imap:me@example.com", { ...connection, imapHost: "imap.external.test" }), "Original subject")
assert.strictEqual(label(message, catalog, "imap:me@example.com", { ...connection, imapPort: 993 }), "Original subject")
assert.strictEqual(label(message, catalog, "imap:me@example.com", connection, { "Mailfilter/Quarantine": 11 }), "Original subject", "stale UIDVALIDITY cannot label a reused UID")
assert.strictEqual(label(message, catalog, "imap:me@example.com", connection, {}), "Original subject")
const unknown = JSON.parse(JSON.stringify(catalog))
unknown.scores[message.id] = { spam: null, phishing: 0 }
assert.strictEqual(label(message, unknown), "[Spam: n/a | Phishing: 0.0] Original subject")
unknown.scores[message.id] = { spam: -1.2, phishing: null }
assert.strictEqual(label(message, unknown), "[Spam: -1.2 | Phishing: n/a] Original subject")
assert.strictEqual(scores.parse("not json").version, undefined)

const secondId = "imap:second@example.com"
const index = scores.parseIndex(JSON.stringify({ version: 1, accounts: {
  [secondId]: "second/quarantine-scores.json"
} }))
assert.strictEqual(scores.catalogFile(index, secondId), "second/quarantine-scores.json")
assert.strictEqual(scores.catalogFile(index, catalog.accountId), "quarantine-scores.json", "legacy catalog remains available")
assert.strictEqual(scores.catalogFile(scores.parseIndex("invalid"), secondId), "quarantine-scores.json")
assert.strictEqual(scores.catalogFile(scores.parseIndex('{"version":1,"accounts":[]}'), secondId), "quarantine-scores.json")
for (const path of ["../quarantine-scores.json", "/quarantine-scores.json", "second/../quarantine-scores.json",
  "second\\quarantine-scores.json", "file:///quarantine-scores.json", "second/other.json", "", 42]) {
  assert.strictEqual(scores.catalogFile({version: 1, accounts: {[secondId]: path}}, secondId), "quarantine-scores.json")
}
const secondCatalog = { ...catalog, accountId: secondId, username: "second@example.com",
  scores: { [message.id]: { spam: 8.2, phishing: 0 } } }
const secondConnection = { ...connection, username: secondCatalog.username }
assert.strictEqual(label(message, secondCatalog, secondId, secondConnection), "[Spam: 8.2 | Phishing: 0.0] Original subject")
assert.strictEqual(label(message, catalog, secondId, secondConnection), "Original subject", "old account catalog cannot label overlapping UIDs after a switch")
assert.strictEqual(label(message, secondCatalog), "Original subject", "second catalog cannot label first-account messages")
assert.strictEqual(label(), "[Spam: 5.7 | Phishing: 4.0] Original subject", "switching back preserves the original catalog")
console.log("Quarantine score display ok")
