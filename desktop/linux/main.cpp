#include "folder_portal.hpp"
#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QFileSystemWatcher>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QMenu>
#include <QPainter>
#include <QProcess>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQmlError>
#include <QQuickWindow>
#include <QSettings>
#include <QStandardPaths>
#include <QStyle>
#include <QSystemTrayIcon>
#include <QTimer>
#include <QUrl>
#include <QUuid>
#ifdef AR_PANEL_TEST
#include "panel_test.hpp"
#endif

class Bridge : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool animations READ animations CONSTANT)
    QProcess engine;
    QTimer watchdog;
    QHash<int, QString> pending;
    bool activityAgain = false;
    QJsonValue previousArray;
    int lastRunning = -1, lastWaiting = -1;
    int serial = 0;
    void startEngine() {
        engine.start(qEnvironmentVariable("AGENT_ROUTES_BIN",
                                          QCoreApplication::applicationDirPath() + "/agent-routes"),
                     {"_panel"});
    }
    void disconnected(const QString &message) {
        watchdog.stop();
        const auto abandoned = pending.values();
        pending.clear();
        activityAgain = false;
        previousArray = {};
        for (const auto &tag : abandoned)
            emit reply(tag, {}, message);
        if (abandoned.isEmpty())
            emit reply("error", {}, message);
    }
    QSettings preferences{QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) +
                              "/agent-routes/appearance.ini",
                          QSettings::IniFormat};

  public:
    bool animations() const { return QApplication::style()->styleHint(QStyle::SH_Widget_Animate); }
    QSystemTrayIcon tray;
    QMenu menu;
    explicit Bridge(QObject *parent) : QObject(parent) {
        watchdog.setSingleShot(true);
        watchdog.setInterval(15000);
        connect(&watchdog, &QTimer::timeout, &engine, &QProcess::kill);
        connect(&engine, &QProcess::readyReadStandardOutput, this, [this] {
            while (engine.canReadLine()) {
                auto msg = QJsonDocument::fromJson(engine.readLine()).object();
                const int id = msg["id"].toInt();
                if (msg["version"].toInt() != 2 || !pending.contains(id)) {
                    engine.kill();
                    return;
                }
                const QString tag = pending.take(id);
                if (pending.isEmpty())
                    watchdog.stop();
                else
                    watchdog.start();
                if (tag == "activity") {
                    if (activityAgain) {
                        activityAgain = false;
                        request("activity", {});
                    }
                    const auto value = msg["value"];
                    if (value.isNull() && !msg.contains("error"))
                        continue;
                    if (value.isObject()) {
                        const auto update = value.toObject();
                        badge(update["running"].toInt(), update["queued"].toInt());
                    } else if (value.isArray()) {
                        // Older v2 engines ignore watch and send a full array.
                        if (previousArray == value)
                            continue;
                        previousArray = value;
                        int running = 0, queued = 0;
                        for (const auto row : value.toArray())
                            for (const auto worker : row.toObject()["workers"].toArray()) {
                                const auto state = worker.toObject()["state"].toString();
                                running += state == "running" || state == "cancelling";
                                queued += state == "queued";
                            }
                        badge(running, queued);
                    }
                }
                emit reply(tag, msg["value"].toVariant(), msg["error"].toString());
            }
        });
        connect(&engine, &QProcess::finished, this, [this] {
            disconnected("Engine disconnected");
        });
        connect(&engine, &QProcess::errorOccurred, this, [this](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart)
                disconnected("Engine unavailable");
        });
        startEngine();
        badge(0, 0);
        tray.setContextMenu(&menu);
    }
    ~Bridge() override {
        engine.disconnect(this);
        engine.closeWriteChannel();
        if (!engine.waitForFinished(700))
            engine.kill();
    }
    void badge(int n, int q) {
        if (n == lastRunning && q == lastWaiting)
            return;
        lastRunning = n;
        lastWaiting = q;
        QPixmap icon(64, 64);
        icon.fill(Qt::transparent);
        QPainter p(&icon);
        p.setRenderHint(QPainter::Antialiasing);
        p.setBrush(QColor("#075ec6"));
        p.setPen(Qt::NoPen);
        p.drawRoundedRect(2, 2, 60, 60, 18, 18);
        p.setPen(Qt::white);
        QFont f = p.font();
        f.setPixelSize(n > 99 ? 25 : 38);
        f.setBold(true);
        p.setFont(f);
        p.drawText(icon.rect(), Qt::AlignCenter, n ? QString::number(n) : (q ? "◷" : "⑂"));
        p.end();
        tray.setIcon(icon);
        tray.setToolTip(QString("Agent Routes · %1 / %2").arg(n).arg(q));
    }
    Q_INVOKABLE void request(const QString &tag, QVariantMap data) {
        // Reconnect on a read, never resend a write whose result was lost.
        if (engine.state() == QProcess::NotRunning) {
            if (tag != "activity") {
                emit reply(tag, {}, engine.error() == QProcess::FailedToStart
                                       ? "Engine unavailable" : "Engine disconnected");
                return;
            }
            startEngine();
            if (engine.state() == QProcess::NotRunning)
                return;
            request("load", {});
            if (engine.state() == QProcess::NotRunning)
                return;
            request("hosts", {});
            if (engine.state() == QProcess::NotRunning)
                return;
        }
        if (tag == "activity") {
            if (pending.values().contains(tag)) {
                // A commit can race a response that has already been produced.
                activityAgain = true;
                return;
            }
            if (!data.contains("watch"))
                data["watch"] = true;
        }
        data["id"] = ++serial;
        data["version"] = 2;
        if (!data.contains("action"))
            data["action"] = tag;
        if (pending.isEmpty())
            watchdog.start();
        pending[serial] = tag;
        const auto frame = QJsonDocument::fromVariant(data).toJson(QJsonDocument::Compact) + '\n';
        if (engine.write(frame) != frame.size()) {
            // A partial frame corrupts the pipe. Drop all pending requests without replay.
            if (engine.state() != QProcess::NotRunning)
                engine.kill();
            disconnected("Engine disconnected");
        }
    }
    Q_INVOKABLE QString uid() const { return QUuid::createUuid().toString(QUuid::Id128); }
    Q_INVOKABLE QString preference(const QString &key) const {
        return preferences.value(key).toString();
    }
    Q_INVOKABLE void put(const QString &key, const QString &value) {
        preferences.setValue(key, value);
    }
    Q_INVOKABLE void copy(const QString &value) { QApplication::clipboard()->setText(value); }
    Q_INVOKABLE QUrl folderUrl(const QString &path) const {
        return QUrl::fromLocalFile(QDir::isAbsolutePath(path) && QDir(path).exists()
                                       ? path : QDir::homePath());
    }
    Q_INVOKABLE QString localFolder(const QUrl &url) const {
        return url.isLocalFile() && url.host().isEmpty() ? url.toLocalFile() : QString();
    }
    Q_INVOKABLE bool showTray(bool enabled) {
        tray.setVisible(enabled && QSystemTrayIcon::isSystemTrayAvailable());
        return tray.isVisible();
    }
