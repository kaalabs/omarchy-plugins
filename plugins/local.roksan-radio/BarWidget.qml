import QtQuick
import QtQuick.Controls
import Quickshell.Io
import qs.Commons
import qs.Ui as Ui

Ui.Panel {
    id: root
    moduleName: "local.roksan-radio"
    manageIpc: false

    readonly property string backend: decodeURIComponent(Qt.resolvedUrl("roksan_radio.py").toString().replace(/^file:\/\//, ""))
    property var snapshot: ({ok: false, state: "stop", volume: 0})
    property var stations: []
    property string statusError: "Connecting to Roksan…"
    property string stationError: ""
    property string actionError: ""
    readonly property bool playing: snapshot.state === "play" || snapshot.state === "stream"
    readonly property bool busy: actionProcess.running
    readonly property string stateLabel: !snapshot.ok ? "Offline" : snapshot.muted ? "Muted" : playing ? "Playing" : snapshot.state === "pause" ? "Paused" : snapshot.state === "stop" ? "Stopped" : "Connecting…"
    readonly property string stationName: {
        for (var i = 0; i < stations.length; i++) {
            if (stations[i].id === snapshot.station_id) return stations[i].name
        }
        return snapshot.station || "Choose a radio favourite"
    }
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight

    function refresh() {
        if (!statusProcess.running && !busy) statusProcess.running = true
    }

    function refreshStations() {
        if (!stationsProcess.running) stationsProcess.running = true
    }

    function invoke(action, path) {
        if (busy) return
        actionError = ""
        actionProcess.command = ["python3", root.backend, action]
        if (path) actionProcess.command = ["python3", root.backend, action, path]
        actionProcess.running = true
    }

    function parseResult(text) {
        try { return JSON.parse(text) }
        catch (error) { return {ok: false, error: "Unable to read the Roksan response. Try refreshing."} }
    }

    onOpenedChanged: if (opened) { refresh(); refreshStations() }

    Process {
        id: statusProcess
        command: ["python3", root.backend, "status"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                if (root.busy) return
                var result = root.parseResult(text)
                root.snapshot = result
                root.statusError = result.ok ? "" : result.error
            }
        }
    }

    Process {
        id: stationsProcess
        command: ["python3", root.backend, "favourites"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                var result = root.parseResult(text)
                if (result.ok) root.stations = result.stations
                root.stationError = result.ok ? result.warning || "" : result.error
            }
        }
    }

    Process {
        id: actionProcess
        stdout: StdioCollector {
            onStreamFinished: {
                var result = root.parseResult(text)
                root.actionError = result.ok ? "" : result.error
            }
        }
        onExited: {
            root.refresh()
            settleTimer.restart()
        }
    }

    Timer { id: settleTimer; interval: 900; onTriggered: root.refresh() }
    Timer { interval: root.opened ? 2000 : 5000; running: true; repeat: true; onTriggered: root.refresh() }
    Timer { interval: 60000; running: root.opened; repeat: true; onTriggered: root.refreshStations() }

    Ui.WidgetButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        text: root.bar && root.bar.vertical ? "♫" : "♫ Roksan"
        active: root.snapshot.ok && root.playing && !root.snapshot.muted
        tooltipText: "Roksan - Woonkamer · " + root.stateLabel + "\n" + (root.snapshot.station || "Choose a radio favourite") + "\nClick: controls · Middle-click: play/pause · Scroll: volume"
        onPressed: function(mouseButton) {
            if (mouseButton === Qt.MiddleButton) root.invoke(root.playing ? "pause" : "play")
            else if (mouseButton === Qt.RightButton) root.invoke("stop")
            else root.toggle()
        }
        onWheelMoved: function(delta) {
            if (delta !== 0) root.invoke(delta > 0 ? "volume-up" : "volume-down")
        }
    }

    Ui.KeyboardPanel {
        id: panel
        anchorItem: button
        bar: root.bar
        owner: root
        open: root.opened
        focusTarget: content
        contentWidth: panel.fittedContentWidth(Style.space(410))
        contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(620))

        FocusScope {
            id: content
            anchors.fill: parent
            Keys.onEscapePressed: root.close()

            Flickable {
                id: flick
                anchors.fill: parent
                contentWidth: width
                contentHeight: column.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}

                Column {
                    id: column
                    width: flick.width
                    spacing: Style.space(10)

                    Ui.PanelSectionHeader { text: "Roksan · Woonkamer" }
                    Text {
                        width: parent.width
                        text: root.stationName
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Color.foreground
                        font.family: Style.font.family
                        font.pixelSize: Style.font.body
                        font.bold: true
                    }
                    Text {
                        width: parent.width
                        text: root.snapshot.track || ""
                        visible: text !== ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Color.foreground
                        font.family: Style.font.family
                        font.pixelSize: Style.font.caption
                    }
                    Text {
                        width: parent.width
                        text: root.busy ? "Sending command…" : root.stateLabel
                        textFormat: Text.PlainText
                        color: Color.foreground
                        font.family: Style.font.family
                        font.pixelSize: Style.font.caption
                    }

                    Row {
                        width: parent.width
                        spacing: Style.space(5)
                        Repeater {
                            model: [{label: "▶ Play", action: "play"}, {label: "Ⅱ Pause", action: "pause"}, {label: "■ Stop", action: "stop"}]
                            Ui.Button {
                                required property var modelData
                                width: (parent.width - Style.space(10)) / 3
                                text: modelData.label
                                fontSize: Style.font.bodySmall
                                horizontalPadding: Style.space(5)
                                focusable: true
                                bordered: true
                                enabled: root.snapshot.ok && !root.busy
                                opacity: enabled ? 1 : 0.45
                                onClicked: root.invoke(modelData.action)
                            }
                        }
                    }

                    Row {
                        width: parent.width
                        spacing: Style.space(5)
                        Ui.Button {
                            width: (parent.width - Style.space(10)) / 3
                            text: "− Volume"
                            tooltipText: "Volume down · 2 dB"
                            fontSize: Style.font.bodySmall
                            horizontalPadding: Style.space(5)
                            focusable: true
                            bordered: true
                            enabled: root.snapshot.ok && !root.busy && root.snapshot.volume >= 0
                            opacity: enabled ? 1 : 0.45
                            onClicked: root.invoke("volume-down")
                        }
                        Text {
                            width: (parent.width - Style.space(10)) / 3
                            height: volumeUp.height
                            text: !root.snapshot.ok ? "—" : root.snapshot.volume < 0 ? "Fixed" : root.snapshot.volume + "%" + (root.snapshot.muted ? " · muted" : "")
                            textFormat: Text.PlainText
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            color: Color.foreground
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                        }
                        Ui.Button {
                            id: volumeUp
                            width: (parent.width - Style.space(10)) / 3
                            text: "+ Volume"
                            tooltipText: "Volume up · 2 dB"
                            fontSize: Style.font.bodySmall
                            horizontalPadding: Style.space(5)
                            focusable: true
                            bordered: true
                            enabled: root.snapshot.ok && !root.busy && root.snapshot.volume >= 0
                            opacity: enabled ? 1 : 0.45
                            onClicked: root.invoke("volume-up")
                        }
                    }

                    Text {
                        width: parent.width
                        text: root.actionError || root.statusError || root.stationError
                        visible: text !== ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Color.urgent
                        font.family: Style.font.family
                        font.pixelSize: Style.font.caption
                    }

                    Ui.PanelSeparator { width: parent.width }
                    Ui.PanelSectionHeader { text: "Radio favourites" }

                    Repeater {
                        // A stable count preserves focus while station metadata is refreshed.
                        model: root.stations.length
                        Ui.Button {
                            required property int index
                            readonly property var station: root.stations[index] || ({})
                            width: column.width
                            text: station.name || ""
                            iconText: selected ? "▶" : "♫"
                            selected: root.snapshot.ok && station.id === root.snapshot.station_id
                            tooltipText: station.source || ""
                            leftAlign: true
                            focusable: true
                            fontSize: Style.font.bodySmall
                            enabled: root.snapshot.ok && !root.busy
                            opacity: enabled ? 1 : 0.45
                            onActiveFocusChanged: if (activeFocus) {
                                var pos = mapToItem(flick.contentItem, 0, 0)
                                if (pos.y < flick.contentY) flick.contentY = pos.y
                                else if (pos.y + height > flick.contentY + flick.height)
                                    flick.contentY = pos.y + height - flick.height
                            }
                            onClicked: root.invoke("station", station.path)
                        }
                    }

                    Text {
                        width: parent.width
                        visible: root.stations.length === 0
                        text: stationsProcess.running ? "Loading favourites…" : "Save radio favourites in BluOS/TuneIn or add BluOS radio presets, then refresh."
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Color.foreground
                        font.family: Style.font.family
                        font.pixelSize: Style.font.caption
                    }
                    Ui.Button {
                        width: parent.width
                        text: stationsProcess.running ? "Refreshing…" : "↻ Refresh favourites"
                        fontSize: Style.font.bodySmall
                        focusable: true
                        enabled: !stationsProcess.running
                        onClicked: { root.refresh(); root.refreshStations() }
                    }
                }
            }
        }
    }
}
