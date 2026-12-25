#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QFile>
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
#include <QSystemTrayIcon>
#include <QTimer>
#include <QUuid>

class Bridge : public QObject {
    Q_OBJECT
    QProcess engine;
    QTimer watchdog;
    QHash<int, QString> pending;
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
        for (const auto &tag : abandoned)
            emit reply(tag, {}, message);
        if (abandoned.isEmpty())
            emit reply("error", {}, message);
    }
    QSettings preferences{QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) +
                              "/agent-routes/appearance.ini",
                          QSettings::IniFormat};

  public:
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
                if (tag == "activity" && msg["value"].isArray()) {
                    int running = 0, waiting = 0;
                    for (const auto r : msg["value"].toArray())
                        for (auto w : r.toObject()["workers"].toArray()) {
                            const auto s = w.toObject()["state"].toString();
                            running += s == "running";
                            waiting += s == "queued";
                        }
                    badge(running, waiting);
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
                emit reply(tag, {}, "Engine disconnected");
                return;
            }
            startEngine();
            request("load", {});
            request("hosts", {});
        }
        if (tag == "activity" && pending.values().contains(tag))
            return;
        data["id"] = ++serial;
        data["version"] = 2;
        if (!data.contains("action"))
            data["action"] = tag;
        if (pending.isEmpty())
            watchdog.start();
        pending[serial] = tag;
        engine.write(QJsonDocument::fromVariant(data).toJson(QJsonDocument::Compact) + '\n');
    }
    Q_INVOKABLE QString uid() const { return QUuid::createUuid().toString(QUuid::Id128); }
    Q_INVOKABLE QString preference(const QString &key) const {
        return preferences.value(key).toString();
    }
    Q_INVOKABLE void put(const QString &key, const QString &value) {
        preferences.setValue(key, value);
    }
    Q_INVOKABLE void copy(const QString &value) { QApplication::clipboard()->setText(value); }
    Q_INVOKABLE bool showTray(bool enabled) {
        tray.setVisible(enabled && QSystemTrayIcon::isSystemTrayAvailable());
        return tray.isVisible();
    }
  signals:
    void reply(QString tag, QVariant data, QString error);
};
int main(int argc, char **argv) {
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
    Bridge bridge(&app);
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
    bridge.menu.addAction("Quit", &app, &QApplication::quit);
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
    if (args.contains("--routes"))
        window->setProperty("page", 1);
    if (!args.contains("--tray"))
        show();
    else if (!QSystemTrayIcon::isSystemTrayAvailable())
        return 0;
    app.setQuitOnLastWindowClosed(false);
#ifdef AR_PANEL_TEST
    QTimer smoke;
    int tab = -1;
    QObject::connect(&smoke, &QTimer::timeout, &app, [&] {
        if (!window->property("loaded").toBool())
            return;
        if (!window->property("error").toString().isEmpty() &&
            window->property("error").toString() != "Saved" &&
            window->property("error").toString() != QString::fromUtf8("Сохранено")) {
            qWarning() << window->property("error");
            app.exit(3);
            return;
        }
        if (tab >= 0)
            window->grabWindow().save(QString("tab-%1.png").arg(tab));
        if (tab == 1 || tab == 2) {
            auto exercise = qml.evaluate(QStringLiteral(R"JS((    function exercise(window) {
        let pageItem=window.fixturePage
        let people=pageItem.draft?.participants||pageItem.draft?.graph?.nodes[0]?.participants||[]
        if(!window.loaded||people.length!==100||new Set(people.map(r=>r.id)).size!==100)return false
        let copy=people.slice()
        copy[50]=Object.assign({},copy[50],{name:"Changed"})
        copy.reverse()
        if(window.page===1)pageItem.change("participants",copy)
        else {
            let g=pageItem.draft.graph
            pageItem.change("graph",Object.assign({},g,{nodes:[Object.assign({},g.nodes[0],{participants:copy})]}))
        }
        pageItem.send(false)
        return true
    }
))JS"));
            auto result = exercise.call({qml.newQObject(window)});
            if (result.isError() || !result.toBool()) {
                app.exit(4);
                return;
            }
        }
        if (++tab == 5) {
            app.quit();
            return;
        }
        window->setProperty("page", tab);
    });
    smoke.start(400);
    QTimer::singleShot(10000, &app, [&] { app.exit(5); });
#endif
    return app.exec();
}
#include "main.moc"
