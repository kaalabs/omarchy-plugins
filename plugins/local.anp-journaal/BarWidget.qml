import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui as Ui

// A normal in-process Omarchy Quattro widget, not another Quickshell instance.
Ui.BarWidget {
    id: root
    moduleName: "local.anp-journaal"

    readonly property string backend: decodeURIComponent(
        Qt.resolvedUrl("anp_journaal.py").toString().replace(/^file:\/\//, ""))
    property var snapshot: ({state: "idle", text: "ANP", tooltip: "Links klikken: open journaalpaneel"})
    property bool menuOpen: false
    property string actionError: ""
    property string alarmDraft: "07:00"
    property bool alarmTimeDirty: false
    property var pendingAlarmEnabled: null
    readonly property bool alarmEnabled: pendingAlarmEnabled !== null ? pendingAlarmEnabled : snapshot.alarm_enabled === true
    property int statusRevision: 0
    property bool statusRefreshQueued: false
    readonly property bool opened: menuOpen
    readonly property bool playbackActive: snapshot.state === "playing" || snapshot.state === "loading" || snapshot.state === "alarm"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight
    onSnapshotChanged: {
        if (!alarmTimeDirty) alarmDraft = snapshot.alarm_time || "07:00"
    }
    Component.onCompleted: refresh()

    function open() { menuOpen = true; refresh() }
    function close() { menuOpen = false }
    function toggleMenu() { if (menuOpen) close(); else open() }

    function refresh() {
        statusRefreshQueued = true
        runStatusRefresh()
    }

    function runStatusRefresh() {
        // Wait for both process exit and stdout, regardless of signal order.
        if (!statusRefreshQueued || statusProcess.running
                || !statusProcess.processFinished || !statusProcess.outputFinished) return
        statusRefreshQueued = false
        statusProcess.processFinished = false
        statusProcess.outputFinished = false
        statusProcess.revision = statusRevision
        statusProcess.running = true
    }

    function invoke(action, value) {
        if (actionProcess.running) return
        actionError = ""
        statusRevision++
        actionProcess.checkFeeds = action === "source"
        actionProcess.savingAlarmTime = action === "alarm" && value !== "on" && value !== "off"
        actionProcess.togglingAlarm = action === "alarm" && (value === "on" || value === "off")
        if (actionProcess.togglingAlarm) pendingAlarmEnabled = value === "on"
        var command = ["python3", root.backend, action]
        if (value !== undefined) command.push(value)
        actionProcess.command = command
        actionProcess.running = true
    }

    Process {
        id: actionProcess
        property bool checkFeeds: false
        property bool savingAlarmTime: false
        property bool togglingAlarm: false
        stderr: StdioCollector {
            onStreamFinished: root.actionError = this.text.trim()
        }
        onExited: function(exitCode) {
            // Invalidate reads begun before this action finished so old status
            // cannot undo the confirmed state or flash the toggle backwards.
            root.statusRevision++
            if (togglingAlarm) {
                if (exitCode === 0)
                    root.snapshot = Object.assign({}, root.snapshot, {alarm_enabled: root.pendingAlarmEnabled})
                root.pendingAlarmEnabled = null
            }
            if (exitCode === 0 && savingAlarmTime) root.alarmTimeDirty = false
            root.refresh()
            if (exitCode === 0 && checkFeeds && !feedProcess.running)
                feedProcess.running = true
        }
    }

    Process {
        id: feedProcess
        command: ["python3", root.backend, "check", "--all"]
        running: true
        onExited: root.refresh()
    }

    Timer {
        interval: 60000
        running: true
        repeat: true
        onTriggered: {
            if (!feedProcess.running) feedProcess.running = true
        }
    }

    // Local status stays responsive while the independent feed check is running.
    Process {
        id: statusProcess
        property int revision: 0
        property bool processFinished: true
        property bool outputFinished: true
        command: ["python3", root.backend, "status", "--json"]
        onExited: {
            processFinished = true
            Qt.callLater(root.runStatusRefresh)
        }
        stdout: StdioCollector {
            onStreamFinished: {
                if (statusProcess.revision === root.statusRevision && !actionProcess.running) {
                    try {
                        root.snapshot = JSON.parse(this.text)
                    } catch (error) {
                        root.snapshot = Object.assign({}, root.snapshot, {state: "error", text: "! ANP",
                            tooltip: "Unable to read status. Run anp-journaal doctor."})
                    }
                }
                statusProcess.outputFinished = true
                Qt.callLater(root.runStatusRefresh)
            }
        }
    }

    Timer {
        interval: 2000
        running: true
        repeat: true
        onTriggered: root.refresh()
    }

    Ui.WidgetButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        text: root.snapshot.text || "ANP"
        active: root.menuOpen || root.playbackActive || root.snapshot.new_available === true
        tooltipText: String(root.snapshot.tooltip || "Links klikken: open journaalpaneel")
        onPressed: function(buttonCode) {
            if (buttonCode === Qt.LeftButton) root.toggleMenu()
        }
    }

    Ui.KeyboardPanel {
        id: journaalPanel
        anchorItem: root
        bar: root.bar
        owner: root
        open: root.menuOpen
        focusTarget: panelColumn
        contentWidth: journaalPanel.fittedContentWidth(Style.space(430))
        contentHeight: journaalPanel.fittedContentHeight(panelColumn.implicitHeight)

        Column {
            id: panelColumn
            anchors.fill: parent
            spacing: Style.space(10)
            Keys.onEscapePressed: root.close()

            Ui.PanelSectionHeader { text: "Nieuwsbron kiezen" }

            Repeater {
                // Keep buttons/focus alive when the two-second status snapshot changes.
                model: (root.snapshot.sources || []).length

                Column {
                    id: sourceRow
                    required property int index
                    readonly property var entry: root.snapshot.sources[index]
                    width: panelColumn.width
                    spacing: Style.space(3)

                    Ui.Button {
                        width: parent.width
                        text: sourceRow.entry.name
                        iconText: sourceRow.entry.selected ? "✓" : "○"
                        selected: sourceRow.entry.selected === true
                        leftAlign: true
                        focusable: true
                        enabled: !actionProcess.running
                        fontSize: Style.font.bodySmall
                        onClicked: root.invoke("source", sourceRow.entry.id)
                    }

                    Text {
                        width: parent.width
                        leftPadding: Style.space(12)
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.family: Style.font.family
                        font.pixelSize: Style.font.caption
                        color: sourceRow.entry.new_available ? Color.urgent : Color.foreground
                        text: {
                            var entry = sourceRow.entry
                            var when = entry.episode.published_local || ""
                            if (entry.error) return "Bron tijdelijk niet bereikbaar"
                            if (entry.new_available) return "● Nieuw journaal" + (when ? " · " + when : "")
                            if (when) return "Laatste journaal · " + when
                            return "Wordt gecontroleerd…"
                        }
                    }
                }
            }

            Ui.PanelSeparator { width: parent.width }

            Ui.PanelSectionHeader { text: "Afspelen op" }

            Repeater {
                model: (root.snapshot.outputs || []).length

                Ui.Button {
                    required property int index
                    readonly property var entry: root.snapshot.outputs[index]
                    width: panelColumn.width
                    text: entry.name
                    iconText: entry.selected ? "✓" : "○"
                    selected: entry.selected === true
                    leftAlign: true
                    focusable: true
                    enabled: !actionProcess.running
                    fontSize: Style.font.bodySmall
                    onClicked: root.invoke("output", entry.id)
                }
            }

            Ui.PanelSeparator { width: parent.width }

            Ui.BorderSurface {
                id: alarmToggle
                readonly property bool checked: root.alarmEnabled
                readonly property bool hovered: alarmToggleMouse.containsMouse

                function toggle() { root.invoke("alarm", checked ? "off" : "on") }

                width: parent.width
                implicitHeight: Math.max(54, alarmToggleContent.implicitHeight + Style.spacing.huge)
                radius: Style.cornerRadius
                color: Style.controlFill(activeFocus, hovered, Color.foreground, Color.accent)
                borderSpec: Border.controlSpec(activeFocus ? "focus" : (hovered ? "hover-cursor" : "normal"), Color.foreground, Color.accent)
                enabled: !actionProcess.running
                opacity: enabled || root.pendingAlarmEnabled !== null ? 1 : 0.45
                activeFocusOnTab: true
                Keys.onReturnPressed: toggle()
                Keys.onEnterPressed: toggle()
                Keys.onSpacePressed: toggle()
                Accessible.role: Accessible.CheckBox
                Accessible.name: "Wekker"
                Accessible.description: checked ? "Aan, dagelijks om " + root.snapshot.alarm_time : "Uit"
                Accessible.checkable: true
                Accessible.checked: checked
                Accessible.onToggleAction: if (enabled) toggle()

                Behavior on color { ColorAnimation { duration: 100 } }

                Row {
                    id: alarmToggleContent
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: alarmToggle.borderLeft + Style.spacing.rowPaddingX
                    anchors.rightMargin: alarmToggle.borderRight + Style.spacing.rowPaddingX
                    spacing: Style.spacing.rowPaddingX

                    Column {
                        width: parent.width - alarmTrack.width - parent.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Style.spacing.xs

                        Text {
                            width: parent.width
                            text: "Wekker"
                            textFormat: Text.PlainText
                            color: Color.foreground
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                            font.bold: true
                        }

                        Text {
                            width: parent.width
                            text: (alarmToggle.checked ? "Aan · dagelijks om " + root.snapshot.alarm_time : "Uit")
                                + (root.pendingAlarmEnabled !== null ? " · opslaan…" : "")
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            color: Color.foreground
                            font.family: Style.font.family
                            font.pixelSize: Style.font.caption
                        }
                    }

                    // Keep the state visible even when the row has no hover or focus.
                    Rectangle {
                        id: alarmTrack
                        anchors.verticalCenter: parent.verticalCenter
                        height: Math.max(22, Math.round(Style.spacing.controlHeight * 0.55))
                        width: Math.round(height * 1.9)
                        radius: Style.cornerRadius > 0 ? height / 2 : 0
                        color: alarmToggle.checked ? Color.accent : Color.muted
                        border.width: 1
                        border.color: alarmToggle.checked ? Color.accent : Qt.darker(Color.foreground, 1.5)

                        Behavior on color { ColorAnimation { duration: 120 } }

                        Rectangle {
                            readonly property int inset: Math.max(1, Math.round((alarmTrack.height - height) / 2))
                            height: Math.max(6, Math.round(alarmTrack.height * 0.72))
                            width: height
                            x: alarmToggle.checked ? alarmTrack.width - width - inset : inset
                            anchors.verticalCenter: parent.verticalCenter
                            radius: Style.cornerRadius > 0 ? height / 2 : 0
                            color: alarmToggle.checked ? Color.background : Color.foreground

                            Behavior on x { NumberAnimation { duration: 120 } }
                            Behavior on color { ColorAnimation { duration: 120 } }
                        }
                    }
                }

                MouseArea {
                    id: alarmToggleMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: alarmToggle.toggle()
                }
            }

            Row {
                width: parent.width
                visible: root.alarmEnabled
                spacing: Style.space(10)

                Ui.TextField {
                    id: alarmTimeField
                    width: Style.space(110)
                    text: root.alarmDraft
                    placeholderText: "HH:MM"
                    maximumLength: 5
                    validator: RegularExpressionValidator { regularExpression: /(?:[01][0-9]|2[0-3]):[0-5][0-9]/ }
                    horizontalAlignment: TextInput.AlignHCenter
                    font.pixelSize: Style.font.bodySmall
                    enabled: !actionProcess.running
                    onTextEdited: { root.alarmDraft = text; root.alarmTimeDirty = true }
                    onAccepted: if (acceptableInput && root.alarmTimeDirty) root.invoke("alarm", text)
                    Accessible.name: "Wekkertijd in uren en minuten"
                }

                Ui.Button {
                    text: "Tijd opslaan"
                    height: alarmTimeField.height
                    width: parent.width - alarmTimeField.width - parent.spacing
                    fontSize: Style.font.bodySmall
                    horizontalPadding: Style.space(5)
                    focusable: true
                    bordered: true
                    enabled: !actionProcess.running && root.alarmTimeDirty && alarmTimeField.acceptableInput
                    opacity: enabled ? 1 : 0.45
                    onClicked: root.invoke("alarm", alarmTimeField.text)
                }
            }

            Text {
                width: parent.width
                visible: root.alarmEnabled
                text: (root.snapshot.alarm_next ? root.snapshot.alarm_next + " · lokale tijd\n" : "")
                    + "12 seconden zachte wekmelodie, een persoonlijke begroeting en daarna het nieuwste journaal. De computer moet aan en wakker zijn."
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Color.foreground
                font.family: Style.font.family
                font.pixelSize: Style.font.caption
            }

            Ui.PanelSeparator { width: parent.width }

            Row {
                width: parent.width
                spacing: Style.space(5)

                Ui.Button {
                    width: (parent.width - parent.spacing) / 2
                    text: "▶ Afspelen"
                    fontSize: Style.font.bodySmall
                    horizontalPadding: Style.space(5)
                    focusable: true
                    bordered: true
                    enabled: !actionProcess.running && !root.playbackActive
                    opacity: enabled ? 1 : 0.45
                    onClicked: root.invoke("play")
                }

                Ui.Button {
                    width: (parent.width - parent.spacing) / 2
                    text: "■ Stoppen"
                    fontSize: Style.font.bodySmall
                    horizontalPadding: Style.space(5)
                    focusable: true
                    bordered: true
                    enabled: !actionProcess.running
                    opacity: enabled ? 1 : 0.45
                    onClicked: root.invoke("stop")
                }
            }

            Text {
                width: parent.width
                textFormat: Text.PlainText
                text: root.snapshot.state === "loading" ? "Journaal wordt geladen…"
                    : root.snapshot.state === "alarm" ? root.snapshot.message || "Wekker · daarna het nieuwste journaal"
                    : root.snapshot.state === "playing" ? "Speelt op " + root.snapshot.output_name
                    : "Kies een bron en audio-uitgang en klik op Afspelen. Wisselen stopt het huidige journaal."
                wrapMode: Text.Wrap
                color: Color.foreground
                font.family: Style.font.family
                font.pixelSize: Style.font.caption
            }

            Text {
                width: parent.width
                visible: text.length > 0
                text: root.actionError || (root.snapshot.state === "error" ? root.snapshot.message || "" : "")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Color.urgent
                font.family: Style.font.family
                font.pixelSize: Style.font.caption
            }

        }
    }
}
