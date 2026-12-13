#include <KOverlayIconPlugin>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLocalSocket>
#include <QSet>
#include <QTimer>
#include <QUrl>
#include <sys/socket.h>
#include <unistd.h>

static QStringList icons(const QString &state) {
    static const QHash<QString, QString> names{
        {"online-only", "cloudstatus"},       {"cached", "emblem-checked"},
        {"pinned", "emblem-favorite"},        {"downloading", "emblem-synchronizing-symbolic"},
        {"pending", "emblem-pause"},          {"error", "emblem-error"},
        {"remote-deleted", "emblem-warning"}, {"remote-changed", "emblem-warning"}};
    if (names.contains(state))
        return {names.value(state)};
    return {};
}

class SynoDemandOverlay final : public KOverlayIconPlugin {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID "org.kde.overlayicon.synodemand")

    const QString socketPath = qEnvironmentVariable("XDG_RUNTIME_DIR") + "/synodemand/control.sock";
    QString root;
    QHash<QString, QStringList> cache;
    QSet<QString> pending;
    QTimer timer;
    bool busy = false;
    bool paused = false;

  public:
    SynoDemandOverlay() {
        timer.setSingleShot(true);
        connect(&timer, &QTimer::timeout, this, &SynoDemandOverlay::query);
        auto *refresh = new QTimer(this);
        connect(refresh, &QTimer::timeout, this, [this] {
            if (!busy && !paused && !cache.isEmpty()) {
                for (auto it = cache.cbegin(); it != cache.cend(); ++it)
                    pending.insert(it.key());
                timer.start(0);
            }
        });
        refresh->start(10000);
    }

    QStringList getOverlays(const QUrl &url) override {
        if (!url.isLocalFile() || !socketPath.startsWith('/') ||
            socketPath == "/synodemand/control.sock")
            return {};
        const auto path = url.toLocalFile();
        if (!root.isEmpty() && !path.startsWith(root + "/"))
            return {};
        if (!cache.contains(path) && pending.size() < 512) {
            pending.insert(path);
            if (!busy && !paused && !timer.isActive())
                timer.start(15);
        }
        return cache.value(path);
    }

  private:
    void clear() {
        const auto old = cache;
        cache.clear();
        root.clear();
        for (auto it = old.cbegin(); it != old.cend(); ++it)
            if (!it.value().isEmpty())
                Q_EMIT overlaysChanged(QUrl::fromLocalFile(it.key()), {});
    }

    void finish(QLocalSocket *client, bool failed) {
        client->disconnect(this);
        client->abort();
        client->deleteLater();
        busy = false;
        if (failed) {
            paused = true;
            clear();
            QTimer::singleShot(5000, this, [this] {
                paused = false;
                if (!pending.isEmpty())
                    timer.start(0);
            });
        } else if (!pending.isEmpty()) {
            timer.start(10);
        }
    }

    void query() {
        if (busy || paused || pending.isEmpty())
            return;
        QStringList batch;
        QJsonArray paths;
        if (!root.isEmpty()) {
            int bytes = 0;
            while (!pending.isEmpty() && batch.size() < 32 && bytes < 45000) {
                const QString path = *pending.cbegin();
                pending.remove(path);
                if (!path.startsWith(root + "/"))
                    continue;
                const QString relative = path.mid(root.size());
                if (relative.toUtf8().size() > 4095)
                    continue;
                bytes += 2 * relative.toUtf8().size() + 4;
                batch.append(path);
                paths.append(relative);
            }
            if (batch.isEmpty())
                return;
        }
        busy = true;
        auto *client = new QLocalSocket(this);
        client->setReadBufferSize(65536);
        connect(client, &QLocalSocket::connected, this, [this, client, paths] {
            ucred cred{};
            socklen_t size = sizeof(cred);
            if (::getsockopt(client->socketDescriptor(), SOL_SOCKET, SO_PEERCRED, &cred, &size) !=
                    0 ||
                cred.uid != ::getuid()) {
                finish(client, true);
                return;
            }
            const QJsonObject request{{"command", "overlay"}, {"paths", paths}};
            client->write(QJsonDocument(request).toJson(QJsonDocument::Compact) + '\n');
        });
        connect(client, &QLocalSocket::readyRead, this, [this, client, batch] {
            if (!client->canReadLine())
                return;
            const auto result =
                QJsonDocument::fromJson(client->readLine()).object().value("result").toObject();
            const auto mount = result.value("mountpoint").toString();
            const auto states = result.value("states").toArray();
            if (!mount.startsWith('/') || mount == "/" || states.size() != batch.size()) {
                finish(client, true);
                return;
            }
            if (root != mount) {
                clear();
                root = mount;
            } else {
                for (qsizetype i = 0; i < batch.size(); ++i) {
                    const auto path = batch.at(i);
                    const auto next = icons(states.at(i).toString());
                    const auto previous = cache.value(path);
                    if (cache.size() >= 512 && !cache.contains(path))
                        cache.erase(cache.begin());
                    cache.insert(path, next);
                    if (previous != next)
                        Q_EMIT overlaysChanged(QUrl::fromLocalFile(path), next);
                }
            }
            finish(client, false);
        });
        connect(client, &QLocalSocket::errorOccurred, this,
                [this, client] { finish(client, true); });
        QTimer::singleShot(3000, client, [this, client] { finish(client, true); });
        client->connectToServer(socketPath);
    }
};

#include "overlay.moc"
