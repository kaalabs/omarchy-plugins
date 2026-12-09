import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Ui as Ui

Ui.Panel {
    id: root
    moduleName: "local.brownnoise"
    manageIpc: false

    readonly property string backend: decodeURIComponent(Qt.resolvedUrl("brownnoise.py").toString().replace(/^file:\/\//, ""))
    // Fallback mirrors install.py if manifest.json cannot be read or parsed.
    property string pluginVersion: "DIAG-PROPERTY"
    property var snapshot: ({ok: false, playing: false, ours: false, state: "stop"})
    property string statusError: "Verbinden met de woonkamer…"
    property string actionError: ""
    property int generation: 0
    property int pollGeneration: 0
    readonly property bool busy: actionProcess.running
    readonly property bool recovering: !!snapshot.recovering
    readonly property bool connecting: !!snapshot.ours && snapshot.state === "connecting"
    readonly property string stateLabel: snapshot.pending_pause ? "Pauzeren zodra de speler bereikbaar is"
        : recovering ? "Verbinding herstellen…"
        : !snapshot.ok ? "Niet verbonden"
        : snapshot.playing ? (snapshot.muted ? "Speelt · geluid gedempt" : "Speelt in de woonkamer")
        : connecting ? "Stream starten…"
        : snapshot.ours && snapshot.state === "pause" ? "Gepauzeerd"
        : snapshot.other_audio ? "De Roksan speelt andere audio" : "Klaar om af te spelen"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight

    function parseResult(text) {
        try { return JSON.parse(text) }
        catch (error) { return {ok: false, error: "Geen geldig antwoord. Probeer opnieuw."} }
    }

    function parseVersion(text) {
        try {
            var manifest = JSON.parse(text)
            return typeof manifest.version === "string" && manifest.version !== "" ? manifest.version : root.pluginVersion
        } catch (error) { return root.pluginVersion }
    }

    function refresh() {
        if (statusProcess.running || busy) return
        pollGeneration = generation
        statusProcess.running = true
    }

    function invoke(action) {
        if (busy) return
        generation++
        actionError = ""
        actionProcess.command = ["python3", root.backend, action]
        actionProcess.running = true
    }

    Component.onCompleted: refresh()
    onOpenedChanged: if (opened) refresh()

    FileView {
        id: manifestFile
        path: Qt.resolvedUrl("manifest.json")
        printErrors: false
        preload: true
        watchChanges: true
        onLoaded: root.pluginVersion = root.parseVersion(text())
        onFileChanged: manifestFile.reload()
    }

    Process {
        id: statusProcess
        command: ["python3", root.backend, "status", "--cached"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (root.busy || root.pollGeneration !== root.generation) return
                var result = root.parseResult(text)
                root.snapshot = result
                root.statusError = result.ok ? "" : result.error
            }
        }
    }
    Process {
        id: actionProcess
        stdout: StdioCollector {
            onStreamFinished: {
                var result = root.parseResult(text)
                root.actionError = result.ok ? "" : result.error
                if (result.ok || result.pending_pause || result.recovery_enabled) {
                    root.snapshot = result
                    root.statusError = ""
                } else root.open()
            }
        }
        onExited: settleTimer.restart()
    }
    Timer { id: settleTimer; interval: 600; onTriggered: root.refresh() }
    Timer { interval: root.opened ? 2000 : 5000; repeat: true; running: true; onTriggered: root.refresh() }

    Ui.WidgetButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        text: (root.busy || root.connecting || root.recovering ? "…" : root.snapshot.playing ? "Ⅱ" : "▶")
            + (root.bar && root.bar.vertical ? "" : " Ruis")
        active: !!root.snapshot.playing && !root.recovering
        tooltipText: "Brown Noise · Roksan · Woonkamer\n" + root.stateLabel
            + "\nKlik: afspelen/pauzeren · Rechtermuisknop: bediening"
            + (root.actionError ? "\n" + root.actionError : "")
        onPressed: function(mouseButton) {
            if (mouseButton === Qt.RightButton) root.toggle()
            else root.invoke("toggle")
        }
    }

    Ui.KeyboardPanel {
        id: panel
        anchorItem: button
        bar: root.bar
        owner: root
        open: root.opened
        focusTarget: content
        contentWidth: panel.fittedContentWidth(Style.space(350))
        contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(500))

        FocusScope {
            id: content
            anchors.fill: parent
            Keys.onEscapePressed: root.close()
            Column {
                id: column
                width: parent.width
                spacing: Style.space(12)
                Ui.PanelSectionHeader { text: "Brown Noise" }
                Text {
                    width: parent.width
                    text: "Roksan · Woonkamer"
                    color: Color.foreground
                    font.family: Style.font.family
                    font.pixelSize: Style.font.body
                    font.bold: true
                }
                Text {
                    width: parent.width
                    text: "Brown Noise versie " + root.pluginVersion
                    color: Color.foreground
                    font.family: Style.font.family
                    font.pixelSize: Style.font.caption
                }
                Text {
                    width: parent.width
                    text: root.busy ? "Even geduld…" : root.stateLabel
                    wrapMode: Text.Wrap
                    color: Color.foreground
                    font.family: Style.font.family
                    font.pixelSize: Style.font.bodySmall
                }
                Row {
                    width: parent.width
                    spacing: Style.space(8)
                    Ui.Button {
                        width: (parent.width - parent.spacing) / 2
                        text: "▶ Afspelen"
                        focusable: true
                        bordered: true
                        selected: !!root.snapshot.playing && !root.recovering
                        enabled: !root.busy && !root.snapshot.playing && !root.connecting && !root.recovering
                        opacity: enabled ? 1 : 0.45
                        fontSize: Style.font.bodySmall
                        onClicked: root.invoke("play")
                    }
                    Ui.Button {
                        width: (parent.width - parent.spacing) / 2
                        text: "Ⅱ Pauzeren"
                        focusable: true
                        bordered: true
                        enabled: !root.busy && (!!root.snapshot.recovery_enabled || !!root.snapshot.playing || root.connecting)
                        opacity: enabled ? 1 : 0.45
                        fontSize: Style.font.bodySmall
                        onClicked: root.invoke("pause")
                    }
                }
                Text {
                    width: parent.width
                    text: root.actionError || root.statusError
                    visible: text !== ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Color.urgent
                    font.family: Style.font.family
                    font.pixelSize: Style.font.caption
                }
                Ui.PanelSeparator { width: parent.width }
                Text {
                    width: parent.width
                    text: "De geluidslus van brownnoise.com, continu afgespeeld. Bij verbindingsverlies wordt de stream automatisch hersteld. Pauzeren stopt ook het herstel. Laat deze computer aan."
                    wrapMode: Text.Wrap
                    color: Color.foreground
                    font.family: Style.font.family
                    font.pixelSize: Style.font.caption
                }
            }
        }
    }
}
