"""Read-only Git candidate audit. Does not stage, commit, upload, or package models."""
from pathlib import Path
import io,json,re,subprocess,zipfile

ROOT=Path(__file__).resolve().parents[1]


def audit():
    names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','-z'],cwd=ROOT).decode('utf-8').split('\0')
    items=[(name,(ROOT/name).stat().st_size) for name in sorted(set(names)) if name and (ROOT/name).is_file()]
    compressed=io.BytesIO()
    with zipfile.ZipFile(compressed,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,_ in items:archive.write(ROOT/name,name)
    core=[(n,size) for n,size in items if n.startswith(('yoho/','tests/','scripts/')) or '/' not in n]
    forbidden=[n for n,_ in items if Path(n).suffix.lower() in {'.exe','.dll','.pyd','.wav','.flac','.mp3','.bin','.safetensors','.yoho'}]
    possible_secrets=[];user_paths=[]
    pattern=re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bhf_[A-Za-z0-9]{30,}\b|\bsk-[A-Za-z0-9]{24,}\b')
    for name,_ in items:
        try:text=(ROOT/name).read_text(encoding='utf-8-sig')
        except (UnicodeError,OSError):continue
        if pattern.search(text):possible_secrets.append(name)
        if re.search(r'[A-Za-z]:[\\/]+Users[\\/]+',text):user_paths.append(name)
    return {'candidate_files':len(items),'candidate_bytes':sum(n for _,n in items),
        'zip_estimate_bytes':len(compressed.getvalue()),'core_files':len(core),'core_bytes':sum(n for _,n in core),
        'application_python_bytes':sum(n for p,n in items if p.startswith('yoho/')),
        'largest_files':[{'path':p,'bytes':n} for p,n in sorted(items,key=lambda x:x[1],reverse=True)[:10]],
        'forbidden_runtime_or_audio_files':forbidden,'potential_secret_files':possible_secrets,
        'absolute_user_path_files':user_paths,'remote_configured':bool(subprocess.check_output(['git','remote'],cwd=ROOT).strip()),
        'note':'Size/obvious-pattern audit only. Absolute paths in historical validation reports need anonymizing before public publication.'}


if __name__=='__main__':
    result=audit();(ROOT/'docs/source-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='absolute_user_path_files'},ensure_ascii=False,indent=2))
