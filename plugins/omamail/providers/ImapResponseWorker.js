.pragma library

// WorkerScript cannot use QML's .import syntax. These libraries have no
// imports or shared global names; Qt.include loads them into this worker's
// isolated engine, without copying either parser into another implementation.
var mailLibrary = Qt.include("../message/Message.js")
var protocolLibrary = Qt.include("ImapProtocol.js")

function fetchedMessage(entry, folder, full, special) {
  var payload = parseRfc822(entry.raw)
  var id = messageId(entry.uid, folder)
  return {
    id: id,
    threadId: id,
    labelIds: labelIdsFor(entry.flags, folder, special),
    internalDate: entry.internalDate,
    sizeEstimate: entry.size,
    payload: payload,
    snippet: full ? buildSnippet(extractBody(payload).text) : ""
  }
}

WorkerScript.onMessage = function(request) {
  var answer = { id: request.id, value: "", error: "" }
  try {
    if (mailLibrary.status !== 0 || protocolLibrary.status !== 0)
      throw new Error("The IMAP parsers could not be loaded")
    var detail = decodeResponse(request.err, base64ToBytes, bytesToLatin1)
    if (request.status !== 0) {
      answer.error = responseError(request.status, detail, "")
    } else {
      var text = decodeResponse(request.out, base64ToBytes, bytesToLatin1)
      if (isFailure(text)) {
        answer.error = responseError(0, failureDetail(text), "")
      } else if (request.fetch) {
        var fetched = parseFetch(text)
        var messages = []
        for (var i = 0; i < fetched.length; i++)
          messages.push(fetchedMessage(fetched[i], request.fetch.folder,
            request.fetch.full, request.fetch.special))
        answer.value = messages
      } else {
        answer.value = text
      }
    }
  } catch (error) {
    // Parser exceptions must settle the request, without putting mail content
    // from an exception into a log or a desktop notification.
    answer.error = "The IMAP response could not be decoded"
  }
  WorkerScript.sendMessage(answer)
}
