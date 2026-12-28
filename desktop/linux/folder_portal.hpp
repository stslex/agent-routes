#pragma once

#include <QGuiApplication>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QDir>
#include <QFile>
#include <QPointer>
#include <QUrl>
#include <QUuid>
#include <QWindow>

#if __has_include(<QtGui/private/qdesktopunixservices_p.h>)
#include <QtGui/private/qdesktopunixservices_p.h>
#include <QtGui/private/qguiapplication_p.h>
#include <qpa/qplatformintegration.h>
#endif

// Ask the desktop only on a click. A slow or absent portal must not hold up
// panel/tray startup, and cancelling a native picker must not open another.
class FolderPortal : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool active READ active NOTIFY activeChanged)
    const QString service;
    const QString path = "/org/freedesktop/portal/desktop";
    const QString request = "org.freedesktop.portal.Request";
    const QString chooser = "org.freedesktop.portal.FileChooser";
    QString handle;
    QDBusServiceWatcher watcher;

    static QString parentId(QWindow *window) {
        if (QGuiApplication::platformName() == "xcb")
            return "x11:" + QString::number(window->winId(), 16);
#if __has_include(<QtGui/private/qdesktopunixservices_p.h>)
        // Qt exports the Wayland parent handle through its platform service.
        auto *platform = QGuiApplicationPrivate::platformIntegration();
        if (auto *unixServices = dynamic_cast<QDesktopUnixServices *>(platform->services()))
            return unixServices->portalWindowIdentifier(window);
#endif
        return {};
    }
    void closeRequest(const QString &id) {
        auto call = QDBusMessage::createMethodCall(service, id, request, "Close");
        call.setAutoStartService(false);
        QDBusConnection::sessionBus().send(call);
    }
    void unsubscribe() {
        QDBusConnection::sessionBus().disconnect(service, handle, request, "Response", this,
                                                SLOT(response(uint,QVariantMap,QDBusMessage)));
    }
    bool subscribe() {
        return QDBusConnection::sessionBus().connect(service, handle, request, "Response", this,
                                                    SLOT(response(uint,QVariantMap,QDBusMessage)));
    }
    void finish(bool fallback, const QUrl &folder = {}) {
        if (!active()) return;
        watcher.removeWatchedService(service);
        unsubscribe();
        handle.clear();
        emit activeChanged();
        emit finished(fallback, folder);
    }
    void choose(const QDBusMessage &call) {
        // Subscribe first so an immediate response cannot be lost.
        if (!subscribe()) return finish(true);
        auto *pending = new QDBusPendingCallWatcher(QDBusConnection::sessionBus().asyncCall(call), this);
        connect(pending, &QDBusPendingCallWatcher::finished, this, [this, id = handle](QDBusPendingCallWatcher *reply) {
            reply->deleteLater();
            const QDBusPendingReply<QDBusObjectPath> result = *reply;
            if (id != handle) {
                if (!result.isError() && result.value().path() != id)
                    closeRequest(result.value().path());
                return;
            }
            if (result.isError()) {
                closeRequest(id);
                return finish(true);
            }
            // Older implementations can return a different request handle.
            if (result.value().path() != id) {
                unsubscribe();
                handle = result.value().path();
                if (!subscribe()) {
                    closeRequest(handle);
                    finish(true);
                }
            }
        });
    }

  private slots:
    void response(uint code, const QVariantMap &data, const QDBusMessage &message) {
        if (message.path() != handle) return;
        const auto urls = data.value("uris").toStringList();
        const QUrl url = QUrl::fromEncoded(urls.value(0).toUtf8());
        if (code == 1) return finish(false);
        if (code || urls.size() != 1 || !url.isLocalFile() || !url.host().isEmpty() ||
            !QDir::isAbsolutePath(url.toLocalFile()) || !QDir(url.toLocalFile()).exists())
            return finish(true);
        finish(false, url);
    }

  public:
    explicit FolderPortal(const QString &name = "org.freedesktop.portal.Desktop") : service(name) {
        connect(&watcher, &QDBusServiceWatcher::serviceUnregistered, this, [this] { finish(true); });
    }
    bool active() const { return !handle.isEmpty(); }
    Q_INVOKABLE void cancel() {
        if (!active()) return;
        closeRequest(handle);
        finish(false);
    }
    Q_INVOKABLE bool open(QWindow *window, const QUrl &folder, const QString &title, const QString &accept) {
        if (active()) return true;
        if (!window || QCoreApplication::testAttribute(Qt::AA_DontUseNativeDialogs)
            || qEnvironmentVariableIsSet("QT_QPA_PLATFORMTHEME"))
            return false;
        auto bus = QDBusConnection::sessionBus();
        if (!bus.isConnected()) return false;
        const auto token = "agent_routes_" + QUuid::createUuid().toString(QUuid::Id128);
        const auto id = path + "/request/" + bus.baseService().mid(1).replace('.', '_') + "/" + token;
        watcher.setConnection(bus);
        watcher.addWatchedService(service);
        handle = id;
        emit activeChanged();
        // Only FileChooser v3 and newer support directory selection. Bound
        // the capability check, never the time the user spends navigating.
        auto query = QDBusMessage::createMethodCall(service, path, "org.freedesktop.DBus.Properties", "Get");
        query << chooser << QStringLiteral("version");
        auto *pending = new QDBusPendingCallWatcher(bus.asyncCall(query, 2000), this);
        connect(pending, &QDBusPendingCallWatcher::finished, this,
                [this, id, token, folder, title, accept, parent = QPointer<QWindow>(window)](QDBusPendingCallWatcher *reply) {
            reply->deleteLater();
            if (id != handle) return;
            const QDBusPendingReply<QDBusVariant> version = *reply;
            if (!parent || version.isError() || version.value().variant().toUInt() < 3)
                return finish(true);
            auto call = QDBusMessage::createMethodCall(service, path, chooser, "OpenFile");
            call << parentId(parent) << title << QVariantMap{
                {"handle_token", token}, {"directory", true}, {"multiple", false},
                {"modal", true}, {"accept_label", accept},
                {"current_folder", QFile::encodeName(folder.toLocalFile()).append('\0')}};
            choose(call);
        });
        return true;
    }

  signals:
    void activeChanged();
    void finished(bool fallback, QUrl folder);
};
