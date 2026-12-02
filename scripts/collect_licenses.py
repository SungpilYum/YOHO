"""Keep installed distribution license notices alongside the portable binaries."""
from importlib import metadata
from pathlib import Path
import shutil
import sys

destination = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "dist/YOHO") / "licenses"
destination.mkdir(parents=True, exist_ok=True)
for distribution in metadata.distributions():
    for file in distribution.files or []:
        if any(word in file.name.lower() for word in ("license", "copying", "notice")):
            source = Path(distribution.locate_file(file))
            if not source.is_file():
                continue
            target = destination / distribution.metadata["Name"] / str(file)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
root = Path(__file__).resolve().parents[1]
shutil.copy2(root / "LICENSE", destination / "YOHO-MIT.txt")
public='--public' in sys.argv
install_doc = 'docs/INSTALL-MACOS.md' if '--macos' in sys.argv else 'docs/INSTALL-v0100.md'
shutil.copy2(root / (install_doc if public else 'README.md'), destination.parent / "README.md")
documentation = destination.parent / "docs"
documentation.mkdir(exist_ok=True)
names=["TRANSCRIPT-QUALITY.md", "RESEARCH.md", "VALIDATION.md", "moss-manifest.json",
             "model-manifest.json", "diarization-manifest.json", "moss-comparison.json",
             "moss-long-smoke.json", "moss-group-smoke.json", "EXPRESSIONS.md", "PERFORMANCE.md", "ACCELERATION-v070.md",
             "expressions-sensevoice-manifest.json", "expressions-qwen3-manifest.json", "LANGUAGE-v071.md", "PRESET-v072.md", "PAPER-v073.md", "CORRECTION-v074.md", "WORKSPACE-v080.md", "COUNSELING-v081.md", "READING-v090.md", "MULTILINE-v091.md"]
if public:names=['INSTALL-v0100.md','WORKSPACE-v080.md','COUNSELING-v081.md','READING-v090.md','MULTILINE-v091.md']
for name in names:
    if (root / "docs" / name).is_file():
        shutil.copy2(root / "docs" / name, documentation / name)
print(f"Copied notices to {destination}")
