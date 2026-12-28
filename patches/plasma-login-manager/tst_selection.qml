// Run Login.qml with two real Qt views sharing one selection, without PAM or KWin.
import QtQuick
import QtTest

Item {
    width: 640
    height: 480

    QtObject {
        id: shared
        property int userListIndex: 1
        property string userListPassword
        property string userPromptPassword
        property string userPromptUsername
        property string lastLoggedInUser
        property bool showPassword
        signal loginFailed()
    }
    Item { id: mainStack }
    Item { id: footer }

    Shortcut {
        id: altR
        property int hits: 0
        sequence: "Alt+R"
        onActivated: hits++
    }

    Component {
        id: view
        Login {
            id: userListComponent
            width: 300
            height: 300
            loginScreenUiVisible: true
            onLoginRequest: (username, password) => submitted = username
        }
    }

    TestCase {
        name: "Selection"
        when: windowShown
        property var panel
        property var external

        function init() {
            mainStack.enabled = footer.enabled = true;
            shared.userListIndex = 1;
            shared.userListPassword = "";
            panel = createTemporaryObject(view, parent);
            external = createTemporaryObject(view, parent);
            shared.userListIndex = 1;
            tryCompare(panel.userList, "currentIndex", 1);
            tryCompare(external.userList, "currentIndex", 1);
        }

        // Option is Alt on a Mac: Alt+letter must not reach a button's shortcut.
        function test_altLetterIsTyped() {
            altR.hits = 0;
            panel.mainPasswordBox.forceActiveFocus();
            keyClick("r", Qt.AltModifier);
            compare(altR.hits, 0);
            compare(panel.mainPasswordBox.text, "r");
        }

        function test_transientDeselect() {
            external.focusFirstVisibleFormControl();
            tryCompare(external.mainPasswordBox, "activeFocus", true);
            external.userList.currentIndex = -1;
            compare(shared.userListIndex, 1);
            compare(panel.userList.currentIndex, 1);
            tryCompare(external.userList, "currentIndex", 1);
            tryCompare(external.mainPasswordBox, "activeFocus", true);
            keyClick(Qt.Key_X);
            compare(panel.mainPasswordBox.text, "x");
        }

        function test_outOfRange() {
            external.userList.currentIndex = external.userList.count;
            compare(shared.userListIndex, 1);
            tryCompare(external.userList, "currentIndex", 1);
        }

        function test_noEmptyLogin() {
            panel.userList.currentIndex = -1;
            panel.startLogin();
            verify(mainStack.enabled && footer.enabled);
            compare(panel.submitted, undefined);
            tryCompare(panel.userList, "currentIndex", 1);
            panel.startLogin();
            compare(panel.submitted, "second");
        }

        function test_selectionWhileRestoring() {
            external.userList.currentIndex = -1;
            panel.userList.currentIndex = 0;
            wait(0);
            compare(external.userList.currentIndex, 0);
            verify(!external.mainPasswordBox.visible);
            external.startLogin();
            compare(external.submitted, "first");
        }

        function test_manualPrompt() {
            panel.showUsernamePrompt = true;
            panel.userList.currentIndex = -1;
            shared.userPromptUsername = "manual";
            panel.startLogin();
            compare(panel.submitted, "manual");
            compare(shared.userListIndex, 1);
        }
    }
}
