"""Person-owned LOC accommodation demand; no quota-role classification."""
BOOKING_MESSAGE = 'Für diese Person bestehen Unterkunftszuweisungen. Bitte diese zuerst ausdrücklich entfernen.'
NO_ACCOMMODATION = frozenset({'NO_ROOM', 'NO_DISPO'})
REQUIREMENTS = NO_ACCOMMODATION | {'REQUIRED'}
NO_BOOKABLE_DEMAND = NO_ACCOMMODATION | {'UNRESOLVED'}
INVALID_REQUIREMENT = 'accommodationRequirement must be REQUIRED, NO_ROOM, NO_DISPO or null'
DEFERABLE_REQUIREMENT_ERRORS = frozenset({
    'ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT', 'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS',
    'ACCOMMODATION_REQUIREMENT_PARTNER_STAY',
})


NORMAL_REQUESTS = {'single', 'double', 'double shared', 'double alone', 'double single', 'appartment', 'apartment', 'ez', 'dz', 'ez / du', 'dz / du'}


class RequirementConflict(ValueError):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def requirement_projection(person):
    return {'accommodationRequirement': getattr(person, 'accommodation_requirement', None) or 'REQUIRED',
            'accommodationRequirementSource': getattr(person, 'accommodation_requirement_source', None) or 'DEFAULT'}


def has_bookings(person):
    from models import RoomBookingOccupant, RoomBooking
    if not person or not person.id:
        return False
    rows = RoomBookingOccupant.query.join(RoomBooking).filter(RoomBookingOccupant.athlete_id == person.id)
    if rows.filter(RoomBooking.event_id != person.event_id).first():
        from event_ownership_runtime import OperationalEventError
        raise OperationalEventError('Mixed-event booking relationship requires review')
    return bool(rows.filter(RoomBooking.event_id == person.event_id).first())


def ensure_no_bookings(person, requirement='NO_ROOM'):
    if has_bookings(person):
        raise RequirementConflict(f'{requirement}_HAS_BOOKINGS', BOOKING_MESSAGE)


def require_assignable(person):
    requirement = requirement_projection(person)['accommodationRequirement']
    if requirement in NO_BOOKABLE_DEMAND:
        from accommodation_split import SplitError
        label = {'NO_DISPO': 'Nicht einplanen', 'NO_ROOM': 'Kein Zimmer benötigt',
                 'UNRESOLVED': 'Unterkunftsbedarf offen'}[requirement]
        raise SplitError(f'{requirement}_ASSIGNMENT_FORBIDDEN', f'{label}. Unterkunftsbedarf zuerst ausdrücklich ändern.')


def source_requirement(values):
    normalized = {' '.join(str(v or '').split()).casefold() for v in values}
    evidence = ({'NO_ROOM'} if 'no room' in normalized else set()) | ({'REQUIRED'} if normalized & NORMAL_REQUESTS else set())
    return next(iter(evidence)) if len(evidence) == 1 else None, len(evidence) > 1


def accommodation_wish(requirement, room_type, partner):
    """Comparable operative wish; inactive room details have no meaning."""
    room = ' '.join((room_type or '').casefold().split())
    name = ' '.join((partner or '').replace(',', ' ').casefold().split())
    if partner and ',' in partner:
        last, first = partner.split(',', 1)
        name = ' '.join(f'{first} {last}'.casefold().split())
    return (requirement, room, name) if requirement == 'REQUIRED' else (requirement, '', '')


def resolve_requirement(existing, values, override=None):
    from imports.event_context import ImportValidationError
    current = requirement_projection(existing)
    proposed, contradictory = source_requirement(values)
    if override:
        if override['base'] != current:
            raise ImportValidationError('ACCOMMODATION_REQUIREMENT_STALE', 'Unterkunftsbedarf wurde zwischenzeitlich geändert. Bitte erneut prüfen.')
        value = override.get('requirement')
        if value not in REQUIREMENTS | {None}:
            raise ValueError(INVALID_REQUIREMENT)
        if value:
            return {**current, 'accommodationRequirement': value, 'accommodationRequirementSource': 'MANUAL'}, proposed, False
        if current['accommodationRequirement'] == 'UNRESOLVED':
            return current, None, True
        # Explicit release resumes source ownership; absent evidence remains conservative.
        imported = proposed or getattr(existing, 'accommodation_requirement_import_value', None)
        current = {'accommodationRequirement': imported or 'REQUIRED', 'accommodationRequirementSource': 'IMPORT' if imported else 'DEFAULT'}
    elif current['accommodationRequirement'] == 'UNRESOLVED':
        return current, None, True
    elif current['accommodationRequirementSource'] == 'MANUAL':
        return current, proposed, False
    if proposed:
        current = {'accommodationRequirement': proposed, 'accommodationRequirementSource': 'IMPORT'}
    return current, proposed, contradictory or proposed is None


