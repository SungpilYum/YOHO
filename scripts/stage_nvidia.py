"""Stage a pinned GPU runtime upgrade without duplicating the bundled ASR models."""
from pathlib import Path
import argparse,json,os,shutil


def main():
    parser=argparse.ArgumentParser();parser.add_argument('cpu',type=Path);parser.add_argument('gpu',type=Path)
    parser.add_argument('output',type=Path);args=parser.parse_args()
    cpu=json.loads((args.cpu/'release-integrity.json').read_text(encoding='utf-8'))
    gpu=json.loads((args.gpu/'release-integrity.json').read_text(encoding='utf-8'))
    assert cpu['variant']=='core-cpu'
    args.output.mkdir(parents=True,exist_ok=True)
    files={name:info for name,info in cpu['files'].items() if not name.startswith('_internal/torch/')}
    staged=0
    for name,info in gpu['files'].items():
        if name.startswith(('_internal/models/','docs/')) or name=='README.md':continue
        if name.startswith('_internal/torch/') or cpu['files'].get(name)!=info:
            source=(args.gpu/name).resolve();destination=args.output/name
            destination.parent.mkdir(parents=True,exist_ok=True)
            if not (destination.exists() and os.path.samefile(source,destination)):
                try:os.link(source,destination)
                except OSError:shutil.copy2(source,destination)
            files[name]=info;staged+=1
    (args.output/'release-integrity.json').write_text(json.dumps({'version':'0.10.0','variant':'core-nvidia-cpu','files':files},indent=2),encoding='utf-8')
    print(f'Staged NVIDIA upgrade: {staged} files, models shared with core')


if __name__=='__main__':main()
