"""Build, test and package a standalone macOS app on a native macOS runner."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build/macos'
DIST = ROOT / 'dist/macos'
FONT_SOURCE = 'https://raw.githubusercontent.com/TheKingsFather/luma-tv/36c52b23b248915dc2d6d698ae6c49c6067f6141/app/src/main/res/font/'
FONT_DIGESTS = {
    'montserrat_bold.ttf': 'bc6e854971cea46b463be6f9eef4d9cd52f51cfc1fc0dd90c9d3e6483dc0ec61',
    'montserrat_medium.ttf': 'dae47428bb041f9716604e0e07b5b0c8585b3bdd8183362f75c69fe7bb3cfaf4',
}


def prepare_fonts():
    folder = BUILD / 'fonts'
    folder.mkdir(exist_ok=True)
    for name, digest in FONT_DIGESTS.items():
        target = folder / name
        local = ROOT / 'fonts' / name
        if local.is_file():
            data = local.read_bytes()
        else:
            with urlopen(FONT_SOURCE + name, timeout=20) as response:
                data = response.read(1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f'Font checksum mismatch: {name}')
        target.write_bytes(data)
    shutil.copy2(ROOT / 'fonts' / 'Montserrat-OFL.txt', folder)
    return folder



def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def verify_minimum_system(bundle, minimum):
    """Check native deployment targets, rather than only lowering the plist."""
    limit = tuple(map(int, minimum.split('.')[:2]))
    checked = 0
    for path in bundle.rglob('*'):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open('rb') as source:
            magic = source.read(4)
        if magic not in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca'):
            continue
        commands = subprocess.check_output(['otool', '-l', str(path)], text=True)
        for match in re.finditer(r'cmd LC_(BUILD_VERSION|VERSION_MIN_MACOSX)(.*?)(?=\nLoad command|\Z)', commands, re.S):
            version = re.search(r'\b(?:minos|version) (\d+)\.(\d+)', match.group(2))
            if not version:
                raise RuntimeError(f'No deployment target in {path}')
            if tuple(map(int, version.groups())) > limit:
                raise RuntimeError(f'{path} requires macOS {version.group(0)}, above {minimum}')
        checked += 1
    assert checked > 0
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--arch', required=True, choices=['arm64', 'x86_64'])
    arch = parser.parse_args().arch
    if sys.platform != 'darwin' or platform.machine() != arch:
        raise SystemExit(f'Build requires a native macOS {arch} runner.')
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    version = re.search(r"VERSION = '([^']+)'", (ROOT / 'luma.py').read_text()).group(1)
    if os.environ.get('LUMA_MPV_LIBRARY'):
        mpv = Path(os.environ['LUMA_MPV_LIBRARY']).resolve()
    else:
        prefix = Path(subprocess.check_output(['brew', '--prefix', 'mpv'], text=True).strip())
        mpv = prefix / 'lib/libmpv.2.dylib'
    if not mpv.is_file():
        raise SystemExit('Homebrew libmpv.2.dylib is missing.')
    run('lipo', mpv, '-verify_arch', arch)

    # Render the existing vector logo into Apple's native icon format.
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QGuiApplication, QPixmap, QPainter
    from PyQt6.QtSvg import QSvgRenderer
    app = QGuiApplication([])
    renderer = QSvgRenderer(str(ROOT / 'luma.svg'))
    assert renderer.isValid()
    iconset = BUILD / 'Luma.iconset'
    iconset.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pix = QPixmap(size * scale, size * scale)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            renderer.render(painter)
            painter.end()
            suffix = '@2x' if scale == 2 else ''
            assert pix.save(str(iconset / f'icon_{size}x{size}{suffix}.png'))
    run('iconutil', '-c', 'icns', iconset, '-o', BUILD / 'Luma.icns')
    app.quit()
    os.environ.pop('QT_QPA_PLATFORM', None)

    fixture = BUILD / 'playback-test.mp4'
    run('ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
        '-i', 'testsrc2=size=320x180:rate=24', '-f', 'lavfi', '-i',
        'anullsrc=channel_layout=stereo:sample_rate=48000', '-t', '10',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-shortest', fixture)
    import certifi
    fonts = prepare_fonts()
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
               '--windowed', '--onedir', '--name', 'Luma TV',
               '--osx-bundle-identifier', 'tv.luma.desktop',
               '--target-architecture', arch, '--codesign-identity', '-',
               '--icon', str(BUILD / 'Luma.icns'), '--paths', str(ROOT),
               '--distpath', str(DIST), '--workpath', str(BUILD / 'pyinstaller'),
               '--specpath', str(BUILD), '--add-binary', f'{mpv}:.',
               '--add-data', f'{ROOT / "luma.svg"}:.',
               '--add-data', f'{ROOT / "chevron.svg"}:.' ,
               '--add-data', f'{fonts}:fonts',
               '--add-data', f'{fixture}:.',
               '--add-data', f'{certifi.where()}:.' ,
               '--hidden-import', 'keyring.backends.macOS',
               '--collect-submodules', 'keyring.backends.macOS']
    # certifi's source filename is cacert.pem, as expected by launch.py.
    assert Path(certifi.where()).name == 'cacert.pem'
    for package in ('PyQt6', 'PyQt6-Qt6', 'PyQt6-sip', 'python-mpv',
                    'requests', 'cryptography', 'certifi', 'keyring'):
        command.extend(['--copy-metadata', package])
    command.append(str(ROOT / 'packaging/macos/launch.py'))
    run(*command, cwd=ROOT)
    bundle = DIST / 'Luma TV.app'
    info_path = bundle / 'Contents/Info.plist'
    with info_path.open('rb') as source:
        info = plistlib.load(source)
    info.update(CFBundleShortVersionString=version, CFBundleVersion=version,
                NSHighResolutionCapable=True, LSMinimumSystemVersion=os.environ.get('LUMA_MACOS_MINIMUM', '15.0'),
                LSApplicationCategoryType='public.app-category.entertainment')
    with info_path.open('wb') as target:
        plistlib.dump(info, target)
    run('codesign', '--force', '--deep', '--sign', '-', bundle)
    run('codesign', '--verify', '--deep', '--strict', '--verbose=2', bundle)
    native_count = verify_minimum_system(bundle, info['LSMinimumSystemVersion'])
    executable = bundle / 'Contents/MacOS/Luma TV'
    run('lipo', executable, '-verify_arch', arch)
    environment = dict(os.environ)
    # Catch accidental dependence on Homebrew at runtime.
    environment['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'
    for key in ('DYLD_LIBRARY_PATH', 'DYLD_FALLBACK_LIBRARY_PATH', 'PYTHONPATH', 'PYTHONHOME'):
        environment.pop(key, None)
    for name, args in (('self-test', ['--self-test']),
                       ('render-test', ['--self-test-render', f'--self-test-screenshot={DIST / ("pairing-" + arch + ".png")}', f'--self-test-player-screenshot={DIST / ("player-" + arch + ".png")}', f'--self-test-menu-screenshot={DIST / ("menu-" + arch + ".png")}', f'--self-test-titlebar-screenshot={DIST / ("titlebar-" + arch + ".png")}'])):
        with (DIST / f'{name}-{arch}.log').open('w') as log:
            run(executable, *args, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=120)

    stage = BUILD / f'dmg-{arch}'
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    run('ditto', bundle, stage / bundle.name)
    (stage / 'Applications').symlink_to('/Applications')
    (stage / 'Read Me.txt').write_text('Luma TV '+version+' for macOS ('+arch+')\n\n'
        'Drag Luma TV into Applications, then open it.\n'
        'This personal build is ad-hoc signed and is not Apple-notarized.\n'
        'If macOS blocks it, review it in System Settings > Privacy & Security.\n'
        'Connect your Stremio account using the QR code.\n')
    dmg = DIST / f'Luma-TV-{version}-macOS-{arch}.dmg'
    dmg.unlink(missing_ok=True)
    run('hdiutil', 'create', '-volname', 'Luma TV', '-srcfolder', stage,
        '-format', 'UDZO', '-fs', 'HFS+', dmg)
    run('hdiutil', 'verify', dmg)
    with (DIST / f'rea-summary-{arch}.json').open('w') as report:
        run('npx', '-y', 'rea-agents@6.8.0', 'inspect-artifact', dmg,
            '--detail', 'summary', '--evidence_output', DIST / f'rea-evidence-{arch}.json',
            '--format', 'json', stdout=report, timeout=240)
    digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
    dmg.with_suffix('.dmg.sha256').write_text(f'{digest}  {dmg.name}\n')
    metadata = {'app': 'Luma TV', 'version': version, 'architecture': arch,
                'minimum_macos': info['LSMinimumSystemVersion'], 'native_files_checked': native_count,
                'source_revision': os.getenv('GITHUB_SHA'), 'host': platform.platform(),
                'dmg': dmg.name, 'sha256': digest, 'bytes': dmg.stat().st_size,
                'signing': 'ad-hoc, not notarized',
                'checks': ['codesign verification', 'architecture', 'offline playback/recording',
                           'embedded OpenGL and mini player', 'hdiutil verify'],
                'python_packages': {p: importlib.metadata.version(p) for p in
                    ('PyInstaller', 'PyQt6', 'requests', 'cryptography', 'python-mpv', 'keyring')}}
    (DIST / f'build-manifest-{arch}.json').write_text(json.dumps(metadata, indent=2)+'\n')
    print(json.dumps(metadata), flush=True)


if __name__ == '__main__':
    main()
