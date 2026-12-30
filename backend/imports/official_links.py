"""Explicit, event/nation/source-bound Official links in existing append-only history."""
import json
import uuid
from datetime import datetime
from copy import deepcopy
from .normalization import normalize_whitespace, canonical_fis_code, normalize_string
from .identity import build_name_key
from .event_context import ImportValidationError

FORMAT = 'incoming.official-source-link'
FAMILIES = {'Snowboard', 'Freestyle'}


def identity(person, family):
    try:fis=canonical_fis_code(person.get('fisCode')) or None
    except ValueError:fis='__INVALID_FIS__'
    return dict(family=family, staffId=normalize_whitespace(person.get('sourceCompetitorId', person.get('competitorId'))) or None,
        fisCode=fis, firstname=person.get('firstname'),
        lastname=person.get('lastname'), nation=person.get('nationCode'), function=person.get('function'), row=person.get('rowNumber'))


def name_key(value):
    return build_name_key(value.get('lastname'), value.get('firstname'), value.get('nation'))


def eligible(value):
    return value.get('family') in FAMILIES and value.get('staffId') and not value.get('fisCode') and all(value.get(k) for k in ('firstname','lastname','nation','function')) and normalize_string(value['function']) != 'athlete'


def load_links(event_id, nation=None):
    from models import ImportSessionEvent, ImportSession
    query = ImportSessionEvent.query.join(ImportSession).filter(ImportSession.event_id==event_id, ImportSessionEvent.event_type=='OFFICIAL_SOURCE_LINK')
    if nation: query=query.filter(ImportSession.nation==nation)
    links=[]
    for event in query.order_by(ImportSessionEvent.id):
        try: doc=json.loads(event.description or '{}')
        except (TypeError,ValueError): continue
        if doc.get('format')==FORMAT and doc.get('schemaVersion')==1:
            links.append({**doc,'id':event.id})
    return links


def matching_link(value, links):
    matches=[link for link in links if any(i['family']==value['family'] and i['staffId']==value['staffId'] and name_key(i)==name_key(value) for i in link['identities'])]
    if len({link['primaryStaffId'] for link in matches})>1:
        raise ImportValidationError('OFFICIAL_LINK_CONFLICT','Widersprüchliche bestätigte Officials-Zuordnungen; keine automatische Vereinigung.')
    return matches[-1] if matches else None


def canonicalize(person, family, links, maps):
    value=identity(person,family)
    if not eligible(value):return person
    link=matching_link(value,links)
    if not link:return person
    primary=link['primaryStaffId']
    hits=maps['by_competitor_id'].get(primary,[])
    source_hits=maps['by_competitor_id'].get(value['staffId'],[])
    named=maps['by_name_key'].get(name_key(value),[])
    if len(hits)>1 or any(build_name_key(p.lastname,p.firstname,p.nation_code)!=name_key(value) or canonical_fis_code(p.fis_code) or normalize_string(getattr(p,'function',None))=='athlete' for p in hits) or any(p.id not in {h.id for h in hits} for p in source_hits) or (not hits and named):
        raise ImportValidationError('OFFICIAL_LINK_STALE','Bestätigte Officials-Zuordnung passt nicht mehr zu den aktuellen starken Identitäten; erneut prüfen.')
    person.update(sourceCompetitorId=value['staffId'], competitorId=primary, matchKey=primary,
        confirmedOfficialLinkId=link['id'],sourceIdentities=[value])
    return person


def source_view(source, family, context):
    """Normalize only confirmed aliases on a working copy; saved sources stay immutable."""
    source=deepcopy(source);aliases={}
    for p in source.get('people',[]):
        before=p['matchKey'];canonicalize(p,family,context.official_links,context.athlete_maps);aliases[before]=p['matchKey']
    for room in source.get('rooms',[]):
        for key in ('person1Key','person2Key'):
            if room.get(key) in aliases:room[key]=aliases[room[key]]
    for field in ('accommodationRateOverrides','accommodationRequirementOverrides','operativeAccommodationOverrides','singleRoomQuotaExemptOverrides','singleRoomQuotaExemptOverrideRevisions'):
        if field in source:source[field]={aliases.get(k,k):v for k,v in source[field].items()}
    return source


