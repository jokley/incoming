"""Person-owned accommodation evidence; absence never means an explicit No room."""
from copy import deepcopy
from accommodation_requirements import can_defer_imported_requirement, source_requirement

FIELDS=('accommodationRequirement','accommodationRequirementSource','importAccommodationRequirement','accommodationRequirementReviewRequired','roomType','sharedWithName','arrivalDate','departureDate','lateCheckout','firstMeal','lastMeal','specialMeal')


def evidence(person, source):
    if 'sourceAccommodationEvidence' in person and not person.get('entryAccommodationSource'):
        return person['sourceAccommodationEvidence'].get('requirement')
    values=[(person.get('entryAccommodationSource') or person).get('roomType')]+[r.get('roomType') for r in source.get('rooms',[]) if person['matchKey'] in {r.get('person1Key'),r.get('person2Key')}]
    proposed=source_requirement(values)[0]
    return proposed or ('UNRESOLVED' if any(str(v or '').strip() for v in values) else None)


def periods_for(target,incoming):
    return [dict(arrivalDate=p.get('sourceAccommodationEvidence',p).get('arrivalDate'),departureDate=p.get('sourceAccommodationEvidence',p).get('departureDate')) for p in (target,incoming)]


def disjoint_periods(periods):
    return all(p['arrivalDate'] and p['departureDate'] for p in periods) and (str(periods[0]['departureDate'])<str(periods[1]['arrivalDate']) or str(periods[1]['departureDate'])<str(periods[0]['arrivalDate']))


def harmonize_missing(target, incoming, prior, source):
    fields=[f for f in FIELDS if f not in {'arrivalDate','departureDate'}] if disjoint_periods(periods_for(target,incoming)) else FIELDS
    left,right=evidence(target,prior),evidence(incoming,source)
    if left is None and right is not None:
        for field in fields:target[field]=deepcopy(incoming.get(field))
    elif right is None and left is not None:
        for field in fields:incoming[field]=deepcopy(target.get(field))
    return left,right


def issue(target,incoming,fields,left,right):
    periods=periods_for(target,incoming)
    disjoint=disjoint_periods(periods) and 'REQUIRED' in {left,right}
    return dict(code='IMPORT_SHARED_STAY_SECTIONS' if disjoint else 'IMPORT_SHARED_ACCOMMODATION_CONFLICT',
        message='Getrennte Aufenthaltsabschnitte: personenbezogene Bedarfsdaten enthalten nur ein Zeitfenster. Abschnitte gesondert klären; kein künstlicher durchgehender Aufenthalt.' if disjoint else 'Widersprüchliche explizite Unterkunftsangaben für dieselbe Person; mit Nation klären.',
        details=dict(personKey=target['matchKey'],fields=fields,requirements=[left,right],periods=periods,
            sourceRows=target.get('sourceRows',[])+incoming.get('sourceRows',[])))

def is_shared_requirement_conflict(finding):
    """Only a binary need decision for the same complete stay can be confirmed."""
    from .normalization import parse_date

    details = finding.get('details') or {}
    fields = set(details.get('fields', ()))
    periods = details.get('periods', ())
    if (finding.get('code') != 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
            or 'accommodationRequirement' not in fields
            or not fields <= {'accommodationRequirement', 'roomType'}
            or set(details.get('requirements', ())) != {'REQUIRED', 'NO_ROOM'}
            or len(periods) != 2):
        return False
    dates = [(parse_date(p.get('arrivalDate')), parse_date(p.get('departureDate'))) for p in periods]
    start, end = dates[0]
    return bool(start and end and start < end and dates[0] == dates[1])


def operative_stay_resolves(finding, people_by_key):
    """A reviewed date can resolve a same-need, non-segmented source conflict."""
    from .normalization import parse_date

    details = finding.get('details') or {}
    fields = set(details.get('fields', ()))
    requirements = details.get('requirements', ())
    if (finding.get('code') != 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
            or not fields or not fields <= {'arrivalDate', 'departureDate'}
            or len(requirements) != 2 or requirements[0] != requirements[1]):
        return False
    person = people_by_key.get(details.get('personKey'), {})
    start, end = (parse_date(person.get(field)) for field in ('arrivalDate', 'departureDate'))
    deviations = person.get('operativeAccommodationDeviations', {})
    return bool(start and end and start < end and fields <= set(person.get('operativeAccommodationFields', ()))
                and not any(deviations.get(field, {}).get('reviewRequired') for field in fields)
                and (requirements[0] == 'NO_ROOM' or person.get('operativeStayReviewed')))

