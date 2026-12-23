#!/bin/sh
# Keep the greeter logic and Qt controls, substitute the desktop services.
set -eu
# Every button at the bottom has its letter shortcut off (0002), new ones too.
qml=src/frontend/greeter/qml/Main.qml
[ "$(grep -c 'ActionButton {' "$qml")" -eq "$(grep -c 'Kirigami.MnemonicData.enabled: false' "$qml")" ]
# Nothing restarts or shuts down without the question (0003).
[ "$(grep -cE 'request(Reboot|Shutdown)\(' "$qml")" -eq "$(grep -cE 'confirmation\.ask\(.*request(Reboot|Shutdown)\(' "$qml")" ]
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$1" "$work/SessionManagementScreen.qml"
cp "$2" "$work/tst_selection.qml"
sed -e '/^import org.kde/d' \
    -e 's/PlasmaLogin\.\(Authenticator\|StateConfig\|GreeterState\)/shared/g' \
    -e 's/PlasmaComponents3\./QQC2./g' \
    -e 's/PlasmaExtras.PasswordField {/QQC2.TextField { property bool showPassword: false/' \
    -e 's/Kirigami.Theme.defaultFont.pointSize/12/g; s/Kirigami.Units.smallSpacing/4/g' \
    -e 's/SessionButton {/Item {/' \
    src/frontend/greeter/qml/Login.qml > "$work/Login.qml"
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software "$3" -input "$work"
