// SPDX-License-Identifier: GPL-2.0-only
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

Kirigami.FormGroup {
    id: group

    signal shortcutsRequested()
    required property QtObject controller
    readonly property var settings: controller.settings
    visible: !!settings.level
    enabled: !controller.busy
    property Connections activation: Connections {
        target: Qt.application
        function onStateChanged() {
            if (Qt.application.state === Qt.ApplicationActive) {
                group.controller.refresh()
            }
        }
    }

    Kirigami.FormEntry {
        subtitle: group.settings.silent === undefined
            ? qsTr("Click Level applies immediately for all users.")
            : qsTr("Click Level and Silent Click apply immediately for all users.")
        contentItem: QQC2.ComboBox {
            objectName: "clickLevel"
            Kirigami.FormData.label: qsTr("Click Level:")
            enabled: !group.controller.readOnly
            readonly property var levels: ["light", "medium", "firm"]
            model: [qsTr("Light"), qsTr("Medium"), qsTr("Firm")]
            currentIndex: levels.indexOf(group.settings.level)
            onActivated: index => {
                group.controller.apply("level", levels[index])
                currentIndex = Qt.binding(() => levels.indexOf(group.settings.level))
            }
        }
    }

    Kirigami.FormEntry {
        visible: group.settings.silent !== undefined
        contentItem: QQC2.CheckBox {
            objectName: "silentClick"
            text: qsTr("Silent Click")
            enabled: !group.controller.readOnly
            checked: group.settings.silent === "Y"
            onToggled: {
                group.controller.apply("silent", checked ? "Y" : "N")
                checked = Qt.binding(() => group.settings.silent === "Y")
            }
        }
    }

    Kirigami.FormEntry {
        visible: !!group.settings.keycode
        subtitle: group.settings.force
            ? qsTr("For another action, assign %1 in Shortcuts. This also affects keyboards with the same key.").arg(group.settings.keycode === 358 ? qsTr("Info") : "F13")
            : qsTr("Assign keycode %1 in System Settings → Shortcuts.").arg(group.settings.keycode)
        trailingItems: QQC2.Button {
            objectName: "shortcuts"
            text: qsTr("Shortcuts…")
            onClicked: group.shortcutsRequested()
        }
        contentItem: QQC2.ComboBox {
            objectName: "forceClick"
            Kirigami.FormData.label: qsTr("Force Click:")
            readonly property bool custom: group.settings.force === "custom" || !group.settings.force
            enabled: !custom
            model: custom ? [qsTr("Managed in Shortcuts")] : [qsTr("Disabled"), qsTr("Overview")]
            currentIndex: group.settings.force === "overview" ? 1 : 0
            onActivated: index => {
                group.controller.apply("force", index ? "overview" : "disabled")
                currentIndex = Qt.binding(() => group.settings.force === "overview" ? 1 : 0)
            }
        }
    }

    Kirigami.FormEntry {
        visible: group.controller.readOnly || !!group.settings.error
        contentItem: QQC2.Label {
            wrapMode: Text.Wrap
            text: group.controller.readOnly
                ? qsTr("Permission denied. Click preferences are read-only.")
                : group.settings.error === "shortcut"
                    ? qsTr("Could not access the Overview shortcut. Check System Settings → Shortcuts.")
                    : qsTr("Could not save the click preference. The current value is shown.")
        }
    }
}