def _room_list_requirement(person, room):
    """Prefer explicit room evidence only for a verified, identical stay."""
    source = person.get('entryAccommodationSource') or person
    if not (person.get('fisCode') or person.get('competitorId')) or source.get('sharedWithName'):
        return None
    entry = (person.get('arrivalDate'), person.get('departureDate'))
    stay = (room.get('checkInDate'), room.get('checkOutDate'))
    if not all(entry + stay):
        return None
    start, end = map(str, entry)
    if start >= end or (start, end) != tuple(map(str, stay)):
        return None
    return source_requirement([room.get('roomType')])[0]


def _stay_review(person, rooms):
    """Check whether the operative person's single date range can be used safely."""
    from imports.normalization import parse_date

    entry_start = parse_date(person.get('arrivalDate'))
    entry_end = parse_date(person.get('departureDate'))
    room_stays = []
    for room in rooms:
        start, end = parse_date(room.get('checkInDate')), parse_date(room.get('checkOutDate'))
        if start and end and start < end and source_requirement([room.get('roomType')])[0] == 'REQUIRED':
            room_stays.append((start, end, room))
    if not room_stays:
        return None
    room_stays.sort(key=lambda stay: stay[0])

    # A broader Entry List travel window must not bridge a gap in room evidence.
    covered_until = room_stays[0][1]
    for start, end, _ in room_stays[1:]:
        if start > covered_until:
            return ('ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS',
                    'Getrennte Room-List-Aufenthalte können nicht als ein Unterkunftszeitraum übernommen werden. Bitte Aufenthalte klären.')
        covered_until = max(covered_until, end)

    if entry_start and entry_end and entry_start < entry_end:
        for start, end, room in room_stays:
            if entry_end < start or end < entry_start:
                return ('ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS',
                        'Getrennte Aufenthalte in Entry List und Room List. Bitte den Unterkunftszeitraum vor Freigabe klären.')
            if (entry_end == start or end == entry_start) and (
                    room.get('person2Key') or room.get('sharedWithRawName') or person.get('sharedWithName')):
                return ('ACCOMMODATION_REQUIREMENT_PARTNER_STAY',
                        'Angrenzende Aufenthalte mit Zimmerpartner. Bitte die Zeiträume beider Personen vor Freigabe klären.')
    return None


def can_defer_imported_requirement(person, *, reopen=False):
    """A joint review may defer a source-owned decision without touching protected housing."""
    return (person.accommodation_requirement_source == 'IMPORT'
            and person.accommodation_requirement in {'REQUIRED', 'NO_ROOM', 'UNRESOLVED'}
            and not person.room_booking_memberships
            and (not person.fis_room_assignments_as_person1 or (
                reopen and person.accommodation_requirement == 'UNRESOLVED'
                and all(not (row.hotel_id or row.room_number or row.nightly_snapshot or row.person2_id or row.shared_with_raw_name)
                        for row in person.fis_room_assignments_as_person1)))
            and not person.fis_room_assignments_as_person2
            and not person.operative_stay_segments
            and not person.single_room_decision_id
            and not person.accommodation_rate_approval_id
            and person.accommodation_rate_source != 'MANUAL'
            and person.single_room_status != 'APPROVED_EXTRA'
            and not person.single_room_quota_exempt_reason)


def shared_deferral_participants(rooms, key):
    participants = {key}
    for room in rooms:
        members = {room.get('person1Key'), room.get('person2Key')} - {None}
        if key in members:
            participants.update(members)
    return participants


