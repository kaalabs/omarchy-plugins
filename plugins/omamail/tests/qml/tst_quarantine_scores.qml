import QtQuick
import QtTest
import "../../providers/QuarantineScores.js" as Scores

TestCase {
  name: "QuarantineScoreDisplay"

  function test_displayOnlyAndUidValidityBinding() {
    var message = { id: "42:Mailfilter/Quarantine", subject: "Original subject" }
    var catalog = { version: 1, accountId: "imap:me@example.com", imapHost: "127.0.0.1", imapPort: 1993,
      username: "me@example.com", quarantineFolder: "Mailfilter/Quarantine", uidValidity: 10,
      scores: { "42:Mailfilter/Quarantine": { spam: 5.7, phishing: 4 } } }
    var connection = { imapHost: "127.0.0.1", imapPort: 1993, username: "me@example.com", insecure: false }
    compare(Scores.subject(message, catalog, catalog.accountId, "imap", connection, { "Mailfilter/Quarantine": 10 }),
      "[Spam: 5.7 | Phishing: 4.0] Original subject")
    compare(message.subject, "Original subject")
    compare(Scores.subject(message, catalog, catalog.accountId, "imap", connection, { "Mailfilter/Quarantine": 11 }),
      "Original subject")
    message.id = "42:INBOX"
    compare(Scores.subject(message, catalog, catalog.accountId, "imap", connection, { "Mailfilter/Quarantine": 10 }),
      "Original subject")
  }

  function test_catalogSelectionAndAccountSwitching() {
    var index = Scores.parseIndex('{"version":1,"accounts":{"imap:second@example.com":"second/quarantine-scores.json"}}')
    compare(Scores.catalogFile(index, "imap:second@example.com"), "second/quarantine-scores.json")
    compare(Scores.catalogFile(index, "imap:first@example.com"), "quarantine-scores.json")
    compare(Scores.catalogFile(Scores.parseIndex("bad json"), "imap:second@example.com"), "quarantine-scores.json")
    index.accounts["imap:second@example.com"] = "../quarantine-scores.json"
    compare(Scores.catalogFile(index, "imap:second@example.com"), "quarantine-scores.json")

    var message = { id: "42:Mailfilter/Quarantine", subject: "Original subject" }
    var catalog = { version: 1, accountId: "imap:second@example.com", imapHost: "127.0.0.1", imapPort: 1993,
      username: "second@example.com", quarantineFolder: "Mailfilter/Quarantine", uidValidity: 10,
      scores: { "42:Mailfilter/Quarantine": { spam: 8.2, phishing: 0 } } }
    var connection = { imapHost: "127.0.0.1", imapPort: 1993, username: "second@example.com", insecure: false }
    compare(Scores.subject(message, catalog, catalog.accountId, "imap", connection, { "Mailfilter/Quarantine": 10 }),
      "[Spam: 8.2 | Phishing: 0.0] Original subject")
    compare(Scores.subject(message, catalog, "imap:first@example.com", "imap", connection, { "Mailfilter/Quarantine": 10 }),
      "Original subject")
    compare(message.subject, "Original subject")
  }
}
