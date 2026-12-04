"""Event-scoped import identities. Ambiguity is a blocker, never a merge."""
from models import Athlete
from .normalization import normalize_string, normalize_whitespace, canonical_fis_code
from .event_context import ImportValidationError, import_event_id


def build_name_key(lastname, firstname, nationcode=''):
    return '|'.join(normalize_string(v) for v in (lastname, firstname, nationcode))


def _build_existing_athlete_maps(athletes=None, *, event_id=None):
    event_id = import_event_id(event_id)
    if athletes is None:
        athletes = Athlete.query.filter_by(event_id=event_id).order_by(Athlete.id).all()
    maps = {'event_id': event_id, 'by_fis_code': {}, 'by_competitor_id': {}, 'by_name_key': {}}
    for athlete in athletes:
        if athlete.event_id != event_id:
            raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Personenindex enthält ein fremdes Event.')
        for kind, key in (
            ('by_fis_code', canonical_fis_code(athlete.fis_code)),
            ('by_competitor_id', normalize_whitespace(athlete.competitor_id)),
            ('by_name_key', build_name_key(athlete.lastname, athlete.firstname, athlete.nation_code)),
        ):
            if key:
                maps[kind].setdefault(key, []).append(athlete)
    return maps


def _find_existing_athlete(person_record, athlete_maps):
    def conflict(reason, candidates):
        incoming = dict(name=' '.join(str(person_record.get(k) or '') for k in ('firstname','lastname')).strip(),
            nation=person_record.get('nationCode'), fisCode=canonical_fis_code(person_record.get('fisCode')) or None,
            competitorId=normalize_whitespace(person_record.get('competitorId')) or None,
            row=person_record.get('rowNumber'))
        existing = [dict(id=p.id, name=f"{p.firstname} {p.lastname}", nation=p.nation_code,
            fisCode=canonical_fis_code(p.fis_code) or None, competitorId=normalize_whitespace(p.competitor_id) or None)
            for p in sorted({p.id:p for p in candidates}.values(), key=lambda p:str(p.id))]
        matched = sorted({field for p in existing for field in ('fisCode','competitorId') if incoming[field] and incoming[field]==p[field]}) or ['name']
        conflicts = sorted({field for p in existing for field in ('fisCode','competitorId') if incoming[field] and p[field] and incoming[field]!=p[field]})
        label = {'fisCode':'FIS-Code', 'competitorId':'Competitor-/Staff-ID', 'name':'exakter Name/Nation'}
        message = f"{reason} Import: {incoming['name']} (Zeile {incoming['row'] or '—'}, FIS {incoming['fisCode'] or '—'}, Staff {incoming['competitorId'] or '—'}). Treffer über {', '.join(label[k] for k in matched)}. "
        message += 'Bestand: ' + '; '.join(f"Person {p['id']} {p['name']} (FIS {p['fisCode'] or '—'}, Staff {p['competitorId'] or '—'})" for p in existing) + '. Keine automatische Zusammenführung.'
        raise ImportValidationError('IMPORT_IDENTITY_CONFLICT', message,
            event_id=athlete_maps.get('event_id'), details={
                'personKey': person_record.get('matchKey'), 'candidateIds': [p['id'] for p in existing],
                'incoming':incoming, 'candidates':existing, 'matchedBy':matched, 'conflictingIdentifiers':conflicts})
    if (person_record.get('eventId') is not None and athlete_maps.get('event_id') is not None
            and import_event_id(person_record['eventId']) != athlete_maps['event_id']):
        raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Person und Identitätsindex gehören zu verschiedenen Events.')
    fis = canonical_fis_code(person_record.get('fisCode'))
    staff = normalize_whitespace(person_record.get('competitorId'))
    candidates = []
    for kind, key in (('by_fis_code', fis), ('by_competitor_id', staff)):
        hits = athlete_maps[kind].get(key, []) if key else []
        if len(hits) > 1:
            conflict('Mehrdeutiger starker Identifier; manuelle Identitätsprüfung erforderlich.', hits)
        candidates.extend(hits)
    unique = {p.id: p for p in candidates}
    if len(unique) > 1:
        conflict('FIS-Code und Competitor-/Staff-ID verweisen auf verschiedene Personen.', candidates)
    if not unique:
        # Names are only evidence when complete, nation-scoped and unique.
        if not all(person_record.get(k) for k in ('lastname', 'firstname', 'nationCode')):
            return None
        hits = athlete_maps['by_name_key'].get(build_name_key(person_record['lastname'],
            person_record['firstname'], person_record['nationCode']), [])
        if len(hits) > 1:
            conflict('Mehrdeutiger Name innerhalb des Events und der Nation.', hits)
        candidates = hits
    if not candidates:
        return None
    person = candidates[0]
    if ((fis and person.fis_code and fis != canonical_fis_code(person.fis_code))
            or (staff and person.competitor_id and staff != normalize_whitespace(person.competitor_id))):
        conflict('Vorhandene starke Identität widerspricht den Importdaten.', [person])
    return person