def proposals(incoming, family, session, context):
    from .workflow import submission_heads, load_version_preview
    from .change_plan import digest
    if not session or family not in FAMILIES:return []
    heads=submission_heads(session)
    incoming=[identity(p,family) for p in incoming]
    pending=[]
    for other_family,version in heads.items():
        if other_family==family:continue
        source=load_version_preview(version, read_context=context)
        prior=[identity(p,other_family) for p in source.get('people',[])]
        for value in incoming:
            if not eligible(value) or matching_link(value,context.official_links):continue
            same=[i for i in prior if name_key(i)==name_key(value)]
            if len(same)!=1 or len([i for i in incoming if name_key(i)==name_key(value)])!=1:continue
            other=same[0]
            if not eligible(other) or value['staffId']==other['staffId']:continue
            # Strong-ID collisions with another current person are never confirmation candidates.
            strong=context.athlete_maps['by_competitor_id'].get(value['staffId'],[])
            prior_link=matching_link(other,context.official_links)
            primary=prior_link['primaryStaffId'] if prior_link else other['staffId']
            existing=context.athlete_maps['by_competitor_id'].get(primary,[])
            if strong:
                if len(strong)!=1 or any(build_name_key(p.lastname,p.firstname,p.nation_code)!=name_key(value) or p.fis_code or normalize_string(getattr(p,'function',None))=='athlete' for p in strong) or any(p.id!=strong[0].id for p in existing):
                    raise ImportValidationError('OFFICIAL_LINK_CONFLICT','Staff-ID der Quelle gehört bereits zu einer anderen oder mehrdeutigen Event-Person; keine automatische Zuordnung.')
                primary=value['staffId']
                existing=strong
            if len(existing)>1:continue
            if any(build_name_key(p.lastname,p.firstname,p.nation_code)!=name_key(value) or p.fis_code or normalize_string(getattr(p,'function',None))=='athlete' for p in existing):continue
            pair=sorted([value,{**other,'sourceVersionId':version.id}],key=lambda i:i['family'])
            pending.append(dict(key=digest(pair),name=f"{value['firstname']} {value['lastname']}",
                identities=pair,primaryStaffId=primary))
    return pending


def issue_proposal(session, candidates, *, source_hash=None, batch_scope=None, base_digest=None, previous_confirmation=None):
    from excel_import import PREVIEW_STORE
    from .change_plan import state,digest
    token='official-link-'+uuid.uuid4().hex
    PREVIEW_STORE[token]=dict(createdAt=datetime.utcnow(),kind=FORMAT,eventId=session.event_id,nation=session.nation,
        sessionId=session.id,versionId=session.current_version_id,stateDigest=base_digest or digest(state(session.event_id,session.nation)),
        sourceHash=source_hash,candidates=candidates,batchScope=batch_scope,previousConfirmation=previous_confirmation)
    raise ImportValidationError('OFFICIAL_IDENTITY_REVIEW_REQUIRED',
        'Mögliche identische Officials mit unterschiedlichen Staff-IDs. Einmalige ausdrückliche Zuordnung erforderlich; noch keine Vereinigung.',
        event_id=session.event_id,details=dict(token=token,sessionId=str(session.id),candidates=candidates))


def confirm_batch_links(session, candidates, source_hash, batch, username):
    from excel_import import PREVIEW_STORE
    from models import db
    from .change_plan import digest
    # A rollback can change sequence IDs. Bind consent to both files, the
    # original workflow and freshly recomputed identities, not transient IDs.
    def stable(item):
        return dict(item, key=None, identities=[{k:v for k,v in row.items() if k != 'sourceVersionId'}
                                              for row in item['identities']])
    scope = digest([batch['hashes'], source_hash, list(map(stable, candidates))])
    data = batch['confirmation']
    token = data.get('token') if isinstance(data, dict) else None
    proposal = PREVIEW_STORE.get(token) if isinstance(token, str) else None
    # A second prompt rolls back the first pair too. Replay only its explicitly
    # selected keys, through the same file, identity, state and expiry checks.
    if proposal and proposal.get('batchScope') != scope and proposal.get('previousConfirmation'):
        data = proposal['previousConfirmation']
        token = data['token']
        proposal = PREVIEW_STORE.get(token)
    if not proposal or proposal.get('batchScope') != scope:
        issue_proposal(session, candidates, source_hash=source_hash, batch_scope=scope,
                       base_digest=batch['base'], previous_confirmation=batch.get('confirmed'))
    fresh = [dict(item, key=old['key']) for item, old in zip(candidates, proposal['candidates'])]
    confirm_links(session, data, username, base_digest=batch['base'], batch_proposal=dict(proposal, candidates=fresh,
                  sessionId=session.id, versionId=session.current_version_id, batchScope=None))
    batch['confirmed'] = dict(token=token, confirmed=True, candidateKeys=list(data['candidateKeys']))
    batch['confirmed_tokens'].append(token)
    db.session.flush()
    db.session.expire(session, ['history'])