def reviewed_accommodation_resolves(finding, people_by_key, commands, sections):
    """Use the same reviewed evidence during preview, save and final import."""
    if finding.get('code') not in {'IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'}:
        return False
    details = finding.get('details') or {}
    key = details.get('personKey')
    person = people_by_key.get(key, {})
    command = commands.get(key, {})
    if section_resolves(finding, sections) or operative_stay_resolves(finding, people_by_key):
        return True
    if (finding.get('code') == 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
            and set(details.get('fields', ())) <= {'arrivalDate', 'departureDate', 'roomType', 'sharedWithName', 'accommodationRequirement'}
            and person.get('operativeDispositionRetained')):
        return True
    if details.get('conflictKind') == 'PARTNER_WISH' and (
            person.get('accommodationRequirement') == 'NO_ROOM' and person.get('accommodationRequirementSource') == 'MANUAL'
            or 'sharedWithName' in person.get('operativeAccommodationFields', ())):
        return True
    return bool(command.get('sharedDeferral') and command.get('requirement') == 'UNRESOLVED'
                or command.get('sharedRequirementDecision') and is_shared_requirement_conflict(finding))


def requires_stay_clarification(finding):
    """A binary need conflict must not hide contradictory dates for that person."""
    details = finding.get('details') or {}
    return (finding.get('code') in {'IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'}
            and set(details.get('requirements', ())) == {'REQUIRED', 'NO_ROOM'}
            and bool({'arrivalDate', 'departureDate'} & set(details.get('fields', ()))))


def stay_section_proposal(person, rooms, sources, row_people, stay_issue):
    """Offer the existing segment model only for proven, disjoint source periods."""
    from .normalization import parse_date, normalize_string
    details = stay_issue['details']
    if (not person.get('confirmedOfficialLinkId') or details['requirements'] != ['REQUIRED', 'REQUIRED']
            or not set(details['fields']) <= {'arrivalDate', 'departureDate'} or len(rooms) != 2):
        return None
    periods = {(parse_date(p['arrivalDate']), parse_date(p['departureDate'])) for p in details['periods']}
    sections = []
    for room in rooms:
        keys = (room.get('person1Key'), room.get('person2Key'))
        refs = room.get('sourceRows', [])
        start, end = parse_date(room.get('checkInDate')), parse_date(room.get('checkOutDate'))
        if (len(refs) != 1 or None in keys or keys[0] == keys[1] or (start, end) not in periods
                or not start or not end or start >= end or normalize_string(room.get('roomType')) != 'double shared'):
            return None
        ref = refs[0]
        source = sources.get(ref['versionId'])
        peer = row_people.get(keys[1] if keys[0] == person['matchKey'] else keys[0])
        entry = next((row for row in person['sourceRows'] if row['versionId'] == ref['versionId']), None)
        if (not source or not peer or not entry or peer['nationCode'] != person['nationCode']
                or peer.get('sharedOfficialReview')):
            return None
        original = next((p for p in source['people'] if p['matchKey'] == person['matchKey']), {})
        original = original.get('entryAccommodationSource') or original
        from excel_import import _match_room_partner
        if original.get('sharedWithName') and not _match_room_partner(original['sharedWithName'], person['nationCode'], [peer]):
            return None
        family = source['replacementScope']['family']
        partner = f"{peer['firstname']} {peer['lastname']}"
        sections.append(dict(checkInDate=start.isoformat(), checkOutDate=end.isoformat(), roomType='Double shared',
            sharedWithName=partner, family=family, sourceVersionId=ref['versionId'], entryRow=entry['row'],
            roomRow=ref['row'], roomKey=room['sourceRowKey'], partnerKey=peer['matchKey']))
    sections.sort(key=lambda row: row['checkInDate'])
    if len({s['family'] for s in sections}) != 2 or sections[0]['checkOutDate'] > sections[1]['checkInDate']:
        return None
    return sections


def section_matches(saved, proposals):
    keys = ('family', 'checkInDate', 'checkOutDate', 'roomType', 'sharedWithName', 'partnerKey')
    def facts(rows):
        return sorted(tuple((row.get('sourceFacts') or row).get(key, '') for key in keys) for row in rows)
    source_rows = saved[0].get('reviewedSourceFacts') if saved else None
    source_rows = source_rows or [row for row in saved if row.get('sourceFacts')] or saved
    return len(source_rows) == 2 and facts(source_rows) == facts(proposals)


def section_resolves(issue, section_reviews):
    details = issue.get('details', {})
    sections = section_reviews.get(details.get('personKey'))
    if not sections:
        return False
    if issue['code'] in {'IMPORT_SHARED_STAY_SECTIONS', 'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS',
                         'ACCOMMODATION_REQUIREMENT_PARTNER_STAY'}:
        return True
    if issue['code'] != 'IMPORT_SHARED_ACCOMMODATION_CONFLICT':
        return False
    if details.get('conflictKind') == 'PARTNER_WISH':
        return True
    return details.get('conflictKind') == 'ROOM_PAIR' and all(
        any(ref['versionId'] == section['sourceVersionId'] and ref['row'] == section['roomRow'] for section in sections)
        for ref in details['roomSources'])


def sourced_stay_sections(sections, event_id, nation, key, origin):
    from uuid import NAMESPACE_URL, uuid5

    saved = [{k: value for k, value in section.items() if k != 'roomKey'} for section in sections]
    for section in saved:
        section['sourceFacts'] = {field: section[field] for field in
                                  ('family', 'checkInDate', 'checkOutDate', 'roomType', 'sharedWithName', 'partnerKey')}
        section.update(id=str(uuid5(NAMESPACE_URL, f"incoming:{event_id}:{nation}:{key}:{section['family']}")),
                       source=origin)
    return saved


