import QtQuick
import QtTest
import "../../providers/ImapProtocol.js" as Imap

TestCase {
  name: "ImapDateOrdering"

  function test_internalDate() {
    compare(Imap.parseInternalDate('INTERNALDATE "14-Oct-2026 12:52:39 +0000"'),
      Date.UTC(2026, 9, 14, 12, 52, 39))
  }

  function test_timezoneOffsetsAndSpacePaddedDay() {
    compare(Imap.parseInternalDate('INTERNALDATE "17-Jul-2026 09:02:11 +0800"'),
      Date.UTC(2026, 6, 17, 1, 2, 11))
    compare(Imap.parseInternalDate('INTERNALDATE " 1-Jan-2026 00:15:00 -0430"'),
      Date.UTC(2026, 0, 1, 4, 45, 0))
  }

  function test_invalidDateDoesNotRollIntoAnotherMonth() {
    compare(Imap.parseInternalDate('INTERNALDATE "31-Feb-2026 12:00:00 +0000"'), 0)
    compare(Imap.parseInternalDate('INTERNALDATE "14-XYZ-2026 12:00:00 +0000"'), 0)
  }

  function test_restoredOldMessageDoesNotLeadPage() {
    var dates = Imap.parseUidDates([
      '* 1 FETCH (UID 900 INTERNALDATE "01-Jan-2020 12:00:00 +0000")',
      '* 2 FETCH (UID 30 INTERNALDATE "14-Oct-2026 12:00:00 +0000")',
      '* 3 FETCH (UID 20 INTERNALDATE "13-Oct-2026 12:00:00 +0000")'
    ].join("\r\n"))
    compare(Imap.dateSearchPage([900, 30, 20], dates, 0, 2).uids, [30, 20])
    compare(Imap.dateSearchPage([900, 30, 20], dates, 2, 2).uids, [900])
  }
}