def apply_preview_requirements(people, rooms=(), overrides=None, *, read_context=None):
    from imports.identity import _build_existing_athlete_maps, _find_existing_athlete
    maps = read_context.athlete_maps if read_context is not None else _build_existing_athlete_maps()
    issues = []
    for person in people:
        existing = _find_existing_athlete(person, maps)
        current = requirement_projection(existing)
        override = (overrides or {}).get(person.get('matchKey'))
        deferred = person.get('unresolvedSourceAccommodation')
        can_decide = deferred and (existing is None or (
            person.get('deferredImportedPersonId') == existing.id
            and can_defer_imported_requirement(existing, reopen=True)))
        if override and override.get('requirement') == 'UNRESOLVED':
            replay = (override.get('sharedDeferralReplay') and existing is not None
                      and existing.accommodation_requirement == 'UNRESOLVED' and can_defer_imported_requirement(existing))
            if (existing is not None and not (replay or can_decide)) or override['base'] != current or not (person.get('fisCode') or person.get('competitorId')):
                from imports.event_context import ImportValidationError
                raise ImportValidationError('ACCOMMODATION_DEFERRAL_UNSAFE',
                    'Offene Unterkunft kann für diese Person nicht ohne Bestandsprüfung übernommen werden.')
            person.setdefault('entryAccommodationSource', {
                key: person.get(key) for key in ('roomType', 'sharedWithName', 'arrivalDate', 'departureDate')
            })
            if override.get('sharedDeferral'):
                person.update(arrivalDate=None, departureDate=None)
            person.update(accommodationRequirement='UNRESOLVED', accommodationRequirementSource='IMPORT',
                          importAccommodationRequirement=None, accommodationRequirementReviewRequired=True,
                          roomType=None, sharedWithName=None)
            continue
        if (can_decide and override and override.get('sharedRequirementDecision')
                and override['base'] == current and override.get('requirement') in {'REQUIRED', 'NO_ROOM'}):
            selected = override['requirement']
            room_type = person.get('unresolvedSourceRequiredRoomType')
            if selected == 'NO_ROOM' or (room_type and source_requirement([room_type])[0] == 'REQUIRED'):
                effective, _, _ = resolve_requirement(existing, [], override)
                person.update(effective, roomType=room_type if selected == 'REQUIRED' else None,
                              sharedWithName=None, sourceOnlyPartner=True, accommodationRequirementReviewRequired=False)
                continue
        allow_no_dispo = can_decide and override and override.get('requirement') in {None, 'NO_DISPO'}
        if (deferred or current['accommodationRequirement'] == 'UNRESOLVED') and override and not allow_no_dispo:
            from imports.event_context import ImportValidationError
            raise ImportValidationError('ACCOMMODATION_REQUIREMENT_UNRESOLVED',
                'Der Unterkunftsbedarf dieser Person wird nach dem Import im Athletendetail entschieden.')
        if deferred:
            if not can_decide:
                person.update(current)
                issues.append({'code': 'ACCOMMODATION_REQUIREMENT_EXISTING_PERSON',
                               'message': 'Offener Unterkunftsbedarf darf bestehende Personen nicht überschreiben.',
                               'details': {'personKey': person.get('matchKey')}})
            elif allow_no_dispo and override['requirement'] == 'NO_DISPO':
                effective, _, _ = resolve_requirement(existing, [], override)
                person.update(effective)
            else:
                person.update(accommodationRequirement='UNRESOLVED', accommodationRequirementSource='IMPORT')
            person['importAccommodationRequirement'] = None
            person['accommodationRequirementReviewRequired'] = person['accommodationRequirement'] == 'UNRESOLVED'
            continue
        related_rooms = [r for r in rooms if person.get('matchKey') in {r.get('person1Key'), r.get('person2Key')}]
        source = person.get('entryAccommodationSource') or person
        values = [source.get('roomType'), *(room.get('roomType') for room in related_rooms)]
        if (len(related_rooms) == 1 and source_requirement([values[0]])[0] == 'NO_ROOM'
                and _room_list_requirement(person, related_rooms[0]) == 'REQUIRED'):
            room = related_rooms[0]
            person.setdefault('entryAccommodationSource', {
                'row': person.get('rowNumber'), 'roomType': values[0],
                'arrivalDate': str(person['arrivalDate']), 'departureDate': str(person['departureDate']),
                'sharedWithName': person.get('sharedWithName'),
            })
            person['roomType'] = room['roomType']
            if room.get('person2Key'):
                other = 'person2Name' if room['person1Key'] == person['matchKey'] else 'person1Name'
                person['sharedWithName'] = room.get(other)
            values = values[1:]
        effective, proposed, review = resolve_requirement(existing, values, (overrides or {}).get(person.get('matchKey')))
        person.update(effective)
        booked = (existing and proposed == 'NO_ROOM' and (
            bool(existing.room_booking_memberships) if read_context is not None else has_bookings(existing)))
        if (booked and effective['accommodationRequirement'] == 'REQUIRED'
                and effective['accommodationRequirementSource'] == 'MANUAL'):
            # Keep original FIS evidence separate from the operational booking data.
            person.setdefault('entryAccommodationSource', {
                key: person.get(key) for key in ('roomType', 'sharedWithName', 'arrivalDate', 'departureDate')
            })
            person.setdefault('operativeAccommodationSource', operative_source_values(person))
            person.update(roomType=existing.room_type, sharedWithName=existing.shared_with_name,
                          arrivalDate=existing.arrival_date, departureDate=existing.departure_date)
        if existing and getattr(existing, 'operative_stay_segments', None):
            requested = {str(room.get('roomType') or '').strip().casefold() for room in related_rooms}
            if not requested:
                requested = {str(person.get('roomType') or '').strip().casefold()}
            if (effective['accommodationRequirement'] != existing.accommodation_requirement
                    or ('single' in requested) != ((existing.room_type or '').strip().casefold() == 'single')):
                issues.append({'code': 'ACCOMMODATION_REQUIREMENT_SEGMENTS_PROTECTED',
                    'message': 'Die neue Meldung ändert den Unterkunfts- oder EZ-Bedarf. Gespeicherte Aufenthaltsabschnitte zuerst prüfen.',
                    'details': {'personKey': person['matchKey']}})
        if effective['accommodationRequirement'] == 'UNRESOLVED':
            if person.get('roomType') or person.get('sharedWithName'):
                person.setdefault('entryAccommodationSource', {
                    'row': person.get('rowNumber'), 'roomType': person.get('roomType'),
                    'sharedWithName': person.get('sharedWithName'),
                })
            person.update(roomType=None, sharedWithName=None)
        person['importAccommodationRequirement'] = proposed
        person['accommodationRequirementReviewRequired'] = review
        release_ids = set((override or {}).get('releaseBookingIds', []))
        remaining_bookings = (any(str(item.room_booking_id) not in release_ids for item in existing.room_booking_memberships)
                              if read_context is not None and existing else has_bookings(existing))
        if person['accommodationRequirement'] == 'NO_ROOM' and remaining_bookings:
            issues.append({'code': 'ACCOMMODATION_REQUIREMENT_BOOKINGS', 'message': BOOKING_MESSAGE,
                           'details': {'personKey': person.get('matchKey')}})
        elif (source_requirement(values)[1] and effective['accommodationRequirementSource'] != 'MANUAL'
              and not (person['accommodationRequirement'] == 'UNRESOLVED' and existing
                       and can_defer_imported_requirement(existing))):
            issues.append({'code': 'ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT', 'message': 'Widersprüchliche Unterkunftswünsche in Entries und Room List.',
                           'details': {'personKey': person.get('matchKey')}})
        if person['accommodationRequirement'] not in NO_BOOKABLE_DEMAND:
            stay_issue = _stay_review(person, related_rooms)
            if stay_issue:
                code, message = stay_issue
                issues.append({'code': code, 'message': message,
                               'details': {'personKey': person.get('matchKey')}})
    return issues


