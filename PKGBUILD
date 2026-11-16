pkgname=feedsmith
pkgver=0.1.0
pkgrel=1
pkgdesc='RSS and Atom reader with local PDF archives'
arch=('any')
license=('LicenseRef-Feedsmith')
depends=('python' 'pyside6' 'qt6-webengine' 'qt6-svg' 'python-feedparser' 'python-httpx'
         'python-lxml' 'python-readability-lxml' 'python-pillow' 'python-pymupdf'
         'inter-font' 'otf-crimson')
makedepends=('python-build' 'python-installer' 'python-setuptools' 'python-wheel')
optdepends=('qt6-wayland: native Wayland plugin if distributed separately from qt6-base')
source=("$pkgname-$pkgver.tar.gz")
sha256sums=('025d4a4d811d3a411461a0ef82596ee8de22c1a27378733450ede196e247871c')

build() {
  cd "$srcdir/$pkgname-$pkgver"
  python -m build --wheel --no-isolation
}

check() {
  cd "$srcdir/$pkgname-$pkgver"
  python -m unittest discover -s tests -v
}

package() {
  cd "$srcdir/$pkgname-$pkgver"
  python -m installer --prefix /usr --destdir "$pkgdir" dist/*.whl
  sed -i '1c\#!/usr/bin/python' "$pkgdir/usr/bin/feedsmith"
  install -Dm644 packaging/feedsmith.desktop "$pkgdir/usr/share/applications/feedsmith.desktop"
  for size in 64 128 256; do
    install -Dm644 "packaging/feedsmith-$size.png" \
      "$pkgdir/usr/share/icons/hicolor/${size}x${size}/apps/feedsmith.png"
  done
  install -Dm644 README.md "$pkgdir/usr/share/doc/$pkgname/README.md"
  install -Dm644 sample.opml "$pkgdir/usr/share/doc/$pkgname/sample.opml"
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
