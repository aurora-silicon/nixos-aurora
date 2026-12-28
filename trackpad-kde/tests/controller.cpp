// SPDX-License-Identifier: GPL-2.0-only
#include "forceclick.h"
#include <QCoreApplication>
#include <QTest>
#include <qqml.h>

class TestController : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void switchingPads()
    {
        ForceClick c;
        c.setDevice("event7");
        QVERIFY(c.busy());
        c.setDevice("event8");
        QTRY_VERIFY(!c.busy());
        QVERIFY(c.settings().isEmpty());
        c.setDevice("event7");
        QTRY_VERIFY(!c.busy());
        QCOMPARE(c.settings().value("level").toString(), "medium");
        c.apply("level", "light");
        QTRY_VERIFY(!c.busy());
        QVERIFY(c.readOnly());
        QCOMPARE(c.settings().value("level").toString(), "medium");
        c.apply("level", "firm");
        QVERIFY(!c.busy());
        c.apply("force", "overview");
        QTRY_VERIFY(!c.busy());
        QCOMPARE(c.settings().value("force").toString(), "overview");
        QVERIFY(c.readOnly());
        c.setDevice({});
        QVERIFY(!c.busy());
        QVERIFY(c.settings().isEmpty());
    }

    void registerType()
    {
        QVERIFY(qmlRegisterType<ForceClick>("org.kde.plasma.private.kcm_touchpad", 1, 0, "ForceClick") >= 0);
    }
};
QTEST_GUILESS_MAIN(TestController)
#include "controller.moc"
