"""Create or verify a complete portable-package manifest without external paths."""
import argparse,hashlib,json
from pathlib import Path


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['create','verify']);parser.add_argument('root',type=Path)
    parser.add_argument('--report',type=Path);args=parser.parse_args();root=args.root.resolve()
    manifest=root/'release-integrity.json'
    if args.mode=='create':
        files={p.relative_to(root).as_posix():{'size':p.stat().st_size,'sha256':digest(p)}
            for p in sorted(root.rglob('*')) if p.is_file() and p!=manifest}
        variant='core-cuda-cpu' if (root/'_internal/torch/lib/torch_cuda.dll').is_file() else 'core-cpu'
        from yoho import __version__
        manifest.write_text(json.dumps({'version':__version__,'variant':variant,'files':files},indent=2),encoding='utf-8')
        print(f'Created manifest: {len(files)} files')
    else:
        data=json.loads(manifest.read_text(encoding='utf-8'))
        for name,info in data['files'].items():
            path=(root/name).resolve()
            if not path.is_relative_to(root):raise ValueError('Unsafe manifest path')
            assert path.is_file() and path.stat().st_size==info['size'] and digest(path)==info['sha256'],name
        result={'ok':True,'verified_files':len(data['files']),'version':data['version'],'variant':data['variant']}
        if args.report:args.report.write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(result))


if __name__=='__main__':main()
