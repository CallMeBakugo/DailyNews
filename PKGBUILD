pkgname=dailynews
pkgver=0.3.1
pkgrel=1
pkgdesc='RSS and Atom reader with local PDF archives'
arch=('any')
provides=("feedsmith=$pkgver")
conflicts=('feedsmith')
replaces=('feedsmith')
license=('LicenseRef-DailyNews')
depends=('python' 'pyside6' 'qt6-webengine' 'qt6-svg' 'python-feedparser' 'python-httpx'
         'python-lxml' 'python-readability-lxml' 'python-pillow' 'python-pymupdf'
         'python-cryptography' 'qrencode' 'inter-font' 'otf-crimson')
makedepends=('python-build' 'python-installer' 'python-setuptools' 'python-wheel')
optdepends=('qt6-wayland: native Wayland plugin if distributed separately from qt6-base')
source=("$pkgname-$pkgver.tar.gz")
sha256sums=('99ca213ea80f90b20f68efd8f5a4087f1730e7d08979710a889fa64d84ea0966')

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
  sed -i '1c\#!/usr/bin/python' "$pkgdir/usr/bin/dailynews" "$pkgdir/usr/bin/feedsmith"
  install -Dm644 packaging/dailynews.desktop "$pkgdir/usr/share/applications/dailynews.desktop"
  for size in 64 128 256; do
    install -Dm644 "packaging/dailynews-$size.png" \
      "$pkgdir/usr/share/icons/hicolor/${size}x${size}/apps/dailynews.png"
  done
  install -Dm644 README.md "$pkgdir/usr/share/doc/$pkgname/README.md"
  install -Dm644 sample.opml "$pkgdir/usr/share/doc/$pkgname/sample.opml"
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
