"""Verify split-installer extraction against the package and pinned model hashes."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
installed = Path(sys.argv[1]).resolve()
package = Path(sys.argv[2]).resolve()
report = Path(sys.argv[3])


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


assert digest(installed / "YOHO.exe") == digest(package / "YOHO.exe")
count = 0
for source in (root / "models").rglob("manifest.json"):
    if ".cache" in source.parts:
        continue
    relative = source.relative_to(root / "models")
    if '--core' in sys.argv and relative.parts[0]=='expressions':
        continue
    target = installed / "_internal/models" / relative
    assert target.read_bytes() == source.read_bytes(), relative
    data = json.loads(target.read_text(encoding="utf-8"))
    for name, info in data["files"].items():
        file = target.parent / name
        assert file.stat().st_size == info["size"], file
        assert digest(file) == info["sha256"], file
        count += 1
report.write_text(json.dumps({"ok": True, "exe_matches_tested_package": True,
    "verified_model_files": count, "installed": str(installed)}, indent=2), encoding="utf-8")
print(f"Verified executable and {count} model files")
