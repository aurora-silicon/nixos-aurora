// SPDX-License-Identifier: GPL-2.0-only
import QtQuick
import QtTest
import org.kde.kirigami as Kirigami
import ".."

Item {
    width: 700
    height: 500

    QtObject {
        id: bridge
        property var settings: ({})
        property bool busy: false
        property bool readOnly: false
        property string request: ""
        function apply(name, value) { request = name + "=" + value }
        function refresh() {}
    }

    Kirigami.Form {
        anchors.fill: parent
        ForceTouch {
            id: page
            controller: bridge
            onShortcutsRequested: bridge.request = "shortcuts"
        }
    }

    TestCase {
        name: "ForceTouch"
        when: windowShown
        function init() {
            bridge.settings = {level: "medium", silent: "N", keycode: 358, force: "disabled"}
            bridge.readOnly = false
            bridge.busy = false
            bridge.request = ""
        }
        function test_capabilities() {
            verify(page.visible)
            bridge.settings = {level: "light"}
            verify(!findChild(page, "silentClick").visible)
            verify(!findChild(page, "forceClick").visible)
            bridge.settings = {}
            verify(!page.visible)
            compare(bridge.request, "")
        }
        function test_apply() {
            const combo = findChild(page, "clickLevel")
            compare(combo.currentIndex, 1)
            combo.activated(2)
            compare(bridge.request, "level=firm")
            compare(combo.currentIndex, 1)
            bridge.settings = {level: "firm", silent: "N"}
            compare(combo.currentIndex, 2)
            const check = findChild(page, "silentClick")
            check.click()
            compare(bridge.request, "silent=Y")
            verify(!check.checked)
        }
        function test_denied() {
            bridge.readOnly = true
            verify(!findChild(page, "clickLevel").enabled)
            verify(!findChild(page, "silentClick").enabled)
            const force = findChild(page, "forceClick")
            verify(force.enabled)
            force.activated(1)
            compare(bridge.request, "force=overview")
            bridge.settings = {level: "medium", keycode: 358, force: "custom"}
            verify(!force.enabled)
            findChild(page, "shortcuts").click()
            compare(bridge.request, "shortcuts")
        }
    }
}