#ifdef AR_PANEL_TEST
    bool checkRecovery(const QByteArray &binary) {
        auto stopped = [&] { return engine.state() == QProcess::NotRunning; };
        if (!QTest::qWaitFor(stopped))
            return false;
        request("activity", {{"watch", false}});
        if (!QTest::qWaitFor(stopped) || !pending.isEmpty() || watchdog.isActive())
            return false;
        qputenv("AGENT_ROUTES_BIN", binary);
        request("activity", {{"watch", false}});
        const bool recovered = QTest::qWaitFor([&] {
            return engine.state() == QProcess::Running && pending.isEmpty() && !watchdog.isActive();
        });
        previousArray = {};
        return recovered;
    }
#endif
  signals:
    void reply(QString tag, QVariant data, QString error);
};
int main(int argc, char **argv) {
#ifdef AR_PANEL_TEST
    // The automatic fixture must never open a real desktop dialog.
    if (!qEnvironmentVariableIsSet("AR_PORTAL_TEST"))
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
#endif
    QApplication app(argc, argv);
    app.setApplicationName("Agent Routes");
    const auto args = app.arguments();
    auto root =
        QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) + "/agent-routes";
    QDir().mkpath(root);
    QLockFile lock(root + "/ui.lock");
    const QString signal = root + "/show-panel";
    if (!lock.tryLock(0)) {
        if (!args.contains("--tray")) {
            QFile f(signal);
            if (f.open(QIODevice::WriteOnly))
                f.write(args.contains("--routes") ? "1" : "0");
        }
        return 0;
    }
#ifdef AR_PANEL_TEST
    const auto binary = qgetenv("AGENT_ROUTES_BIN");
    qputenv("AGENT_ROUTES_BIN", "/does-not-exist/agent-routes");
#endif
    Bridge bridge(&app);
#ifdef AR_PANEL_TEST
    if (!bridge.checkRecovery(binary)) {
        qWarning() << "Failed start left stale panel requests";
        return 6;
    }
#endif
#ifdef AR_PANEL_TEST
    FixturePortal mockPortal;
    if (qEnvironmentVariableIsSet("AR_PORTAL_TEST") && !mockPortal.start())
        return 7;
    FolderPortal folderPortal(mockPortal.service);
#else
    FolderPortal folderPortal;
#endif
    QQmlApplicationEngine qml;
#ifdef AR_PANEL_TEST
    // Nix builds can disable the Qt warning categories. Always include QML
    // locations in test diagnostics, even if the top-level component fails.
    QObject::connect(&qml, &QQmlEngine::warnings, [](const QList<QQmlError> &warnings) {
        for (const auto &warning : warnings)
            fprintf(stderr, "%s\n", qPrintable(warning.toString()));
    });
