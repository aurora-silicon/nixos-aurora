#!/bin/sh
# Keep the greeter logic and Qt controls, substitute the desktop services.
set -eu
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