def set_requirement(person, value, source):
    if value not in REQUIREMENTS | {'UNRESOLVED'} or source not in {'DEFAULT', 'IMPORT', 'MANUAL'}:
        raise ValueError('Invalid accommodation requirement/source')
    if value == 'NO_ROOM':
        ensure_no_bookings(person, value)
    person.accommodation_requirement = value
    person.accommodation_requirement_source = source


def legacy_candidates():
    from models import Athlete
    result = []
    from accommodation_scope import event_query
    for person in event_query(Athlete).order_by(Athlete.id).all():
        if ' '.join((person.room_type or '').split()).casefold() != 'no room':
            continue
        state = requirement_projection(person)
        result.append({'personId': person.id, 'name': f'{person.firstname} {person.lastname}', **state,
                       'eligible': state['accommodationRequirementSource'] == 'DEFAULT' and not has_bookings(person),
                       'hasBookings': has_bookings(person)})
    return result


def accommodation_metrics(people, coverage_by_id):
    unique = {str(p['personId']): p for p in people}
    required = {key: p for key, p in unique.items() if p.get('accommodationRequirement') not in NO_BOOKABLE_DEMAND}
    statuses = [coverage_by_id.get(key, {}).get('coverageStatus', 'UNASSIGNED') for key in required]
    no_dispo = sum(p.get('accommodationRequirement') == 'NO_DISPO' for p in unique.values())
    return {'accommodationPeopleRequired': len(required),
            'accommodationPeopleFullyAssigned': statuses.count('FULLY_ASSIGNED'),
            'accommodationPeoplePartiallyAssigned': statuses.count('PARTIALLY_ASSIGNED'),
            'accommodationPeopleOpen': sum(status != 'FULLY_ASSIGNED' for status in statuses),
            'noRoomPeople': sum(p.get('accommodationRequirement') == 'NO_ROOM' for p in unique.values()),
            **({'noDispoPeople': no_dispo} if no_dispo else {})}


def accommodation_room_requests(people, rooms):
    required = {p.get('matchKey') for p in people if p.get('accommodationRequirement') not in NO_BOOKABLE_DEMAND}
    return [room for room in rooms if required & {room.get('person1Key'), room.get('person2Key')}]


OPERATIVE_FIELDS = {'arrivalDate': 'arrival_date', 'departureDate': 'departure_date', 'roomType': 'room_type', 'sharedWithName': 'shared_with_name'}
OPERATIVE_AUDIT_CATEGORY = 'Operative Unterkunft'
OPERATIVE_ROOM_TYPES = {
    'single': 'Single', 'ez': 'Single', 'ez / du': 'Single',
    'double': 'Double', 'dz': 'Double', 'dz / du': 'Double',
    'double shared': 'Double shared', 'double alone': 'Double alone', 'double single': 'Double single',
    'apartment': 'Apartment', 'appartment': 'Apartment',
}


def operative_value(field, value):
    from datetime import date
    if field == 'sharedWithName':
        return ' '.join(value.split()) if isinstance(value, str) and len(value) <= 200 else None
    if field == 'roomType':
        return OPERATIVE_ROOM_TYPES.get(' '.join(value.casefold().split())) if isinstance(value, str) else None
    if isinstance(value, date):
        return value
    try:
        parsed = date.fromisoformat(value)
        return parsed if parsed.isoformat() == value else None
    except (TypeError, ValueError):
        return None


