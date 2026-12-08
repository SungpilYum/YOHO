"""Two durable alternatives per editable field, restored only by explicit actions."""
from copy import deepcopy

FIELDS={2:'speaker',3:'text',4:'expression'}


def is_edited(segment, field):
    return segment.expression_source=='edited' if field=='expression' else getattr(segment,field+'_edited')


def visible_revision(segment, column):
    """Return stored alternatives, preserving old edits whose original is unknown."""
    field = FIELDS.get(column)
    if field is None:
        return None
    state = segment.versions.get(field)
    if state is not None and state.get('user') is not None:
        return state
    if state is None and is_edited(segment, field):
        return {'ai': None, 'user': getattr(segment, field), 'active': 'user'}
    return None


def revision(segment, field):
    if field not in segment.versions:
        edited=is_edited(segment,field)
        segment.versions[field]={'ai':None if edited else getattr(segment,field),
            'user':getattr(segment,field) if edited else None,'active':'user' if edited else 'ai'}
    return segment.versions[field]


def apply(segment, field, source):
    state=revision(segment,field)
    if source not in ('ai','user') or state.get(source) is None:return False
    setattr(segment,field,state[source]);state['active']=source
    if field=='expression':segment.expression_source='edited' if source=='user' else 'auto'
    else:setattr(segment,field+'_edited',source=='user')
    return True


def edit(segment, field, value):
    from .review_warnings import acknowledge

    state=revision(segment,field);state['user']=value
    acknowledge(segment, field)
    apply(segment,field,'user')


def correction_state(segment, field):
    source = 'expression_source' if field == 'expression' else field + '_edited'
    return getattr(segment, field), getattr(segment, source), deepcopy(segment.versions.get(field)), dict(segment.reviewed)


def restore_correction(segment, field, saved, previous):
    source = 'expression_source' if field == 'expression' else field + '_edited'
    value, edit_source, version, reviewed = saved
    current_version = segment.versions.get(field) or {}
    incoming_ai = current_version.get('ai')
    previous_ai = (previous[2] or {}).get('ai', previous[0])
    setattr(segment, field, value)
    setattr(segment, source, edit_source)
    if version is None:
        segment.versions.pop(field, None)
    else:
        segment.versions[field] = deepcopy(version)
    if incoming_ai is not None and incoming_ai != previous_ai:
        active = revision(segment, field)
        active['ai'] = incoming_ai
        if 'ai_history' in current_version:
            active['ai_history'] = deepcopy(current_version['ai_history'])
        apply(segment, field, active['active'])
    for name in reviewed.keys() | previous[3].keys():
        if reviewed.get(name) != previous[3].get(name):
            if name in reviewed:
                segment.reviewed[name] = reviewed[name]
            else:
                segment.reviewed.pop(name, None)


def update_ai(segment, field, value, *, prefer_user=False):
    state = revision(segment, field)
    if state['ai'] != value:
        if state['ai'] is not None:
            state['ai_history'] = (state.get('ai_history', []) + [state['ai']])[-5:]
        state['ai'] = value
    if prefer_user and state['user'] is not None:
        state['active'] = 'user'
    apply(segment, field, state['active'])


def merge(segment, old, prefer_user=False):
    segment.reviewed = {**segment.reviewed, **old.reviewed}
    for field in FIELDS.values():
        ai=getattr(segment,field)
        segment.versions[field] = deepcopy(revision(old, field))
        update_ai(segment, field, ai, prefer_user=prefer_user)
