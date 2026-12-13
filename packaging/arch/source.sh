set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
output=build/arch
mkdir -p "$output"
archive=synodemand-0.1.0dev0.tar
git -c tar.umask=0022 archive --format=tar --mtime='2026-01-01T00:00:00Z' \
    --prefix="synodemand-0.1.0dev0/" --output="$output/$archive" 'HEAD^{tree}' -- \
    LICENSE README.md CHANGELOG.md CONTRIBUTING.md SECURITY.md MANIFEST.in pyproject.toml \
    docs examples src tests integrations
cp packaging/arch/PKGBUILD "$output/PKGBUILD"
sha256sum "$output/$archive"
