"""Pinned settings and audio identity for durable native-engine checkpoints."""
from copy import deepcopy
from .moss_presets import MOSS_FULL_SPEAKERS, MOSS_MLX_PRESETS, MOSS_PRESETS
from .workspace import fingerprint


def signature(audio,key,language,count,hotwords,*,memory_policy=None,speaker_policy=None):
    from .engine import MODEL_REVISION as whisper
    from .moss import MODEL_REVISION as moss
    from .moss_mlx import MODEL_REVISION as mlx
    from .whisper_backend import WHISPER_PRESETS
    revisions = {preset: mlx if preset in MOSS_MLX_PRESETS else moss for preset in MOSS_PRESETS}
    revisions.update({preset: whisper for preset in WHISPER_PRESETS})
    value = {'format':1,'audio_sha256':fingerprint(audio).digest,'engine':key,
        'revision':revisions[key],'language':language or '',
        'speakers':count,'hotwords':hotwords}
    if memory_policy is not None:
        value.update(format=2, memory_policy=memory_policy)
    if speaker_policy == 'hint':
        value['speaker_policy'] = speaker_policy
    return value


def can_continue(data):
    spec = data.get('signature', {})
    if spec.get('format') != 2:
        return False
    if spec.get('engine') in MOSS_PRESETS and data.get('windows'):
        if data.get('empty_windows') or data.get('format_windows'):
            return True
    if data.get('complete'):
        return False
    if spec.get('engine') == MOSS_FULL_SPEAKERS and 'full_speaker_turns' in data and data.get('windows'):
        return True
    from .whisper_backend import WHISPER_PRESETS
    if spec.get('engine') in WHISPER_PRESETS:
        return True
    # MOSS keeps committed windows and reruns the first unfinished window.
    return spec.get('engine') in MOSS_PRESETS and bool(data.get('windows'))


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


def checkpoint_position(doc):
    from .progress import completed_ranges, length

    data = doc.resume_data
    windows = data.get('windows') or ()
    coverage = length(completed_ranges(doc)) if windows else 0
    # A saved window is a restart point even when an older draft reached farther.
    finished = bool(data.get('complete') and not data.get('empty_windows'))
    return (int(data.get('row_revision', 0)), finished, coverage,
            int(data.get('speaker_revision', 0)), int(data.get('window_revision', 0)),
            bool(data.get('format_windows')),
            data.get('until', 0), len(doc.segments), len(windows))


def remap_speaker_evidence(data, id_map):
    if final := data.get('moss_final_speakers'):
        final['done'] = [id_map.get(key, key) for key in final['done']]
    if trace := data.get('moss_speaker_trace'):
        data['moss_speaker_trace'] = {id_map.get(key, key): value for key, value in trace.items()}
    if sources := data.get('full_speaker_sources'):
        data['full_speaker_sources'] = {id_map.get(key, key): value for key, value in sources.items()}
    if context := data.get('moss_row_context'):
        data['moss_row_context'] = {id_map.get(key, key): value for key, value in context.items()}
    parallel = data.get('parallel_speakers')
    if parallel:
        parallel['rows'] = {id_map.get(key, key): value for key, value in parallel['rows'].items()}
    if words := data.get('wpe_words'):
        data['wpe_words'] = {id_map.get(key, key): value for key, value in words.items()}
    evidence = data.get('speaker_audit', {})
    for window in evidence.get('windows', {}).values():
        for group in window['groups'].values():
            group['ids'] = [id_map.get(key, key) for key in group['ids']]
    for window in evidence.get('report', {}).get('windows', ()):
        for correction in window.get('corrections', ()):
            correction[0] = id_map.get(correction[0], correction[0])


def recover_progress(doc,path,identity):
    from pathlib import Path
    from .workspace import decode_document
    path=Path(str(path)+'.progress.json')
    if not path.is_file():return doc
    try:latest=decode_document(path.read_text(encoding='utf-8'))
    except (OSError,ValueError,TypeError,KeyError):return doc
    signature_value=latest.resume_data.get('signature',{})
    if signature_value.get('audio_sha256')!=identity.digest:raise ValueError('전사 복구본과 음성이 다릅니다.')
    # An equally advanced GUI save has newer manual selections; don't replace it.
    if checkpoint_position(latest) <= checkpoint_position(doc):
        return doc
    from .revisions import FIELDS, merge, visible_revision
    id_map=doc.resume_data.get('revision_id_map',{})
    for segment in latest.segments:segment.id=id_map.get(segment.id,segment.id)
    if id_map:
        latest.resume_data['revision_id_map']=id_map
        if 'draft_ids' in latest.resume_data:
            latest.resume_data['draft_ids']=[id_map.get(key,key) for key in latest.resume_data['draft_ids']]
        remap_speaker_evidence(latest.resume_data, id_map)
    old={s.id:s for s in doc.segments}
    for segment in latest.segments:
        if segment.id in old:merge(segment,old[segment.id])
    matched = {segment.id for segment in latest.segments}
    for segment in doc.segments:
        if segment.id not in matched and (segment.revision_unmatched or
                any(visible_revision(segment, column) for column in FIELDS)):
            retained = deepcopy(segment)
            retained.revision_unmatched = True
            latest.segments.append(retained)
    latest.segments.sort(key=lambda segment: segment.start)
    latest.speaker_names.update(doc.speaker_names)
    return latest
