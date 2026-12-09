import QtQuick
import QtTest
import "../../providers" as Providers

Item {
  id: root
  property bool done: false
  property var result: null
  property string error: ""
  property int beats: 0
  property int maxGap: 0
  property double lastBeat: 0

  Providers.ImapClient {
    id: client
    auth: null
    email: "probe@example.invalid"
  }

  Timer {
    id: heartbeat
    interval: 20
    repeat: true
    onTriggered: {
      var now = Date.now()
      root.maxGap = Math.max(root.maxGap, now - root.lastBeat)
      root.lastBeat = now
      root.beats++
    }
  }

  function submit(status, text, detail, fetch, handle) {
    client.inFlight++
    client.decodeTransportResponse(status, Qt.btoa(text), Qt.btoa(detail),
      handle || client.newHandle(), function(value, error) {
        root.result = value
        root.error = error
        root.done = true
      }, fetch)
  }

  function fetchText(raw) {
    return '* 1 FETCH (UID 42 FLAGS (\\Seen) RFC822.SIZE ' + raw.length
      + ' BODY[] {' + raw.length + '}\r\n' + raw + ')\r\nA1 OK fetched\r\n'
  }

  TestCase {
    name: "ImapResponseWorker"
    when: windowShown

    function init() {
      root.done = false
      root.result = null
      root.error = ""
      root.beats = 0
      root.maxGap = 0
      root.lastBeat = Date.now()
      compare(client.inFlight, 0)
    }

    function test_textResponse() {
      root.submit(0, "* SEARCH 1 2 3\r\nA1 OK done\r\n", "", null, null)
      tryCompare(root, "done", true, 5000)
      compare(root.result, "* SEARCH 1 2 3\r\nA1 OK done\r\n")
      compare(root.error, "")
      compare(client.busy, false)
    }

    function test_serverAndTransportErrors() {
      root.submit(0, "A1 NO refused\r\n", "", null, null)
      tryCompare(root, "done", true, 5000)
      verify(root.error.length > 0)
      root.done = false
      root.submit(7, "", "connection failed", null, null)
      tryCompare(root, "done", true, 5000)
      verify(root.error.length > 0)
      compare(client.busy, false)
    }

    function test_abortedResponse() {
      var handle = client.newHandle()
      root.submit(0, "A1 OK done\r\n", "", null, handle)
      client.abortRequest(handle)
      tryCompare(client, "inFlight", 0, 5000)
      compare(root.done, false)
      compare(Object.keys(client.responseCallbacks).length, 0)
    }

    function test_unicodeBodyAndBinaryAttachment() {
      var raw = 'Content-Type: multipart/mixed; boundary=PROBE\r\n\r\n'
        + '--PROBE\r\nContent-Type: text/plain; charset=UTF-8\r\n'
        + 'Content-Transfer-Encoding: base64\r\n\r\n' + Qt.btoa("你好 😀 €") + '\r\n'
        + '--PROBE\r\nContent-Type: application/octet-stream; name=probe.bin\r\n'
        + 'Content-Transfer-Encoding: base64\r\n\r\nAAH+/w==\r\n--PROBE--\r\n'
      root.submit(0, root.fetchText(raw), "",
        {folder: "INBOX", full: true, special: {}}, null)
      tryCompare(root, "done", true, 5000)
      compare(root.error, "")
      compare(root.result[0].snippet, "你好 😀 €")
      compare(root.result[0].payload.parts[1].body.size, 4)
      compare(root.result[0].payload.parts[1].body.data, "AAH-_w")
    }

    function test_largeAttachmentKeepsEventLoopResponsive() {
      var encoded = "YWJj".repeat(349525)
      var raw = 'Content-Type: multipart/mixed; boundary=PROBE\r\n\r\n'
        + '--PROBE\r\nContent-Type: text/plain\r\n\r\nSynthetic body\r\n'
        + '--PROBE\r\nContent-Type: application/octet-stream; name=probe.bin\r\n'
        + 'Content-Disposition: attachment; filename=probe.bin\r\n'
        + 'Content-Transfer-Encoding: base64\r\n\r\n' + encoded + '\r\n--PROBE--\r\n'
      root.lastBeat = Date.now()
      heartbeat.start()
      root.submit(0, root.fetchText(raw), "",
        {folder: "INBOX", full: true, special: {}}, null)
      tryCompare(root, "done", true, 30000)
      heartbeat.stop()
      compare(root.error, "")
      compare(root.result.length, 1)
      compare(root.result[0].id, "42:INBOX")
      compare(root.result[0].payload.parts[1].body.size, 1048575)
      compare(root.result[0].payload.parts[1].body.data, encoded)
      compare(root.result[0].snippet, "Synthetic body")
      verify(root.beats > 1, "The GUI heartbeat must run during decoding")
      verify(root.maxGap < 1000, "GUI heartbeat gap: " + root.maxGap + "ms")
      compare(client.busy, false)
    }
  }
}