def confirm_links(session, data, username, *, batch_proposal=None, base_digest=None):
    from excel_import import PREVIEW_STORE,PREVIEW_TTL_SECONDS
    from models import db,ImportSessionEvent
    from .change_plan import state,digest
    proposal=batch_proposal or PREVIEW_STORE.get(data.get('token'))
    if not proposal or proposal.get('batchScope') or proposal.get('kind')!=FORMAT or (datetime.utcnow()-proposal['createdAt']).total_seconds()>PREVIEW_TTL_SECONDS or proposal['sessionId']!=session.id or proposal['eventId']!=session.event_id or proposal['nation']!=session.nation or proposal['versionId']!=session.current_version_id or proposal['stateDigest']!=(base_digest or digest(state(session.event_id,session.nation))):
        raise ImportValidationError('OFFICIAL_LINK_STALE','Zuordnungsvorschlag veraltet oder gehört zu einem anderen Event; Dateien erneut prüfen.')
    keys=data.get('candidateKeys')
    if not isinstance(keys,list) or not keys or any(not isinstance(k,str) for k in keys) or len(set(keys))!=len(keys):
        raise ValueError('Eindeutig geprüfte Personen ausdrücklich auswählen.')
    selected=[p for p in proposal['candidates'] if p['key'] in keys]
    if len(selected)!=len(keys) or data.get('confirmed') is not True:
        raise ValueError('Personenzuordnung ausdrücklich bestätigen.')
    existing_links=load_links(session.event_id,session.nation)
    for item in selected:
        bound=[matching_link(i,existing_links) for i in item['identities']]
        if all(bound) or any(link and link['primaryStaffId']!=item['primaryStaffId'] for link in bound):
            raise ImportValidationError('OFFICIAL_LINK_STALE','Zuordnung bereits bestätigt oder zwischenzeitlich geändert; erneut prüfen.')
    for item in selected:
        doc=dict(format=FORMAT,schemaVersion=1,eventId=session.event_id,nation=session.nation,
            identities=item['identities'],primaryStaffId=item['primaryStaffId'],sourceHash=proposal['sourceHash'],
            confirmation='Explizite personenbezogene Zuordnung; keine Unterkunfts-, Tarif- oder Quotengenehmigung.')
        db.session.add(ImportSessionEvent(session_id=session.id,version_id=session.current_version_id,event_type='OFFICIAL_SOURCE_LINK',
            title='Official quellenbezogen zugeordnet',description=json.dumps(doc,ensure_ascii=False),username=username))


REVIEW_EVENT = 'OFFICIAL_FIELD_REVIEW'
REVIEW_ROLES = ('NSA Coach', 'NSA Professional', 'NSA Team Coach', 'NSA Technician')


def field_reviews(session):
    from .workflow import versions_after_archive
    entries = [entry for entry in session.history if entry.event_type == REVIEW_EVENT]
    if not entries:
        return {}
    versions = {version.id for version in versions_after_archive(session)}
    result = {}
    for entry in sorted(entries, key=lambda row: row.id):
        if entry.version_id not in versions:
            continue
        data = json.loads(entry.description)
        result[data['personKey'], data['field']] = {**data, 'username': entry.username,
                                                    'createdAt': entry.created_at.isoformat()}
    return result