def apply_reviewed_stay_sections(preview, context, rooms):
    from .identity import _find_existing_athlete
    from .normalization import parse_date

    proposed = preview.get('staySectionProposals', {})
    commands = preview.get('staySectionReviews', {})
    if not proposed:
        return {}, rooms
    people = {person['matchKey']: person for person in preview['people']}
    applied = {}
    for key, sections in proposed.items():
        person = people[key]
        existing = _find_existing_athlete(person, context.athlete_maps)
        old = existing.operative_stay_segments if existing else None
        saved = old or commands.get(key)
        # Exact joint source evidence already proves these disjoint stays.
        # Apply it only to new people without another staged decision.
        if (saved is None and existing is None and len(preview.get('submissionSources', {})) == 2
                and not any(key in preview.get(field, {}) for field in
                            ('operativeAccommodationOverrides', 'accommodationRequirementOverrides'))):
            saved = sourced_stay_sections(sections, context.event_id, person['nationCode'], key, 'IMPORT')
        if (not saved or (existing and not old and not can_defer_imported_requirement(existing))
                or not section_matches(saved, sections)
                or person['accommodationRequirement'] != 'REQUIRED'):
            continue
        applied[key] = sections
        person['_staySectionOriginal'] = {field: person.get(field) for field in
                                          ('arrivalDate', 'departureDate', 'sharedWithName', 'sourceOnlyPartner')}
        person.update(operativeStaySegments=saved, arrivalDate=parse_date(saved[0]['checkInDate']),
                      departureDate=parse_date(saved[-1]['checkOutDate']), sharedWithName=None,
                      sourceOnlyPartner=True)
    evidence = {section['roomKey'] for sections in applied.values() for section in sections}
    participants = {section['partnerKey'] for sections in applied.values() for section in sections}
    for key in participants:
        person = people[key]
        # Only the partner request relating to this exact Room List evidence is
        # withheld from operational pairing. Other accommodation stays are unchanged.
        if not any(key in (room.get('person1Key'), room.get('person2Key')) and room['sourceRowKey'] not in evidence for room in preview['rooms']):
            person['_staySectionOriginal'] = {field: person.get(field) for field in ('sharedWithName', 'sourceOnlyPartner')}
            person.update(sharedWithName=None, sourceOnlyPartner=True)
    return applied, [room for room in rooms if room.get('sourceRowKey') not in evidence] if evidence else rooms


def confirm_stay_sections(session, fresh, previous, key, context, username, reason, rows=None, *, events=None):
    import json
    from accommodation_requirements import validate_operative_stay_segments
    from models import db, ImportSessionEvent
    from .event_context import ImportValidationError
    from .identity import _find_existing_athlete
    from .workflow import require_submission_sources

    require_submission_sources(session, previous)
    sections = fresh.get('staySectionProposals', {}).get(key) if isinstance(key, str) else None
    if not sections or sections != previous.get('staySectionProposals', {}).get(key):
        raise ImportValidationError('STALE_PREVIEW', 'Abschnitte gehören nicht mehr zum aktuellen gemeinsamen Prüfstand.')
    person = next(p for p in fresh['people'] if p['matchKey'] == key)
    existing = _find_existing_athlete(person, context.athlete_maps)
    if (existing and (not can_defer_imported_requirement(existing) or existing.id in context.operative_accommodation)
            or any(key in previous.get(field, {}) for field in ('operativeAccommodationOverrides', 'accommodationRequirementOverrides'))):
        raise ImportValidationError('STAY_SECTION_REVIEW_BLOCKED',
            'Buchung, Unterkunftsentscheidung oder Genehmigung besteht. Abschnitte im Bestand separat prüfen.')
    old = previous.get('staySectionReviews', {}).get(key)
    if rows is None and old and section_matches(old, sections):
        return old
    saved = sourced_stay_sections(sections, session.event_id, session.nation, key, 'MANUAL')
    if rows is not None:
        source_facts = [section['sourceFacts'] for section in saved]
        # Unsaved source rows are addressed by their source family. Persisted
        # sections use their existing stable ID.
        ids_by_family = {section['family']: section['id'] for section in saved}
        if isinstance(rows, list):
            rows = [{**row, 'id': row.get('id') or ids_by_family.get(str(row.get('family')))}
                    if isinstance(row, dict) else row for row in rows]
        saved, error = validate_operative_stay_segments(rows, old or saved, person['roomType'], minimum=1)
        if error:
            raise ImportValidationError('STAY_SECTION_REVIEW_INVALID', error[0]['message'])
        for section in saved:
            section['reviewedSourceFacts'] = source_facts
    if saved == old:
        return old
    event = ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
        event_type='OPERATIVE_ACCOMMODATION_MANUAL', title='Getrennte FIS-Aufenthalte operativ bestätigt',
        description=json.dumps(dict(personKey=key, old=old or [], new=saved, reason=reason), ensure_ascii=False),
        username=username)
    if events is None: db.session.add(event)
    else: events.append(event)
    return saved