def partner_identity(value, nation, people):
    from excel_import import _match_room_partner
    partner = _match_room_partner(value, nation, people)
    return ('person', partner.get('existingAthleteId') or partner['matchKey']) if partner else ('text', (value or '').strip().casefold())


def operative_source_values(person):
    source = person.get('entryAccommodationSource') or person
    return {field: str(source[field]) if source.get(field) is not None else None for field in OPERATIVE_FIELDS}


def operative_source_evidence(person, rooms, shared_issues=()):
    fields = {'arrivalDate': 'checkInDate', 'departureDate': 'checkOutDate', 'roomType': 'roomType'}
    entry = person.get('operativeAccommodationSource') or operative_source_values(person)
    evidence = {field: sorted({str(value) for value in [entry[field], *(room.get(room_field) for room in rooms)]
                               if value is not None}) for field, room_field in fields.items()}
    key = person['matchKey']
    # A joint stay decision covers both source periods, including a source
    # without a Room List row. Neither sport may silently change after consent.
    periods = [period for issue in shared_issues if issue.get('details', {}).get('personKey') == key
               for period in issue['details'].get('periods', [])]
    for field in ('arrivalDate', 'departureDate'):
        evidence[field] = sorted(set(evidence[field]) | {str(period[field]) for period in periods if period.get(field)})
    partners = [entry.get('sharedWithName'), *person.get('sourcePartnerWishes', [])]
    partners.extend((room.get('person2Name') or room.get('sharedWithRawName'))
                    if room.get('person1Key') == key else room.get('person1Name') for room in rooms)
    evidence['sharedWithName'] = sorted({str(name) for name in partners if name})
    return evidence


def record_operative_accommodation(athlete, changes, username, *, revision=None, reason=''):
    """Persist reviewed field provenance atomically with the operational write."""
    from uuid import uuid4
    import json
    from models import db, AuditEvent
    from accommodation_scope import event_audit_refs
    if changes:
        db.session.add(AuditEvent(username=username or 'FIS Import', action='update',
            entity_type='athletes', entity_id=str(athlete.id), category=OPERATIVE_AUDIT_CATEGORY,
            activity='Operative Unterkunftsdaten geändert', request_id=str(uuid4()), method='PATCH',
            path=f'/api/athletes/{athlete.id}', entity_label=f'{athlete.firstname} {athlete.lastname}',
            entity_refs_json=event_audit_refs({'personId': str(athlete.id)}, owner=athlete.event_id),
            changes_json=json.dumps({'eventId': athlete.event_id, 'revisionId': revision,
                'reason': reason, 'operativeAccommodation': changes}, default=str, ensure_ascii=False)))