def shared_field_review(person, incoming, prior, current, previous_source, current_source, existing, reviews, operative_accommodation):
    """Offer only stable Official identities and already understood quota roles."""
    from .normalization import parse_date
    from .change_plan import digest
    strong = (person.get('confirmedOfficialLinkId') and
              person.get('confirmedOfficialLinkId') == incoming.get('confirmedOfficialLinkId')) or (
              person.get('competitorId') and person.get('competitorId') == incoming.get('competitorId'))
    if (not strong or person.get('fisCode') or incoming.get('fisCode')
            or any(p.get('function') not in REVIEW_ROLES for p in (person, incoming))
            or not prior.source_hash or not current.source_hash):
        return None
    if existing and existing.function not in (*REVIEW_ROLES, 'Official'):
        return None

    sources = []
    for p, version, source in ((person, prior, previous_source), (incoming, current, current_source)):
        start, end = (parse_date(p.get(field)) for field in ('arrivalDate', 'departureDate'))
        sources.append(dict(family=source['replacementScope']['family'], versionId=version.id,
                            hash=version.source_hash, row=p.get('sourceRowNumber', p.get('rowNumber')),
                            staffId=p.get('sourceCompetitorId') or p.get('competitorId'),
                            function=p['function'],
                            arrivalDate=start.isoformat() if start else None,
                            departureDate=end.isoformat() if end else None))
    protected = bool(existing and (
        existing.room_booking_memberships or existing.fis_room_assignments_as_person1
        or existing.fis_room_assignments_as_person2 or existing.operative_stay_segments
        or existing.single_room_decision_id or existing.single_room_status == 'APPROVED_EXTRA'
        or existing.accommodation_rate_approval_id or existing.accommodation_requirement_source == 'MANUAL'
        or existing.accommodation_rate_source == 'MANUAL' or existing.single_room_quota_exempt_reason
        or any(key != 'officialFunction' for key in operative_accommodation.get(existing.id, ()))
    ))
    linked_rooms = any(
        p.get('sharedWithName') or any(p['matchKey'] in (r.get('person1Key'), r.get('person2Key'))
                                      for r in source.get('rooms', ()))
        for p, source in ((person, previous_source), (incoming, current_source))
    )
    fields = {}
    for field in ('function', 'stay'):
        keys = ('function',) if field == 'function' else ('arrivalDate', 'departureDate')
        previous = reviews.get((person['matchKey'], field))
        if not previous and all(sources[0][key] == sources[1][key] for key in keys):
            continue
        fingerprint = digest([dict(family=source['family'], staffId=source['staffId'],
                                   **{key: source[key] for key in keys}) for source in sources])
        decision = previous if previous and previous['fingerprint'] == fingerprint else None
        if decision and protected:
            actual = existing.function if field == 'function' else {
                'arrivalDate': existing.arrival_date.isoformat() if existing.arrival_date else None,
                'departureDate': existing.departure_date.isoformat() if existing.departure_date else None,
            }
            if decision['value'] != actual:
                decision = None
        manual_role = operative_accommodation.get(existing.id, {}).get('officialFunction') if existing else None
        if field == 'function' and manual_role and existing.function == manual_role['new'] and existing.function in REVIEW_ROLES:
            decision = dict(field=field, origin='MANUAL', value=existing.function, fingerprint=fingerprint,
                            reason=manual_role.get('reason'), sources=sources)
        fields[field] = dict(fingerprint=fingerprint, decision=decision, previous=previous,
                             blocked=protected or (field == 'stay' and linked_rooms))
        if field == 'stay' and linked_rooms:
            fields[field]['decision'] = None
    return dict(sources=sources, roles=list(REVIEW_ROLES), fields=fields) if fields else None


def record_field_review(session, preview, command, username, reason, *, persist=True):
    from models import db, ImportSessionEvent
    from .normalization import parse_date
    from .workflow import require_submission_sources
    require_submission_sources(session, preview)
    key, field, origin = (command.get(name) for name in ('personKey', 'field', 'origin'))
    person = next((p for p in preview['people'] if p['matchKey'] == key), None)
    review = (person or {}).get('sharedOfficialReview', {})
    item = review.get('fields', {}).get(field) if isinstance(field, str) else None
    if not item or item['blocked'] or command.get('fingerprint') != item['fingerprint']:
        raise ImportValidationError('OFFICIAL_FIELD_REVIEW_BLOCKED', 'Feld kann in diesem Prüfstand nicht entschieden werden.')
    source = next((s for s in review['sources'] if s['family'] == origin), None)
    if not source and origin != 'MANUAL':
        raise ImportValidationError('OFFICIAL_FIELD_REVIEW_INVALID', 'Bitte eine Quelle oder eine manuelle Entscheidung wählen.')
    if field == 'function':
        value = source['function'] if source else command.get('value')
        if value not in REVIEW_ROLES:
            raise ImportValidationError('OFFICIAL_FIELD_REVIEW_INVALID', 'Bitte eine zulässige Official-Funktion wählen.')
    else:
        raw = source or command.get('value')
        dates = [parse_date(raw[k]) for k in ('arrivalDate', 'departureDate')] if isinstance(raw, dict) and all(
            isinstance(raw.get(k), str) and len(raw[k]) <= 10 for k in ('arrivalDate', 'departureDate')) else []
        if not dates or not all(dates) or dates[0] >= dates[1]:
            raise ImportValidationError('OFFICIAL_FIELD_REVIEW_INVALID', 'Bitte einen gültigen Aufenthalt angeben.')
        value = dict(arrivalDate=dates[0].isoformat(), departureDate=dates[1].isoformat())
    if item['decision'] and item['decision']['value'] == value and item['decision']['origin'] == origin:
        return
    record = dict(personKey=key, field=field, origin=origin, value=value,
                  fingerprint=item['fingerprint'], sources=review['sources'], reason=reason)
    event = ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
        event_type=REVIEW_EVENT, title='Gemeinsame Official-Angabe geprüft',
        description=json.dumps(record, ensure_ascii=False), username=username)
    if persist:
        db.session.add(event)
        db.session.flush()
        db.session.expire(session, ['history'])
    return event
