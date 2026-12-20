import QtQuick

FocusScope {
    property bool showUserList: true
    property alias userList: users
    property var submitted
    signal userSelected()
    function i18nd(domain, text) { return text; }
    function i18n(text) { return text; }

    ListView {
        id: users
        width: 300
        height: 100
        model: ["first", "second"]
        readonly property string selectedUser: currentItem ? currentItem.userName : ""
        delegate: Item {
            required property int index
            required property string modelData
            width: 100
            height: 50
            property string userName: modelData
            property bool needsPassword: index !== 0
        }
    }
}