def cancellation_is_source_only(entry, maps, source_family):
    """Keep a cancellation as evidence when its scope proves no local withdrawal."""
    if entry.get('supersededByActiveRow') is not None:
        return True
    staff_id = normalize_whitespace(entry.get('competitorId'))
    if (source_family not in {'Freestyle', 'Snowboard'} or not staff_id
            or entry.get('fisCode') or maps['by_competitor_id'].get(staff_id)):
        return False
    name = build_name_key(entry.get('lastname'), entry.get('firstname'), entry.get('nationCode'))
    candidates = maps['by_name_key'].get(name, [])
    if len(candidates) != 1:
        return False
    person = candidates[0]
    if (not person.competitor_id or person.fis_code or not normalize_string(person.function)
            or normalize_string(person.function) == 'athlete'):
        return False
    from competitions import competition_athlete_family
    families = {competition_athlete_family(c) for c in person.competitions}
    return bool(families) and families <= ({'Freestyle', 'Snowboard'} - {source_family})


def validate_people_identities(people, maps):
    seen, targets = {}, {}
    for person in people:
        for kind, value in (('fis', canonical_fis_code(person.get('fisCode'))),
                            ('staff', normalize_whitespace(person.get('competitorId')))):
            if not value:
                continue
            key = (kind, value)
            if key in seen:
                raise ImportValidationError('IMPORT_IDENTITY_CONFLICT',
                    f"Doppelter starker Identifier {kind} {value}: Zeilen {seen[key].get('rowNumber')} und {person.get('rowNumber')} ({person.get('firstname', '')} {person.get('lastname', '')}). Keine automatische Zusammenführung.", event_id=maps['event_id'], details={'identifier':kind,'value':value,'rows':[seen[key].get('rowNumber'),person.get('rowNumber')]})
            seen[key] = person
        existing = _find_existing_athlete(person, maps)
        if existing:
            if existing.id in targets:
                raise ImportValidationError('IMPORT_IDENTITY_CONFLICT',
                    'Mehrere Importzeilen passen zu derselben Person.', event_id=maps['event_id'])
            targets[existing.id] = person


def _index_people(people):
    by_name = {}
    by_name_no_nation = {}
    by_competitor_id = {}
    for person in people:
        key = build_name_key(person['lastname'], person['firstname'], person['nationCode'])
        by_name[key] = person if key not in by_name else None
        no_nation = build_name_key(person['lastname'], person['firstname'], '')
        by_name_no_nation[no_nation] = person if no_nation not in by_name_no_nation else None
        if person.get('competitorId'):
            key = str(person['competitorId'])
            by_competitor_id[key] = person if key not in by_competitor_id else None
    return {'by_name': by_name, 'by_name_no_nation': by_name_no_nation, 'by_competitor_id': by_competitor_id}
