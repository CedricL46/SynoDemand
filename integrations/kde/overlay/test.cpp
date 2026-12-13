#include <KOverlayIconPlugin>
#include <QCoreApplication>
#include <QPluginLoader>
#include <QUrl>

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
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