def apply_operative_accommodation(preview, people, rooms, context):
    """Overlay reviewed decisions on a separate room projection for quota and confirm."""
    from imports.identity import _find_existing_athlete
    commands = preview.get('operativeAccommodationOverrides', {})
    saved = context.operative_accommodation
    if not commands and not saved:
        return rooms, []
    by_person = {}
    for room in rooms:
        for key in {room.get('person1Key'), room.get('person2Key')} - {None}:
            by_person.setdefault(key, []).append(room)
    issues, adjusted, additions = [], {}, []
    for person in people:
        person.pop('operativeDispositionRetained', None)
        key = person['matchKey']
        existing = _find_existing_athlete(person, context.athlete_maps)
        persisted = saved.get(existing.id, {}) if existing else {}
        staged = commands.get(key, {})
        decisions = {**persisted, **staged}
        role = decisions.pop('officialFunction', None)
        if role and existing.function == role['new']:
            from imports.official_links import REVIEW_ROLES
            if person.get('function') not in (*REVIEW_ROLES, 'Official'):
                issues.append({'code': 'OPERATIVE_ACCOMMODATION_OFFICIAL_FUNCTION',
                    'message': 'Die neue FIS-Funktion gehört zu einer anderen Quotenkategorie.',
                    'details': {'personKey': key, 'field': 'officialFunction'}})
            person.setdefault('_operativeAccommodationOriginal', {})['function'] = person['function']
            person['function'] = role['new']
        if not decisions:
            continue
        source = person.setdefault('operativeAccommodationSource', operative_source_values(person))
        related = by_person.get(key, [])
        evidence = operative_source_evidence(person, related, preview.get('sharedAccommodationIssues', []))
        partner = decisions.get('sharedWithName')
        partner_ids = lambda values: {partner_identity(value, person['nationCode'], people) for value in values}
        if partner and partner_ids(partner.get('sourceEvidence', [])) != partner_ids(evidence['sharedWithName']):
            # A source submission is reviewed again in the composed draft, but
            # staging it must preserve the already imported manual wish.
            if preview.get('submissionSources') or 'sharedWithName' in staged:
                decisions.pop('sharedWithName')
        values = {}
        deviations = {}
        for field, decision in decisions.items():
            value = operative_value(field, decision['new'])
            values[field] = value
            reported = source.get(field)
            reported_values = evidence[field]
            same = (lambda other: partner_identity(value, person['nationCode'], people) == partner_identity(other, person['nationCode'], people)) if field == 'sharedWithName' else (lambda other: value == operative_value(field, other))
            if not same(reported) or any(not same(item) for item in reported_values):
                deviations[field] = {'source': ' / '.join(reported_values) or reported,
                    'reviewRequired': ((partner_ids(reported_values) != partner_ids(decision['sourceEvidence']) if field == 'sharedWithName' else reported_values != decision['sourceEvidence']) if 'sourceEvidence' in decision
                                       else (bool(decision.get('legacy')) or (decision['source'] is not None and
                                        operative_value(field, reported) != operative_value(field, decision['source']))))}
        person['operativeAccommodationDeviations'] = deviations
        person['operativeAccommodationFields'] = sorted(values)
        # A complete, current confirmation of the live disposition can retain
        # it despite conflicting source requests. Never infer it from bookings.
        person['operativeDispositionRetained'] = bool(existing and set(OPERATIVE_FIELDS) <= values.keys()
            and all(field in decisions and decisions[field].get('sourceEvidence') == evidence[field]
                    for field in OPERATIVE_FIELDS if field != 'sharedWithName')
            and not any(item['reviewRequired'] for item in deviations.values())
            and all(values[field] == getattr(existing, attribute) for field, attribute in OPERATIVE_FIELDS.items()
                    if field != 'sharedWithName')
            and (not values['sharedWithName'] or partner_identity(values['sharedWithName'], person['nationCode'], people)
                 == partner_identity(existing.shared_with_name, person['nationCode'], people))
            and person.get('accommodationRequirement') == requirement_projection(existing)['accommodationRequirement']
            and existing.arrival_date and existing.departure_date and existing.arrival_date < existing.departure_date)
        person.setdefault('_operativeAccommodationOriginal', {}).update({field: person.get(field) for field in values})
        person.update(values)
        if 'sharedWithName' in values:
            person['operativePartnerReviewOpen'] = not values['sharedWithName']
            # The correction is a wish only. Keep the original FIS room evidence.
            if existing and (existing.room_booking_memberships or existing.fis_room_assignments_as_person1
                             or existing.fis_room_assignments_as_person2):
                person['sharedWithName'] = existing.shared_with_name
            else:
                person['sharedWithName'] = values['sharedWithName'] or None
            for room in related:
                adjusted[id(room)] = {**room, 'sourceOnlyPartner': True}
            if values.keys() == {'sharedWithName'}:
                continue
        if person['accommodationRequirement'] in NO_BOOKABLE_DEMAND:
            continue
        paired = (any(r.get('person2Key') or r.get('sharedWithRawName') for r in related)
                  or bool(person.get('sharedWithName'))
                  or bool(staged.get('roomType') and existing and existing.shared_with_name))
        filling_missing_dates = bool(values) and all(
            field in {'arrivalDate', 'departureDate'} and not source.get(field) for field in values)
        if paired and 'sharedWithName' not in values and not filling_missing_dates:
            # Replaying a saved stay without changing either operational date
            # needs no new partner decision. Keep the shared source room as-is.
            if (existing and not staged and values and values.keys() <= {'arrivalDate', 'departureDate'}
                    and operative_value('arrivalDate', person.get('arrivalDate')) == existing.arrival_date
                    and operative_value('departureDate', person.get('departureDate')) == existing.departure_date
                    and existing.arrival_date and existing.departure_date
                    and existing.arrival_date < existing.departure_date):
                continue
            # Keep the original pairing intact. Never create a solo projection
            # by editing one member of a shared accommodation request.
            if staged or deviations:
                issues.append({'code': 'OPERATIVE_ACCOMMODATION_PARTNER',
                    'message': 'Der Zimmerwunsch ist mit einer weiteren Person verknüpft. Bitte gemeinsam klären.',
                    'details': {'personKey': key, 'field': 'roomType' if 'roomType' in values else 'departureDate'}})
            continue
        start, end = (operative_value(field, person.get(field)) for field in ('arrivalDate', 'departureDate'))
        changes_dates = bool({'arrivalDate', 'departureDate'} & values.keys())
        if changes_dates and start and end and start >= end:
            issues.append({'code': 'OPERATIVE_ACCOMMODATION_STAY',
                'message': 'Bitte eine gültige Anreise und eine spätere Abreise eingeben.',
                'details': {'personKey': key, 'field': 'arrivalDate' if not start else 'departureDate'}})
            continue
        if paired and filling_missing_dates:
            # One person's missing dates can be filled without changing the
            # Room List's shared request or the other person's dates.
            continue
        if 'roomType' in values and len(related) > 1 and not person['operativeDispositionRetained']:
            issues.append({'code': 'OPERATIVE_ACCOMMODATION_PARTNER',
                'message': 'Für diese Person sind mehrere Zimmerwünsche gemeldet. Bitte zuerst den Aufenthalt klären.',
                'details': {'personKey': key, 'field': 'roomType'}})
            continue
        if changes_dates and start and end and (len(related) <= 1 or person['operativeDispositionRetained']):
            person['operativeStayReviewed'] = True
        if len(related) == 1:
            room = related[0]
            operative_room = dict(adjusted.get(id(room), room))
            if 'arrivalDate' in values:
                operative_room['checkInDate'] = start
            if 'departureDate' in values:
                operative_room['checkOutDate'] = end
            if 'roomType' in values:
                operative_room['roomType'] = values['roomType']
            room_start = operative_value('arrivalDate', operative_room.get('checkInDate'))
            room_end = operative_value('departureDate', operative_room.get('checkOutDate'))
            if changes_dates and room_start and room_end and room_start >= room_end:
                issues.append({'code': 'OPERATIVE_ACCOMMODATION_STAY',
                    'message': 'Bitte Anreise und Abreise des Zimmerwunschs gemeinsam korrigieren.',
                    'details': {'personKey': key, 'field': 'departureDate' if 'arrivalDate' in values else 'arrivalDate'}})
                continue
            adjusted[id(room)] = operative_room
        elif not related and start and end and start < end and values.get('roomType'):
            additions.append({'person1Key': key, 'person2Key': None, 'person2Name': None, 'person1Name': f"{person['firstname']} {person['lastname']}",
                              'nationCode': person['nationCode'], 'roomType': values['roomType'],
                              'checkInDate': start, 'checkOutDate': end})
    return ([adjusted.get(id(r), r) for r in rooms] + additions if adjusted or additions else rooms), issues


