"""Builds the example app into build/notes.apk with the Android SDK alone,
without Gradle: python examples/android-notes/build.py

Needs the Android SDK (Android Studio installs it) and a JDK; Android Studio
has one in its folder, which is found."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'build'
MIN_SDK, TARGET_SDK = 30, 35


def sdk() -> Path:
    for at in (os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT'), Path(os.environ.get('LOCALAPPDATA', '')) / 'Android' / 'Sdk', Path.home() / 'Library/Android/sdk', Path.home() / 'Android/Sdk'):
        if at and (Path(at) / 'platforms').is_dir():
            return Path(at)
    raise SystemExit('No Android SDK: set ANDROID_HOME')


def newest(folder: Path) -> Path:
    def number(p):
        return [int(x) if x.isdigit() else 0 for x in p.name.replace('android-', '').replace('-', '.').split('.')]
    found = sorted((p for p in folder.iterdir() if p.is_dir()), key=number)
    if not found:
        raise SystemExit(f'Nothing in {folder}')
    return found[-1]


def jdk_tool(name: str) -> str:
    exe = name + ('.exe' if os.name == 'nt' else '')
    for at in (os.environ.get('JAVA_HOME'), r'C:\Program Files\Android\Android Studio\jbr', '/Applications/Android Studio.app/Contents/jbr/Contents/Home', '/opt/android-studio/jbr'):
        if at and (Path(at) / 'bin' / exe).is_file():
            return str(Path(at) / 'bin' / exe)
    if shutil.which(name):
        return shutil.which(name)
    raise SystemExit(f'No {name}: install a JDK or set JAVA_HOME')


def run(*command):
    # The SDK's own tools need the JDK, too.
    java_home = str(Path(jdk_tool('javac')).parent.parent)
    env = {**os.environ, 'JAVA_HOME': java_home, 'PATH': str(Path(java_home) / 'bin') + os.pathsep + os.environ.get('PATH', '')}
    subprocess.run([str(x) for x in command], check=True, env=env)


def main():
    root = sdk()
    tools = newest(root / 'build-tools')
    jar = newest(root / 'platforms') / 'android.jar'
    bat = '.bat' if os.name == 'nt' else ''
    exe = '.exe' if os.name == 'nt' else ''
    shutil.rmtree(OUT / 'classes', ignore_errors=True)
    (OUT / 'classes').mkdir(parents=True)
    (OUT / 'dex').mkdir(exist_ok=True)
    sources = [str(p) for p in (HERE / 'src').rglob('*.java')]
    run(jdk_tool('javac'), '-source', '11', '-target', '11', '-nowarn', '-Xlint:-options', '-classpath', jar, '-d', OUT / 'classes', *sources)
    run(tools / f'd8{bat}', '--release', '--min-api', MIN_SDK, '--lib', jar, '--output', OUT / 'dex', *(OUT / 'classes').rglob('*.class'))
    bare = OUT / 'bare.apk'
    run(tools / f'aapt2{exe}', 'link', '-o', bare, '--manifest', HERE / 'AndroidManifest.xml', '-I', jar, '--min-sdk-version', MIN_SDK, '--target-sdk-version', TARGET_SDK, '--version-code', 1, '--version-name', '1.0')
    with zipfile.ZipFile(bare, 'a') as z:
        z.write(OUT / 'dex' / 'classes.dex', 'classes.dex')
    aligned = OUT / 'aligned.apk'
    aligned.unlink(missing_ok=True)
    run(tools / f'zipalign{exe}', '-p', '4', bare, aligned)
    key = OUT / 'debug.keystore'
    if not key.exists():
        run(jdk_tool('keytool'), '-genkeypair', '-keystore', key, '-storepass', 'android', '-keypass', 'android', '-alias', 'debug', '-keyalg', 'RSA', '-keysize', '2048',
            '-validity', '10000', '-dname', 'CN=Passersby example')
    apk = OUT / 'notes.apk'
    run(tools / f'apksigner{bat}', 'sign', '--ks', key, '--ks-pass', 'pass:android', '--out', apk, aligned)
    for f in (bare, aligned, OUT / 'notes.apk.idsig'):
        f.unlink(missing_ok=True)
    print(f'Built {apk}')


if __name__ == '__main__':
    sys.exit(main())
