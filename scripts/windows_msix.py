"""Pack the verified offline Windows distribution using the official Windows SDK."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from xml.sax.saxutils import escape, quoteattr

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--makeappx', default=shutil.which('makeappx'))
    parser.add_argument('--name', required=True)
    parser.add_argument('--publisher', required=True)
    parser.add_argument('--display-publisher', required=True)
    args = parser.parse_args()
    if not args.makeappx:
        parser.error('Supply --makeappx with the Windows SDK x64 MakeAppx.exe path.')
    root = args.app.resolve()
    receipt = root / 'release-integrity.json'
    distribution = json.loads(receipt.read_text(encoding='utf-8'))
    if distribution['variant'] != 'core-cuda-cpu':
        parser.error('The Store package requires the unified Windows distribution.')
    version = distribution['version'] + '.0'
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        manifest = work / 'AppxManifest.xml'
        manifest.write_text(fr'''<?xml version="1.0" encoding="UTF-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
 xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
 xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
 IgnorableNamespaces="uap rescap">
  <Identity Name={quoteattr(args.name)} Publisher={quoteattr(args.publisher)}
    Version="{version}" ProcessorArchitecture="x64" />
  <Properties>
    <DisplayName>YOHO</DisplayName><PublisherDisplayName>{escape(args.display_publisher)}</PublisherDisplayName>
    <Logo>Assets\StoreLogo.png</Logo>
  </Properties>
  <Dependencies><TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.19041.0" MaxVersionTested="10.0.26100.0" /></Dependencies>
  <Resources><Resource Language="ko-KR"/></Resources>
  <Applications><Application Id="YOHO" Executable="YOHO.exe" EntryPoint="Windows.FullTrustApplication">
    <uap:VisualElements DisplayName="YOHO" Description="오프라인 상담 축어록 편집기" BackgroundColor="transparent"
      Square150x150Logo="Assets\Square150.png" Square44x44Logo="Assets\Square44.png"/>
  </Application></Applications>
  <Capabilities><rescap:Capability Name="runFullTrust"/></Capabilities>
</Package>''', encoding='utf-8')
        entries = [(manifest, 'AppxManifest.xml'), (receipt, receipt.name)]
        icon = QImage(str(root / '_internal/yoho/assets/branding/yoho.png'))
        if icon.isNull():
            raise ValueError('Missing YOHO app icon')
        for filename, size in [('StoreLogo.png', 50), ('Square150.png', 150), ('Square44.png', 44)]:
            logo = work / filename
            if not icon.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation).save(str(logo)):
                raise OSError(f'Could not write {logo}')
            entries.append((logo, 'Assets/' + filename))
        for name, info in distribution['files'].items():
            path = (root / name).resolve()
            if not path.is_relative_to(root) or path.stat().st_size != info['size']:
                raise ValueError(f'Invalid release file: {name}')
            entries.append((path, name))
        mapping = work / 'files.txt'
        with mapping.open('w', encoding='utf-8-sig') as handle:
            handle.write('[Files]\n')
            for source, target in entries:
                handle.write(f'"{source}" "{Path(target)}"\n')
        package = work / 'YOHO.msix'
        subprocess.run([args.makeappx, 'pack', '/o', '/f', str(mapping), '/p', str(package)], check=True)
        package.replace(output)
        print(output)


if __name__ == '__main__':
    main()
