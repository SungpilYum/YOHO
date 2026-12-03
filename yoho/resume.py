"""Pinned settings and audio identity for durable native-engine checkpoints."""
from copy import deepcopy
from .workspace import fingerprint


def signature(audio,key,language,count,hotwords,*,memory_policy=None):
    from .engine import MODEL_REVISION as whisper
    from .moss import MODEL_REVISION as moss
    from .moss_mlx import MODEL_REVISION as mlx
    revisions = {'moss': moss, 'moss-mlx': mlx, 'turbo': whisper}
    value = {'format':1,'audio_sha256':fingerprint(audio).digest,'engine':key,
        'revision':revisions[key],'language':language or '',
        'speakers':count,'hotwords':hotwords}
    if memory_policy is not None:
        value.update(format=2, memory_policy=memory_policy)
    return value


def can_continue(data):
    spec = data.get('signature', {})
    if spec.get('format') != 2 or data.get('complete'):
        return False
    if spec.get('engine') == 'turbo':
        return True
    # A whole-recording MOSS generation cannot restore its decoder state.
    return bool(data.get('completed')) and bool(data.get('windows'))


def prepare(doc, signature_value, resume):
    if resume is not None:
        if resume.resume_data.get('signature')!=signature_value:
            raise ValueError('녹음·모델·전사 설정이 달라 이어서 처리할 수 없습니다. 저장된 설정을 사용하거나 새 작업을 만드세요.')
        doc=deepcopy(resume)
        doc.segments=[s for s in doc.segments if not s.revision_unmatched]
        # Recognition continues from AI alternatives, never from a user's rewritten text.
        from .revisions import apply
        for segment in doc.segments:
            for field in list(segment.versions):apply(segment,field,'ai')
        doc.processing_state='transcribing'
    else:
        doc.resume_data={'signature':signature_value,'completed':[],'until':0.0}
    return doc


def recover_progress(doc,path,identity):
    from pathlib import Path
    from .workspace import decode_document
    path=Path(str(path)+'.progress.json')
    if not path.is_file():return doc
    try:latest=decode_document(path.read_text(encoding='utf-8'))
    except (OSError,ValueError,TypeError,KeyError):return doc
    signature_value=latest.resume_data.get('signature',{})
    if signature_value.get('audio_sha256')!=identity.digest:raise ValueError('전사 복구본과 음성이 다릅니다.')
    if latest.resume_data.get('until',0)<doc.resume_data.get('until',0):return doc
    # An equally advanced GUI save has newer manual selections; don't replace it.
    if (latest.resume_data.get('until',0)==doc.resume_data.get('until',0) and len(latest.segments)<=len(doc.segments)
            and not (latest.resume_data.get('complete') and not doc.resume_data.get('complete'))):return doc
    from .revisions import merge
    id_map=doc.resume_data.get('revision_id_map',{})
    for segment in latest.segments:segment.id=id_map.get(segment.id,segment.id)
    if id_map:
        latest.resume_data['revision_id_map']=id_map
        if 'draft_ids' in latest.resume_data:
            latest.resume_data['draft_ids']=[id_map.get(key,key) for key in latest.resume_data['draft_ids']]
    old={s.id:s for s in doc.segments}
    for segment in latest.segments:
        if segment.id in old:merge(segment,old[segment.id])
    latest.segments.extend(s for s in doc.segments if s.revision_unmatched and s.id not in {p.id for p in latest.segments})
    latest.speaker_names.update(doc.speaker_names)
    return latest