def validate_operative_stay_segments(rows, old, base_room_type, *, bounds=None, minimum=2, allow_reset=False):
    from datetime import date
    from uuid import uuid4
    from accommodation_rates import validate_category
    from accommodation_coverage import booking_intervals_overlap

    if not isinstance(rows, list) or not (not rows and allow_reset or minimum <= len(rows) <= 30):
        return None, (dict(message=f'Bitte mindestens {minimum} und höchstens 30 Aufenthaltsabschnitte angeben.'), 400)
    old_by_id = {row['id']: row for row in old}
    known_ids = old_by_id.keys()
    seen_ids, parsed = set(), []
    def invalid_segment(index, field, message):
        return None, (dict(field=f'operativeStaySegments.{index}.{field}', message=message), 400)

    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            return invalid_segment(index, 'checkInDate', 'Aufenthaltsabschnitt ist ungültig.')
        dates = {}
        for field in ('checkInDate', 'checkOutDate'):
            try:
                dates[field] = date.fromisoformat(row.get(field))
            except (TypeError, ValueError):
                return invalid_segment(index, field, 'Bitte ein gültiges Datum angeben.')
        start, end = dates['checkInDate'], dates['checkOutDate']
        if bounds and (not bounds[0] or start < bounds[0]):
            return invalid_segment(index, 'checkInDate', 'Abschnitt darf nicht vor der operativen Anreise beginnen.')
        if end <= start:
            return invalid_segment(index, 'checkOutDate', 'Abreise muss nach der Anreise liegen.')
        if bounds and (not bounds[1] or end > bounds[1]):
            return invalid_segment(index, 'checkOutDate', 'Abschnitt darf nicht nach der operativen Abreise enden.')
        room_type = row.get('roomType')
        if (not isinstance(room_type, str) or not room_type
                or room_type not in {'Single', 'Double shared', 'Double alone', base_room_type}
                or source_requirement([room_type])[0] != 'REQUIRED'):
            return invalid_segment(index, 'roomType', 'Bitte einen gültigen Zimmertyp wählen.')
        partner = row.get('sharedWithName')
        if partner is not None and not isinstance(partner, str):
            return invalid_segment(index, 'sharedWithName', 'Bitte einen gültigen Zimmerpartnerwunsch angeben.')
        partner = (partner or '').strip()
        if len(partner) > 200 or partner and room_type != 'Double shared':
            return invalid_segment(index, 'sharedWithName',
                                   'Partnerwunsch nur im gemeinsamen Doppelzimmer und mit maximal 200 Zeichen angeben.')
        rate = row.get('accommodationRateCategory')
        if 'accommodationRateCategory' in row:
            try:
                rate = validate_category(rate)
            except ValueError:
                return invalid_segment(index, 'accommodationRateCategory', 'Bitte einen gültigen Unterkunftstarif wählen.')
        identity = row.get('id')
        if identity is not None and (not isinstance(identity, str) or identity not in known_ids or identity in seen_ids):
            return None, (dict(message='Aufenthaltsabschnitt wurde geändert. Bitte den Dialog erneut öffnen.'), 409)
        identity = identity or str(uuid4())
        if 'accommodationRateCategory' not in row:
            rate = old_by_id.get(identity, {}).get('accommodationRateCategory')
        seen_ids.add(identity)
        parsed.append((start, end, room_type, partner, identity, rate, index))
    parsed.sort()
    for previous, current in zip(parsed, parsed[1:]):
        if booking_intervals_overlap(previous[0], previous[1], current[0], current[1]):
            return invalid_segment(current[-1], 'checkInDate', 'Aufenthaltsabschnitte dürfen sich nicht überschneiden.')

    from app import _room_type_label
    if parsed and (any(_room_type_label(row[2]) == 'single' for row in parsed) != (_room_type_label(base_room_type) == 'single')
                   or any(row[2].strip().casefold() == 'single' for row in parsed) != ((base_room_type or '').strip().casefold() == 'single')):
        return None, (dict(message='Die Teilung darf den bestehenden Einzelzimmerbedarf nicht ändern. Bitte den Zimmertyp vor dem Teilen klären.'), 409)
    provenance = ('family', 'sourceVersionId', 'entryRow', 'roomRow', 'partnerKey', 'sourceFacts', 'reviewedSourceFacts')
    value = [dict({key: old_by_id.get(identity, {})[key] for key in provenance if key in old_by_id.get(identity, {})},
                  id=identity, checkInDate=start.isoformat(), checkOutDate=end.isoformat(),
                  roomType=room_type, sharedWithName=partner or None, source='MANUAL',
                  **({'accommodationRateCategory': rate} if rate else {}))
             for start, end, room_type, partner, identity, rate, _ in parsed]
    return value, None


