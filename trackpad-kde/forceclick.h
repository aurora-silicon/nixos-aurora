// SPDX-License-Identifier: GPL-2.0-only
#pragma once

#include <QJsonDocument>
#include <QProcess>
#include <QString>
#include <QVariantMap>

// Keep slow sysfs probes, session bus calls and authorization off the GUI thread.
class ForceClick : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString device READ device WRITE setDevice NOTIFY changed)
    Q_PROPERTY(QVariantMap settings READ settings NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool readOnly READ readOnly NOTIFY changed)

public:
    explicit ForceClick(QObject *parent = nullptr)
        : QObject(parent)
    {
        connect(&m_process, &QProcess::finished, this, [this](int code, QProcess::ExitStatus status) {
            finish(status == QProcess::NormalExit && code == 0);
        });
        connect(&m_process, &QProcess::errorOccurred, this, [this](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart) {
                finish(false);
            }
        });
    }

    QString device() const { return m_device; }
    QVariantMap settings() const { return m_settings; }
    bool busy() const { return m_busy; }
    bool readOnly() const { return m_readOnly; }

    void setDevice(const QString &name)
    {
        if (name != m_device) {
            m_device = name;
            m_settings.clear();
            m_readOnly = false;
            refresh();
            Q_EMIT changed();
        }
    }

    Q_INVOKABLE void refresh()
    {
        if (!m_busy && !m_device.isEmpty()) {
            start({m_device});
        }
    }

    Q_INVOKABLE void apply(const QString &setting, const QString &value)
    {
        if (!m_busy && m_settings.contains(setting) && (!m_readOnly || setting == QStringLiteral("force"))) {
            start({m_device, setting, value});
        }
    }

Q_SIGNALS:
    void changed();

private:
    void start(const QStringList &args)
    {
        m_busy = true;
        // Keep the substituted Nix store path in UTF-8 (.rodata) so Nix's
        // reference scanner retains aurora-trackpad-desktop in the closure
        // (QStringLiteral encodes UTF-16, hiding the store path from Nix).
        m_process.start(QString::fromUtf8("@desktop@"), args);
        Q_EMIT changed();
    }

    void finish(bool success)
    {
        const auto data = m_process.readAllStandardOutput();
        m_busy = false;
        if (m_process.arguments().first() == m_device) {
            m_settings = success ? QJsonDocument::fromJson(data).toVariant().toMap() : QVariantMap{};
            if (m_settings.value(QStringLiteral("error")).toString() == QStringLiteral("permission")) {
                m_readOnly = true;
            }
        } else {
            // A hotplug or device selection superseded this result.
            refresh();
        }
        Q_EMIT changed();
    }

    QString m_device;
    QVariantMap m_settings;
    QProcess m_process;
    bool m_busy = false;
    bool m_readOnly = false;
};