#endif
    qml.rootContext()->setContextProperty("native", &bridge);
    qml.rootContext()->setContextProperty("folderPortal", &folderPortal);
    qml.load(QUrl("qrc:/Main.qml"));
    if (qml.rootObjects().isEmpty())
        return 1;
    auto window = qobject_cast<QQuickWindow *>(qml.rootObjects().first());
    auto show = [window] {
        window->showNormal();
        window->raise();
        window->requestActivate();
    };
    bridge.menu.addAction("Agent Routes", &app, show);
    auto quit = bridge.menu.addAction("Quit", &app, [window] {
        QMetaObject::invokeMethod(window, "requestQuit");
    });
    QObject::connect(&bridge.menu, &QMenu::aboutToShow, quit, [window, quit] {
        quit->setText(window->property("ru").toBool() ? QString::fromUtf8("Выйти") : "Quit");
    });
    QObject::connect(&bridge.tray, &QSystemTrayIcon::activated, &app, [&](auto why) {
        if (why == QSystemTrayIcon::Trigger)
            show();
    });
    QTimer poll;
    QObject::connect(&poll, &QTimer::timeout, &app, [&] {
        QFile f(signal);
        if (f.open(QIODevice::ReadOnly)) {
            window->setProperty("page", f.readAll().toInt());
            f.remove();
            show();
        }
    });
    poll.start(500);
    // SQLite commits normally touch the WAL, not the database itself.
    // The directory watch restores file watches after creation or rotation.
    QFileSystemWatcher changes;
    QTimer activity, coalesce, settle;
    const auto historyDir = QStandardPaths::writableLocation(QStandardPaths::GenericStateLocation)
                            + "/agent-routes/v2";
    const auto db = historyDir + "/history.sqlite3";
    const auto wal = db + "-wal";
    auto watchHistory = [&] {
        if (changes.directories().isEmpty() && QDir(historyDir).exists())
            changes.addPath(historyDir);
        const auto files = changes.files();
        for (const auto &path : {db, wal})
            if (!files.contains(path) && QFile::exists(path))
                changes.addPath(path);
    };
    auto refresh = [&] {
        watchHistory();
        if (window->isVisible() || bridge.tray.isVisible())
            bridge.request("activity", {});
    };
    coalesce.setSingleShot(true);
    coalesce.setInterval(16);
    // A write notification may precede the commit becoming visible to
    // readers. Check the version once more after a burst of WAL writes.
    settle.setSingleShot(true);
    settle.setInterval(120);
    auto changed = [&] {
        if (!coalesce.isActive())
            coalesce.start();
        settle.start();
    };
    QObject::connect(&changes, &QFileSystemWatcher::fileChanged, &coalesce, changed);
    QObject::connect(&changes, &QFileSystemWatcher::directoryChanged, &coalesce, changed);
    QObject::connect(&coalesce, &QTimer::timeout, &activity, refresh);
    QObject::connect(&settle, &QTimer::timeout, &activity, refresh);
    QObject::connect(&bridge, &Bridge::reply, &activity, [&](const QString &tag) {
        if (tag == "activity") watchHistory();
    });
    // Also reconcile abandoned jobs and recover from missed notifications.
    QObject::connect(&activity, &QTimer::timeout, &activity, refresh);
    QObject::connect(window, &QWindow::activeChanged, &activity, [&, refresh] {
        if (window->isActive()) refresh();
    });
    watchHistory();
    activity.start(1000);
    if (args.contains("--routes"))
        window->setProperty("page", 1);
    if (!args.contains("--tray"))
        show();
#ifndef AR_PANEL_TEST
    else if (!QSystemTrayIcon::isSystemTrayAvailable())
        return 0;
#endif
    app.setQuitOnLastWindowClosed(false);
#ifdef AR_PANEL_TEST
    if (qEnvironmentVariableIsSet("AR_COMPACT"))
        window->resize(window->minimumSize());
    QTimer smoke;
    smoke.setSingleShot(true);
    smoke.setInterval(650);
    int tab = -1;
    QObject::connect(&smoke, &QTimer::timeout, &app, [&] {
        if (!window->property("loaded").toBool()) {
            smoke.start();
            return;
        }
        if (!window->property("error").toString().isEmpty() &&
            window->property("error").toString() != "Saved" &&
            window->property("error").toString() != QString::fromUtf8("Сохранено")) {
            qWarning() << window->property("error");
            app.exit(3);
            return;
        }
        if (tab == 6) {
            if (qml.newQObject(window).property("cfg").property("timeout_minutes").toInt() == 17)
                app.exit(exercisePanel(qml, window, tab) ? 0 : 4);
            else
                smoke.start();
            return;
        }
        if (tab >= 0) {
            window->setProperty("error", "");
            window->grabWindow().save(QString("tab-%1.png").arg(tab));
        }
        if (tab >= 0 && !exercisePanel(qml, window, tab)) {
            app.exit(4);
            return;
        }
        // A test may spin the event loop while waiting for the engine. Let
        // the next section settle for its own full interval before capture.
        smoke.start();
        if (++tab == 6)
            return;
        if (tab > 0) {
            auto *button = visibleItem(window->contentItem(), QString("tab-%1").arg(tab));
            if (!button) { app.exit(4); return; }
            QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier,
                              button->mapToScene(button->boundingRect().center()).toPoint());
            if (window->property("page").toInt() != tab) app.exit(4);
        }
    });
    smoke.start();
    QTimer::singleShot(20000, &app, [&] { app.exit(5); });
#endif
    return app.exec();
}
#include "main.moc"
