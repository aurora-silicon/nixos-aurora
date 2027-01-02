// Run the actual Workspace configuration loop with one connected panel.
// Qt delivers activation and timers. Only the desktop and modeset are stubbed.
#include <QtCore>
#include <QtDBus>
#include <algorithm>
#include <expected>
#include <cstdio>

class Session : public QObject
{
    Q_OBJECT
public:
    bool active = false;
    bool isActive() const { return active; }
    void activate(bool value) { active = value; Q_EMIT activeChanged(value); }
Q_SIGNALS:
    void activeChanged(bool);
    void deviceResumed(dev_t);
};
#include "session.moc"

struct BackendOutput {
    bool enabled = false;
    bool isEnabled() const { return enabled; }
    bool isInternal() const { return true; }
    int *brightnessDevice() const { return nullptr; }
    void unsetBrightnessDevice() {}
};
struct Config {
    Config *changeSet(BackendOutput *) { return this; }
    bool enabled = false;
};
struct OutputConfigurationStore {
    enum class ConfigType { Generated };
    auto queryConfig(const QList<BackendOutput *> &, bool, bool, bool) {
        return std::optional(std::pair(Config{}, ConfigType::Generated));
    }
};
enum class OutputErrorCode { NotActive, NoPermission, Other };
struct OutputError {
    OutputErrorCode code;
    QString message;
};
Q_LOGGING_CATEGORY(KWIN_CORE, "kwin.test")

struct Workspace : QObject {
    Session seat;
    BackendOutput panel;
    OutputConfigurationStore store;
    OutputConfigurationStore *m_outputConfigStore = &store;
    Workspace *m_lidSwitchTracker = this, *m_orientationSensor = this;
    Workspace *kwinApp() { return this; }
    Workspace *outputBackend() { return this; }
    Workspace *tabletModeManager() { return this; }
    Workspace *waylandServer() { return this; }
    Workspace *externalBrightness() { return this; }
    QList<int *> devices() { return {}; }
    Session *session() { return &seat; }
    bool isLidClosed() { return false; }
    bool reading() { return false; }
    bool effectiveTabletMode() { return false; }
    bool supportsGlobalShortcuts() { return false; }
    void updateOutputOrder() {}
    void slotOutputBackendOutputsQueried() { updateOutputConfiguration(); }
    bool connected = true;
    QList<BackendOutput *> outputs() { return connected ? QList{&panel} : QList<BackendOutput *>{}; }

    int attempts = 0;
    int denied = 2;
    OutputErrorCode error = OutputErrorCode::NoPermission;
    std::expected<void, OutputError> applyOutputConfiguration(Config &) {
        if (++attempts <= denied) {
            return std::unexpected(OutputError{error, QStringLiteral("fixture")});
        }
        panel.enabled = true;
        return {};
    }
    #include "members.inc"
    void start() {
        #include "init.inc"
    }
};
#include "configure.inc"

// Drain a zero-interval single shot without guessing a wall clock interval.
static void dispatch() {
    QCoreApplication::processEvents();
    QCoreApplication::processEvents();
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QLoggingCategory::setFilterRules(QStringLiteral("kwin.test.critical=false"));
    Workspace vt, enabled, badMode, gone, paused, recovered, reverse, blocked, coalesced;
    enabled.panel.enabled = true;
    badMode.error = OutputErrorCode::Other;
    reverse.denied = 1;
    blocked.denied = 100;
    vt.denied = 3;
    for (auto w : {&vt, &enabled, &badMode, &gone, &paused, &recovered, &reverse, &blocked, &coalesced}) {
        w->start();
    }
    vt.slotOutputBackendOutputsQueried(); // second refusal on the inactive VT
    Q_EMIT reverse.seat.deviceResumed(1);
    dispatch();
    if (vt.attempts != 2 || reverse.attempts != 1) return 2;
    for (auto w : {&vt, &enabled, &badMode, &gone, &paused, &recovered, &reverse, &blocked, &coalesced}) {
        w->seat.activate(true);
    }
    Q_EMIT coalesced.seat.deviceResumed(1);
    gone.connected = false;
    paused.seat.activate(false);
    recovered.panel.enabled = true; // another configuration won the race
    dispatch();
    std::printf("background=2 after activation=%d enabled=%d\n", vt.attempts, vt.panel.enabled);
    Q_EMIT vt.seat.deviceResumed(1);
    dispatch();
    std::printf("after resume=%d enabled=%d\n", vt.attempts, vt.panel.enabled);
    if (vt.attempts != 4 || !vt.panel.enabled) return 1;
    if (reverse.attempts != 2 || !reverse.panel.enabled) return 3;
    for (auto w : {&enabled, &badMode, &gone, &paused, &recovered}) {
        if (w->attempts != 1) return 4;
    }
    if (coalesced.attempts != 2 || coalesced.m_outputRetryTimer.isActive()) return 5;
    vt.seat.activate(false);
    vt.seat.activate(true);
    Q_EMIT vt.seat.deviceResumed(1);
    dispatch();
    if (vt.attempts != 4 || blocked.attempts != 2 || blocked.m_outputRetryTimer.isActive()) return 6;
    // A backend query can fail synchronously during activation, before
    // the workspace processes the queued activation notification.
    Workspace concurrent;
    concurrent.denied = 3;
    concurrent.start();
    concurrent.slotOutputBackendOutputsQueried();
    concurrent.seat.activate(true);
    concurrent.slotOutputBackendOutputsQueried();
    if (concurrent.attempts != 3 || concurrent.panel.enabled) return 7;
    dispatch();
    if (concurrent.attempts != 4 || !concurrent.panel.enabled) return 8;
    std::puts("Concurrent backend query passed");
    std::puts("Both event orders, coalescing, cancellation, permanent refusal and success passed");
}