def save_operative_stay_segments(athlete, data, official_change=None):
    from flask import g, jsonify
    from accommodation_mutations import lock_accommodation_writes
    from auth import current_user
    from models import db
    from routes.athletes import get_athlete, reported_accommodation_requests

    lock_accommodation_writes()
    db.session.refresh(athlete)
    old = athlete.operative_stay_segments or []
    if data.get('expectedStaySegments') != old:
        return jsonify(message='Aufenthaltsabschnitte wurden geändert. Bitte den Dialog erneut öffnen.'), 409
    if athlete.accommodation_requirement != 'REQUIRED':
        return jsonify(message='Unterkunftsbedarf bitte zuerst klären.'), 409
    ensure_no_bookings(athlete, 'ACCOMMODATION_STAY')
    if athlete.single_room_decision_id or athlete.single_room_status == 'APPROVED_EXTRA' or athlete.accommodation_rate_approval_id:
        return jsonify(message='Für diese Unterkunft besteht eine Genehmigung. Bitte zuerst die Genehmigung klären.'), 409

    prior_bounds = (athlete.arrival_date, athlete.departure_date)
    fields = ('arrivalDate', 'departureDate')
    bounds = prior_bounds
    if 'expectedStayDates' in data or any(field in data for field in fields):
        expected = {field: day.isoformat() if day else None for field, day in zip(fields, prior_bounds)}
        if data.get('expectedStayDates') != expected:
            return jsonify(message='Aufenthalt wurde geändert. Bitte den Dialog erneut öffnen.'), 409
        bounds = tuple(operative_value(field, data[field]) if field in data else day
                       for field, day in zip(fields, prior_bounds))
        if not all(bounds) or bounds[0] >= bounds[1] or not data['operativeStaySegments']:
            return jsonify(message='Bitte einen gültigen Gesamtaufenthalt mit Abschnitten angeben.'), 400

    value, error = validate_operative_stay_segments(data['operativeStaySegments'], old, athlete.room_type,
        bounds=bounds, allow_reset=bool(old))
    if error:
        return jsonify(error[0]), error[1]
    g.audit_snapshot = athlete.to_dict()
    sources = reported_accommodation_requests(athlete)
    revisions = sorted({row['reviewVersionId'] for row in sources if row.get('reviewVersionId')})
    changes = {}
    if value != old or bounds != prior_bounds:
        athlete.arrival_date, athlete.departure_date = bounds
        athlete.operative_stay_segments = value or None
        changes['staySegments'] = {'old': old, 'new': value, 'sourceRevisionIds': revisions}
        if bounds != prior_bounds:
            changes['staySegments'].update(oldStayDates=dict(zip(fields, prior_bounds)),
                                           newStayDates=dict(zip(fields, bounds)))
    if official_change:
        athlete.function = official_change['new']
        changes['officialFunction'] = official_change
    if changes:
        record_operative_accommodation(athlete, changes, getattr(current_user(), 'username', None),
            revision=revisions[0] if len(revisions) == 1 else None, reason=data.get('operativeReason', '').strip())
        db.session.commit()
    return get_athlete(athlete.id)
