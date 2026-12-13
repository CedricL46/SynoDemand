#include <KDesktopFile>
#include <KDesktopFileAction>
#include <KOverlayIconPlugin>
#include <QCoreApplication>
#include <QPluginLoader>
#include <QUrl>

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    KDesktopFile desktop(app.arguments().at(2));
    const auto actions = desktop.actions();
    if (desktop.readType() != "Service" || actions.size() != 4)
        return 4;
    const QStringList commands{"pin", "unpin", "free-space", "status"};
    for (qsizetype i = 0; i < commands.size(); ++i)
        if (actions.at(i).name().isEmpty() ||
            actions.at(i).exec() != "synodemand dolphin " + commands.at(i) + " -- %f")
            return 5;
    QPluginLoader plugin(app.arguments().at(1));
    auto *overlay = qobject_cast<KOverlayIconPlugin *>(plugin.instance());
    if (!overlay) {
        qCritical() << plugin.errorString();
        return 1;
    }
    if (!overlay->getOverlays(QUrl("https://example.invalid/")).isEmpty())
        return 2;
    return overlay->getOverlays(QUrl::fromLocalFile("/tmp/no-mount")).isEmpty() ? 0 : 3;
}
