"""Durable review state on existing ImportSessionVersion.preview_json."""
import json
from copy import deepcopy
from datetime import date, datetime
from models import db, ImportSessionVersion
from accommodation_requirements import REQUIREMENTS, can_defer_imported_requirement, requirement_projection, source_requirement
from .event_context import ImportValidationError, validate_session_event
from .read_context import ImportReadContext
from .change_plan import build_plan, verify_plan, encoded

DATE_FIELDS={'arrivalDate','departureDate','tvPictureDate','checkInDate','checkOutDate'}
DATETIME_FIELDS={'entryDate','lastUpdate','entriesSentDate'}


def versions_after_archive(session):
    """An explicit session close is a source boundary, never a history deletion."""
    closed = {h.version_id for h in session.history if h.event_type == 'ARCHIVED'}
    boundary = max((v.version for v in session.versions if v.id in closed), default=0)
    return [v for v in session.versions if v.version > boundary]


def submission_heads(session, preview_for=lambda version: json.loads(version.preview_json or "{}")):
    """Latest accepted source per mapped family, including invalid corrections.

    Review copies of a single submission remain that submission's current draft.
    Composed reviews never become source files. Cancellation is explicit and may
    expose the preceding source; an imported full replacement starts a new set.
    """
    heads = {}
    if session.status == 'ARCHIVED':
        return heads
    for version in sorted(versions_after_archive(session), key=lambda v: v.version):
        preview = preview_for(version)
        state = (preview.get('_workflow') or {}).get('state')
        if state == 'CANCELLED' or preview.get('submissionSources'):
            continue
        scope = preview.get('replacementScope') or {}
        if scope.get('kind') == 'FULL_NATION' and state == 'IMPORTED':
            heads.clear()
        if scope.get('kind') == 'SPORT_FAMILY':
            heads[scope['family']] = version
    return heads


def imported_submission_ids(session, preview_for=lambda version: json.loads(version.preview_json or "{}")):
    imported = {h.version_id for h in session.history if h.event_type=='IMPORTED'}
    for version in session.versions:
        preview = preview_for(version)
        if (preview.get('_workflow') or {}).get('state') == 'IMPORTED':
            imported.add(version.id)
            imported.update((preview.get('submissionSources') or {}).values())
    return imported


def submission_summary(session, *, heads=None):
    if heads is None:
        heads = submission_heads(session)
    imported=imported_submission_ids(session)
    result = []
    for family, version in sorted(heads.items()):
        preview = json.loads(version.preview_json or '{}')
        people = preview.get('people', [])
        pending = any(a.version_id == version.id and a.decision != 'APPROVED' for a in session.approvals)
        status = ('IMPORTED' if version.id in imported else 'DRAFT' if preview.get('errors') else
                  'WAITING_FOR_NATION' if pending else 'PROFESSIONALLY_REVIEWED')
        result.append(dict(family=family, versionId=str(version.id), version=version.version,
            people=len(people), athletes=sum((p.get('function') or '').lower() == 'athlete' for p in people),
            status=status, errors=len(preview.get('errors', []))))
    return result


def import_queue_rows(event_id, decision_id=None):
    """Return stored workflow facts for the queue, without loading preview bodies."""
    from collections import defaultdict
    from types import SimpleNamespace
    from sqlalchemy import case, cast, column, func, JSON, true
    from models import Athlete, ImportApproval, ImportSession, ImportSessionEvent

    session, version, history, approval = ImportSession, ImportSessionVersion, ImportSessionEvent, ImportApproval
    sessions = (db.session.query(session.id, session.nation, session.status, session.discipline,
                                 session.created_at, session.current_version_id, session.imported_at)
                .filter(session.event_id == event_id).order_by(session.created_at.desc()).all())
    if not sessions:
        return []

    unresolved_by_nation = dict(db.session.query(Athlete.nation_code, func.count(Athlete.id))
        .filter(Athlete.event_id == event_id, Athlete.accommodation_requirement == 'UNRESOLVED')
        .group_by(Athlete.nation_code).all())

    preview = func.json_to_record(cast(func.nullif(version.preview_json, ''), JSON)).table_valued(
        column('replacementScope', JSON), column('submissionSources', JSON),
        column('_workflow', JSON), column('errors', JSON), column('warnings', JSON), column('withheldPeople', JSON),
    ).render_derived(with_types=True).lateral()
    current = version.id == session.current_version_id
    versions = defaultdict(list)
    for row in db.session.query(
        version.id, version.session_id, version.version, version.uploaded_by, version.created_at,
        func.json_build_object('replacementScope', preview.c.replacementScope,
            'submissionSources', preview.c.submissionSources,
            '_workflow', func.json_build_object('state', preview.c._workflow['state'])).label('facts'),
        case((current, func.json_array_length(preview.c.errors))).label('errors'),
        case((current, func.json_array_length(preview.c.warnings))).label('warnings'),
        case((current, func.greatest(func.json_array_length(preview.c.withheldPeople),
            func.json_array_length(preview.c._workflow['plan']['people']['withheld'])))).label('withheld'),
    ).select_from(version).join(session, session.id == version.session_id).outerjoin(preview, true()).filter(session.event_id == event_id):
        versions[row.session_id].append(row)

    history_by_session, superseded = defaultdict(list), set()
    for row in db.session.query(history.session_id, history.version_id, history.approval_id, history.event_type).join(
            session, session.id == history.session_id).filter(session.event_id == event_id,
            history.event_type.in_(('ARCHIVED', 'IMPORTED', 'QUOTA_DECISION_REVISED_FROM'))):
        if row.event_type == 'QUOTA_DECISION_REVISED_FROM':
            superseded.add((row.session_id, row.approval_id))
        else:
            history_by_session[row.session_id].append(row)

    pending = defaultdict(int)
    for row in db.session.query(approval.session_id, approval.id).join(session, session.id == approval.session_id).filter(
            session.event_id == event_id, approval.version_id == session.current_version_id,
            approval.decision == 'PENDING', approval.approval_type != 'QUOTA_OFFICIALS_EXCEEDED',
            ~approval.description.startswith('Officials überschritten')):
        if (row.session_id, row.id) not in superseded:
            pending[row.session_id] += 1

    decision_session_id = None
    if decision_id:
        decision_session_id = db.session.query(approval.session_id).join(session, session.id == approval.session_id).filter(
            session.event_id == event_id, approval.id == decision_id).scalar()

    result = []
    for row in sessions:
        items = versions[row.id]
        current_version = next((item for item in items if item.id == row.current_version_id), None)
        state = SimpleNamespace(versions=items, history=history_by_session[row.id], status=row.status)
        heads = submission_heads(state, lambda item: item.facts) if row.status != 'CANCELLED' else {}
        imported = imported_submission_ids(state, lambda item: item.facts) if heads else set()
        result.append(dict(id=str(row.id), nation=row.nation, status=row.status, discipline=row.discipline,
            currentVersionId=str(row.current_version_id) if row.current_version_id is not None else None,
            version=current_version.version if current_version else 0,
            uploadedAt=(current_version.created_at if current_version else row.created_at).isoformat() + 'Z',
            uploadedBy=current_version.uploaded_by if current_version else '',
            errors=(current_version.errors or 0) if current_version else 0,
            warnings=(current_version.warnings or 0) if current_version else 0,
            pendingDecisions=pending[row.id], hasOpenSubmissions=any(item.id not in imported for item in heads.values()),
            hasWithheldPeople=bool(current_version and current_version.withheld),
            importedAt=row.imported_at.isoformat() + 'Z' if row.imported_at else None,
            unresolvedAccommodationCount=unresolved_by_nation.get(row.nation, 0),
            **({'matchesDecision': True} if row.id == decision_session_id else {})))
    return result


def merge_submission_previews(versions, *, consistency_only=False, read_context=None, read_only=False, allow_unresolved=None, copy_result=True):
    """Compose parsed sources; reuse the existing exact identity matcher.

    No live writes, quota decisions or date/room guessing happen here. Source
    provenance survives canonical person/room keys and overlapping row numbers.
    Callers using copy_result=False must treat the returned preview as read-only.
    """
    from types import SimpleNamespace
    from .identity import _build_existing_athlete_maps, _find_existing_athlete
    from .normalization import normalize_string, parse_date
    from quota_service import normalize_gender
    from .change_plan import digest
    if not versions:
        raise ImportValidationError('IMPORT_REVIEW_REQUIRED', 'Mindestens eine aktuelle Teilmeldung auswählen.')
    context=read_context or ImportReadContext(versions[0].session.event_id)
    if context.event_id!=versions[0].session.event_id:
        raise ImportValidationError('IMPORT_EVENT_MISMATCH','Fremder Kontext für die Teilmeldungen.')
    cache_key = (tuple(sorted((v.id, v.preview_json) for v in versions)), consistency_only,
                 read_only, allow_unresolved)
    if cache_key in context.merged_previews:
        cached = context.merged_previews[cache_key]
        return deepcopy(cached) if copy_result else cached
    sources = [(v, load_version_preview(v, read_context=context)) for v in sorted(
        versions,key=lambda v:(json.loads(v.preview_json).get('replacementScope',{}).get('family',''),v.id))]
    withheld = []
    if len(sources) == 2:
        from .identity import build_name_key
        from .normalization import canonical_fis_code, normalize_whitespace

        names, fis_ids, staff_ids = set(), set(), set()
        for version, source in sources:
            for error in source.get('errors', []):
                details = error.get('details', {})
                if error['code'] != 'ENTRY_DUPLICATE_PERSON' or not details.get('identityEvidence'):
                    continue
                for name, fis, staff, _ in details['identityEvidence']:
                    if name:
                        names.add(name)
                    if fis:
                        fis_ids.add(fis)
                    if staff:
                        staff_ids.add(staff)
                withheld.append(dict(versionId=version.id, family=source['replacementScope']['family'],
                    row=details['row'], previousRow=details['previousRow'], groupKey=details['personKey'], reason='Mehrdeutige Personenmeldung',
                    sourceValues=details['sourceValues']))

        if withheld:
            for version, source in sources:
                excluded = [p for p in source['people'] if
                    build_name_key(p['lastname'], p['firstname'], p['nationCode']) in names
                    or canonical_fis_code(p.get('fisCode')) in fis_ids
                    or normalize_whitespace(p.get('competitorId')) in staff_ids]
                keys = {p['matchKey'] for p in excluded}
                source['people'] = [p for p in source['people'] if p['matchKey'] not in keys]
                source['rooms'] = [room for room in source['rooms']
                    if not keys.intersection((room.get('person1Key'), room.get('person2Key')))]
                source['errors'] = [error for error in source.get('errors', []) if
                    not (error['code'] == 'ENTRY_DUPLICATE_PERSON' and error.get('details', {}).get('identityEvidence'))]
                for person in excluded:
                    row = person.get('sourceRowNumber', person['rowNumber'])
                    original = next((entry for entry in withheld if entry['versionId'] == version.id
                                     and entry.get('previousRow') == row), None)
                    if original:
                        original['person'] = person
                    else:
                        withheld.append(dict(versionId=version.id, family=source['replacementScope']['family'],
                            row=row, groupKey=person['matchKey'],
                            reason='Identität der Personenmeldung nicht eindeutig', person=person))
    from excel_import import apply_preview_rates, apply_preview_requirements, apply_single_room_quota_exemptions, _match_room_partner
    from .official_links import source_view, proposals, issue_proposal, field_reviews, shared_field_review
    for version,source in sources:
        candidates=proposals(source.get('people',[]),(source.get('replacementScope') or {}).get('family'),version.session,context)
        if candidates:
            if read_only:
                raise ImportValidationError('OFFICIAL_IDENTITY_REVIEW_REQUIRED',
                    'Mögliche identische Officials benötigen eine geprüfte Zuordnung.')
            issue_proposal(version.session,candidates)
    sources=[(v,source_view(s,(s.get('replacementScope') or {}).get('family'),context)) for v,s in sources]
    shared_issues=[]
    official_issues = []
    reviews = field_reviews(versions[0].session) if len(sources) == 2 else {}
    unresolved_warnings=[]
    allow_unresolved = not consistency_only if allow_unresolved is None else allow_unresolved
    imported=imported_submission_ids(versions[0].session)
    prior_unresolved_keys = None
    prior_deferred_commands = {}
    prior_requirement_decisions = {}

    def unchanged_unresolved_keys():
        # Only a previously imported joint snapshot can establish that these
        # exact files carried the same exception for this person.
        by_id = {v.id: v for v in versions_after_archive(versions[0].session)}
        current_hashes = {v.source_hash for v, _ in sources}
        if None in current_hashes or len(current_hashes) != len(sources):
            return set()
        keys = set()
        for version_id in sorted(imported & by_id.keys(), reverse=True):
            facts = json.loads(by_id[version_id].preview_json or '{}')
            if (facts.get('_workflow') or {}).get('state') != 'IMPORTED':
                continue
            source_ids = list((facts.get('submissionSources') or {}).values())
            if (len(source_ids) != len(sources) or any(i not in by_id for i in source_ids)
                    or {by_id[i].source_hash for i in source_ids} != current_hashes):
                break
            prior_deferred_commands.update({key: command for key, command in facts.get('accommodationRequirementOverrides', {}).items()
                                            if command.get('sharedDeferral') and command.get('requirement') == 'UNRESOLVED'})
            prior_requirement_decisions.update({key: command for key, command in facts.get('accommodationRequirementOverrides', {}).items()
                                                if command.get('sharedRequirementDecision')})
            keys.update(p['matchKey'] for p in facts.get('people', []) if p.get('unresolvedSourceAccommodation'))
            if keys or prior_deferred_commands or prior_requirement_decisions:
                break
        return keys

    def protected_accommodation(existing, start, end):
        """True when this review can retain, but must not rewrite, live housing."""
        return bool(existing and existing.arrival_date == start and existing.departure_date == end and (
            existing.accommodation_requirement_source == 'MANUAL'
            or existing.room_booking_memberships
            or existing.single_room_decision_id
            or existing.accommodation_rate_approval_id
            or existing.accommodation_rate_source == 'MANUAL'
            or existing.single_room_status == 'APPROVED_EXTRA'
            or existing.single_room_quota_exempt_reason
        ))

    def compatible_partner(person, source, start, end, *, identical=False, importing_remaining=False):
        key = person['matchKey']
        rooms = [r for r in source.get('rooms', []) if key in (r.get('person1Key'), r.get('person2Key'))]
        paired = [r for r in rooms if r.get('person2Key') or r.get('sharedWithRawName')]
        if not paired:
            return not person.get('sharedWithName') and all(
                (parse_date(r.get('checkInDate')), parse_date(r.get('checkOutDate'))) == (start, end) for r in rooms)
        if len(rooms) != len(paired) or len(paired) > 2 or normalize_string(person.get('roomType')) != 'double shared':
            return False
        room = paired[0]
        members = [next((p for p in source['people'] if p['matchKey'] == room.get(field)), None)
                   for field in ('person1Key', 'person2Key')]
        if not all(members) or members[0]['matchKey'] == members[1]['matchKey']:
            return False
        people_by_key = {member['matchKey']: member for member in members}
        periods = {member['matchKey']: (parse_date(member.get('arrivalDate')), parse_date(member.get('departureDate')))
                   for member in members}
        if (periods[key] != (start, end) or any(not first or not last or first >= last for first, last in periods.values())
                or max(first for first, _ in periods.values()) >= min(last for _, last in periods.values())):
            return False
        staggered = len(set(periods.values())) > 1

        # A Room List row dates its primary person. Partner dates, when
        # reported, refer to the partner's own stay, even when it differs.
        primary_keys = set()
        for row in paired:
            primary, partner = row.get('person1Key'), row.get('person2Key')
            if ({primary, partner} != people_by_key.keys() or primary in primary_keys
                    or normalize_string(row.get('roomType')) != 'double shared'
                    or _match_room_partner(row.get('sharedWithRawName'), person['nationCode'], source['people']) is not people_by_key[partner]
                    or (parse_date(row.get('checkInDate')), parse_date(row.get('checkOutDate'))) != periods[primary]
                    or any(row.get(field) and parse_date(row[field]) != expected
                           for field, expected in zip(('sharedArrivalSource', 'sharedDepartureSource'), periods[partner]))):
                return False
            primary_keys.add(primary)

        for member, other in (members, members[::-1]):
            member_key = member['matchKey']
            evidence = member.get('entryAccommodationSource') or member
            named = evidence.get('sharedWithName')
            if (member['nationCode'] != person['nationCode']
                    or not (member.get('fisCode') or member.get('competitorId'))
                    or normalize_string(evidence.get('roomType')) != 'double shared'
                    or (named and _match_room_partner(named, person['nationCode'], source['people']) is not other)
                    or (staggered and member_key not in primary_keys and not named
                        and not (room.get('sharedArrivalSource') and room.get('sharedDepartureSource')))
                    or member_key in source.get('accommodationRequirementOverrides', {})
                    or any(r not in paired and member_key in (r.get('person1Key'), r.get('person2Key')) for r in source['rooms'])):
                return False
            existing = _find_existing_athlete(member, context.athlete_maps)
            if existing and staggered:
                member_start, member_end = periods[member_key]
                if identical and protected_accommodation(existing, member_start, member_end):
                    continue
                if ((existing.arrival_date, existing.departure_date) != periods[member_key]
                        or not (identical or (importing_remaining and member_key in imported_keys))
                        or not can_defer_imported_requirement(existing)):
                    return False
            elif existing and not (
                    (identical and not existing.room_booking_memberships and not existing.single_room_decision_id
                     and not existing.accommodation_rate_approval_id)
                    or (importing_remaining and member_key in imported_keys and can_defer_imported_requirement(existing))
                    or protected_accommodation(existing, start, end)):
                return False
        return True

    def project_source(people,version,source):
        for person in people:
            person.update(person.pop('_operativeAccommodationOriginal', {}))
        if version.id in imported:
            source.pop('operativeAccommodationOverrides', None)
            source.pop('accommodationRateOverrides',None)
            source.pop('accommodationRequirementOverrides',None)
        imported_source=version.id in imported
        apply_preview_rates(people,None if imported_source else source.get('accommodationRateOverrides'),read_context=context)
        original_rooms = [(evidence.get('roomType'), evidence.get('sharedWithName'))
                          for p in people for evidence in (p.get('entryAccommodationSource') or p,)]
        apply_preview_requirements(people,source['rooms'],None if imported_source else source.get('accommodationRequirementOverrides'),read_context=context)
        for p, (room_type, partner_name) in zip(people, original_rooms):
            if p['accommodationRequirement'] == 'UNRESOLVED':
                p.update(roomType=room_type, sharedWithName=partner_name)
        apply_single_room_quota_exemptions(people,event_id=context.event_id,read_context=context)
    if not consistency_only:
        for version,source in sources:project_source(source['people'],version,source)
    imported_keys = {p['matchKey'] for version, source in sources if version.id in imported for p in source['people']}
    result = deepcopy(sources[0][1])
    people, rooms, aliases, records, partner_checks = [], [], {}, [], []
    source_only_keys = set()
    critical = ('firstname','lastname','nationCode','gender','function','arrivalDate','departureDate',
                'roomType','accommodationRequirement','accommodationRateCategory','singleRoomQuotaExemptReason')
    def conflict_source(version, source, person, fields):
        return {'family': source['replacementScope']['family'], 'versionId': version.id,
                'row': person.get('sourceRowNumber', person.get('rowNumber')),
                'values': {field: person.get(field) for field in fields}}

    def person_conflict(target, incoming, prior_version, prior_source, version, source, fields):
        if 'function' in fields and {'arrivalDate', 'departureDate'}.intersection(fields):
            next_action = ('Official-Funktion und Aufenthaltsdaten getrennt mit der Nation klären. '
                           'Die Funktion ist für die Quotenberechnung relevant. '
                           'Korrigierte Teilmeldungen erneut gemeinsam prüfen.')
        elif 'function' in fields:
            next_action = ('Official-Funktion mit der Nation klären; die Funktion ist für die Quotenberechnung relevant. '
                           'Korrigierte Teilmeldung erneut prüfen.')
        else:
            next_action = ('Widersprüchliche Angaben mit der Nation klären und korrigierte Teilmeldung erneut prüfen. '
                           'Keine automatische Übernahme.')
        return {'personKey': target['matchKey'], 'personName': f"{target['firstname']} {target['lastname']}",
                'fields': fields, 'sourceRows': target['sourceRows'] + incoming['sourceRows'],
                'sources': [conflict_source(prior_version, prior_source, target, fields),
                            conflict_source(version, source, incoming, fields)],
                'nextAction': next_action}

    def comparable(person, field):
        return normalize_gender(person.get(field)) if field=='gender' else normalize_string(str(person.get(field) or ''))
    for version, source in sources:
        for original in source.get('people', []):
            incoming = deepcopy(original)
            incoming['sourceRows'] = [{'versionId':version.id,'version':version.version,'row':original.get('sourceRowNumber',original.get('rowNumber'))}]
            incoming['roomListHasNoData'] = source.get('roomListHasNoData',False)
            maps = _build_existing_athlete_maps(records,event_id=source['eventId'])
            match = _find_existing_athlete(incoming,maps)
            target = people[match.index] if match else None
            if target is not None:
                if consistency_only:
                    prior_version,prior_source=next((v,s) for v,s in sources if v.id==target['sourceRows'][0]['versionId'])
                    project_source([target],prior_version,prior_source)
                    project_source([incoming],version,source)
                from .shared_accommodation import harmonize_missing,issue
                prior_version,prior_source=next((v,s) for v,s in sources if v.id==target['sourceRows'][0]['versionId'])
                left,right=harmonize_missing(target,incoming,prior_source,source)
                target['sourcePartnerWishes'] = sorted({wish for wish in (
                    target.get('sharedWithName'), incoming.get('sharedWithName')) if wish})
                if target.get('sharedWithName') and incoming.get('sharedWithName') and normalize_string(target['sharedWithName'])!=normalize_string(incoming['sharedWithName']):
                    partner_checks.append((prior_version.id, target['matchKey'], version.id, original['matchKey']))
                conflicts = [field for field in critical if comparable(target,field) != comparable(incoming,field)
                             and not (field in {'roomType','sharedWithName'} and (not target.get(field) or not incoming.get(field)))]
                if left and right and left!=right and 'accommodationRequirement' not in conflicts:conflicts.append('accommodationRequirement')
                linked=target.get('confirmedOfficialLinkId') or incoming.get('confirmedOfficialLinkId')
                # These two roles use the same Officials quota classification.
                # Preserve the source roles; do not promote one to the shared person.
                shared_official_function = None
                if (linked and 'function' in conflicts and not {'firstname', 'lastname', 'nationCode', 'gender',
                        'arrivalDate', 'departureDate'}.intersection(conflicts)
                        and {comparable(p, 'function') for p in (target, incoming)} == {'nsa coach', 'nsa professional'}):
                    existing = _find_existing_athlete(target, context.athlete_maps)
                    if existing is None or normalize_string(existing.function) in {'official', 'nsa coach', 'nsa professional'}:
                        shared_official_function = existing.function if existing else 'Official'
                        conflicts.remove('function')
                review_fields = {'function', 'arrivalDate', 'departureDate'}
                has_review = any((target['matchKey'], field) in reviews for field in ('function', 'stay'))
                if len(sources) == 2 and set(conflicts) <= review_fields and (
                        has_review or ('function' in conflicts and (linked or {'arrivalDate', 'departureDate'}.intersection(conflicts)))):
                    existing = _find_existing_athlete(target, context.athlete_maps)
                    review = shared_field_review(target, incoming, prior_version, version, prior_source, source,
                                                 existing, reviews, context.operative_accommodation)
                    if review:
                        target['sharedOfficialReview'] = review
                        pending = []
                        for field, decision in review['fields'].items():
                            keys = ('function',) if field == 'function' else ('arrivalDate', 'departureDate')
                            conflicts = [key for key in conflicts if key not in keys]
                            if not decision['decision']:
                                pending.extend(keys)
                            elif field == 'function':
                                shared_official_function = decision['decision']['value']
                            else:
                                target.update({key: parse_date(value) for key, value in decision['decision']['value'].items()})
                        if pending:
                            details = person_conflict(target, incoming, prior_version, prior_source, version, source, pending)
                            details['nextAction'] = 'Offene Felder einzeln im Personendialog prüfen.'
                            official_issues.append(dict(code='IMPORT_SHARED_PERSON_CONFLICT', details=details,
                                message='Official-Funktion oder Aufenthalt ausdrücklich prüfen.'))
                    elif has_review:
                        raise ImportValidationError('IMPORT_SHARED_PERSON_CONFLICT',
                            'Eine frühere Official-Entscheidung passt nicht mehr zur Quellenidentität. Erneut gemeinsam prüfen.')
                housing={'roomType','accommodationRequirement','arrivalDate','departureDate'}
                can_defer = False
                retained_decision = None
                deferred_imported_id = None
                if (allow_unresolved and conflicts and set(conflicts) <= {'roomType', 'accommodationRequirement'}
                        and {left, right} == {'REQUIRED', 'NO_ROOM'}
                        and all(source_requirement([(p.get('entryAccommodationSource') or p).get('roomType')])[0] == requirement
                                for p, requirement in ((target, left), (incoming, right)))):
                    strong_identity = linked or any(target.get(key) and target[key] == incoming.get(key)
                                                    for key in ('fisCode', 'competitorId'))
                    agreed_start, agreed_end = parse_date(target.get('arrivalDate')), parse_date(target.get('departureDate'))
                    if strong_identity and agreed_start and agreed_end and agreed_start < agreed_end:
                        existing, other = (_find_existing_athlete(p, context.athlete_maps) for p in (target, incoming))
                        same_person = existing is not None and other is not None and existing.id == other.id
                        if same_person and not existing.room_booking_memberships:
                            if prior_unresolved_keys is None:
                                prior_unresolved_keys = unchanged_unresolved_keys()
                        identical = bool(same_person and prior_unresolved_keys and target['matchKey'] in prior_unresolved_keys
                                         and not existing.room_booking_memberships)
                        imported_requirement = (left if prior_version.id in imported and version.id not in imported
                                                else right if version.id in imported and prior_version.id not in imported else None)
                        importing_remaining = bool(
                            same_person and not identical and imported_requirement
                            and (
                                existing.accommodation_requirement == existing.accommodation_requirement_import_value == imported_requirement
                                or (existing.accommodation_requirement == 'UNRESOLVED'
                                    and existing.accommodation_requirement_import_value is None)
                            )
                            and can_defer_imported_requirement(existing)
                            and existing.arrival_date == agreed_start and existing.departure_date == agreed_end
                        )
                        protected = same_person and protected_accommodation(existing, agreed_start, agreed_end)
                        if protected:
                            retained_decision = existing
                        else:
                            safe_conflict = all(
                                p['matchKey'] not in facts.get('accommodationRequirementOverrides', {})
                                and compatible_partner(p, facts, agreed_start, agreed_end, identical=identical, importing_remaining=importing_remaining)
                                for p, facts in ((target, prior_source), (incoming, source))
                            )
                            can_defer = safe_conflict and ((existing is None and other is None) or importing_remaining)
                            if can_defer and importing_remaining:
                                deferred_imported_id = existing.id
                            if safe_conflict and identical and existing and (
                                (existing.accommodation_requirement_source == 'MANUAL' and existing.accommodation_requirement in REQUIREMENTS)
                                or existing.accommodation_requirement == 'UNRESOLVED'
                            ):
                                retained_decision = existing
                if can_defer or retained_decision is not None:
                    source_only_keys.add(target['matchKey'])
                if can_defer or (retained_decision is not None and retained_decision.accommodation_requirement == 'UNRESOLVED'):
                    warning = issue(target, incoming, conflicts, left, right)
                    warning['code'] = 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED'
                    warning['message'] = 'Person kann importiert werden. Unterkunftsbedarf bleibt offen; Disposition erst nach Entscheidung im Athletendetail.'
                    unresolved_warnings.append(warning)
                    if deferred_imported_id is not None:
                        target['deferredImportedPersonId'] = deferred_imported_id
                    required_source = target if left == 'REQUIRED' else incoming
                    required_type = (required_source.get('entryAccommodationSource') or required_source).get('roomType')
                    target.update(
                        unresolvedSourceAccommodation=can_defer, unresolvedSourceRequiredRoomType=required_type,
                        accommodationRequirement="UNRESOLVED",
                        roomType=None, sharedWithName=None,
                    )
                elif retained_decision is not None:
                    target.update(accommodationRequirement=retained_decision.accommodation_requirement,
                        accommodationRequirementSource=retained_decision.accommodation_requirement_source,
                        roomType=retained_decision.room_type, sharedWithName=retained_decision.shared_with_name)
                elif conflicts and linked and set(conflicts)<=housing:
                    shared_issues.append(issue(target,incoming,conflicts,left,right))
                elif conflicts:
                    raise ImportValidationError('IMPORT_SHARED_PERSON_CONFLICT', 'Widersprüchliche Personen-, Aufenthalts- oder Zimmerangaben in den Teilmeldungen.',
                        details=person_conflict(target, incoming, prior_version, prior_source, version, source, conflicts))
                if shared_official_function is not None:
                    target['function'] = shared_official_function
                for field in ('fisCode','competitorId','roomType','sharedWithName'):
                    if not target.get(field) and not ((can_defer or retained_decision is not None) and field in {'roomType', 'sharedWithName'}):
                        target[field]=incoming.get(field)
                for field in ('competitionIds','competitionImportCodes','affirmativeWscColumns'):
                    target[field]=sorted(set(target.get(field,[]))|set(incoming.get(field,[])),key=str)
                target['sourceRows'] += incoming['sourceRows']
                if linked:
                    target['confirmedOfficialLinkId']=linked
                    target['sourceIdentities']=target.get('sourceIdentities',[])+incoming.get('sourceIdentities',[])
                target['roomListHasNoData'] &= incoming['roomListHasNoData']
            else:
                target=incoming;people.append(target)
            aliases[version.id,original['matchKey']]=target['matchKey']
            records=[SimpleNamespace(id=p['matchKey'],index=i,event_id=source['eventId'],fis_code=p.get('fisCode'),
                competitor_id=p.get('competitorId'),firstname=p['firstname'],lastname=p['lastname'],nation_code=p['nationCode']) for i,p in enumerate(people)]
    def partner(version_id, key):
        source=next(s for v,s in sources if v.id==version_id)
        for room in source.get('rooms',[]):
            members=[room.get('person1Key'),room.get('person2Key')]
            if key in members:
                other=next((member for member in members if member and member!=key),None)
                if other:return aliases.get((version_id,other))
        return None
    for left,left_key,right,right_key in partner_checks:
        if partner(left,left_key) is None or partner(left,left_key)!=partner(right,right_key):
            shared_issues.append(dict(code='IMPORT_SHARED_ACCOMMODATION_CONFLICT',
                message='Zimmerpartnerangaben unterscheiden sich zwischen den Quellen; Klärung erforderlich.',
                details={'personKey': aliases[(left, left_key)], 'conflictKind': 'PARTNER_WISH'}))
    room_for_person, by_signature = {}, {}
    for version, source in sources:
        for original in source.get('rooms', []):
            room=deepcopy(original)
            for field in ('person1Key','person2Key'):
                if room.get(field):room[field]=aliases[version.id,room[field]]
            keys=tuple(sorted(k for k in (room.get('person1Key'),room.get('person2Key')) if k))
            facts={k:room.get(k) for k in ('checkInDate','checkOutDate','lateCheckout','firstMeal','lastMeal','specialMeal')}
            facts['roomType']=normalize_string(room.get('roomType'))
            if len(keys)==1:facts['partner']=normalize_string(room.get('sharedWithRawName'))
            signature=digest({'people':keys,'request':facts})
            related={id(item):item for key in keys for item in room_for_person.get(key,[]) if item['versionId']!=version.id}
            for item in related.values():
                if item['keys']!=keys or normalize_string(item['room']['roomType'])!=normalize_string(room['roomType']) or (item['room']['person1Key']==room['person1Key'] and item['signature']!=signature):
                    linked_keys={p['matchKey'] for p in people if p.get('confirmedOfficialLinkId')}
                    differing_partners = item['keys'] != keys or (
                        len(keys) == 1 and facts['partner'] != normalize_string(item['room'].get('sharedWithRawName')))
                    same_accommodation = all(
                        facts[field] == (normalize_string(item['room'].get(field)) if field == 'roomType'
                                         else item['room'].get(field))
                        for field in ('roomType', 'checkInDate', 'checkOutDate', 'lateCheckout', 'firstMeal', 'lastMeal', 'specialMeal'))
                    if differing_partners and same_accommodation:
                        for owner_key in sorted(set(keys) & set(item['keys'])):
                            finding = dict(code='IMPORT_SHARED_ACCOMMODATION_CONFLICT',
                                message='Zimmerpartnerangaben unterscheiden sich zwischen den Quellen; Klärung erforderlich.',
                                details={'personKey': owner_key, 'conflictKind': 'PARTNER_WISH'})
                            if finding not in shared_issues:
                                shared_issues.append(finding)
                    elif set(keys) & linked_keys:
                        linked_intersection = set(keys) & set(item['keys']) & linked_keys
                        owner_key = next(iter(linked_intersection)) if len(linked_intersection) == 1 else None
                        shared_issues.append(dict(code='IMPORT_SHARED_ACCOMMODATION_CONFLICT',message='Widersprüchliche explizite Zimmerzuordnungen; keine automatische Übernahme.',details={'sourceVersionId':version.id,'row':room.get('rowNumber'),
                                'personKey': owner_key, 'conflictKind': 'ROOM_PAIR', 'roomSources': [
                                    {'versionId': item['versionId'], 'row': item['room'].get('rowNumber')},
                                    {'versionId': version.id, 'row': room.get('rowNumber')}] }))
                    else:
                        previous_room = item['room']
                        previous_version, previous_source = next((v, s) for v, s in sources if v.id == item['versionId'])
                        fields = [key for key in ('roomType', 'checkInDate', 'checkOutDate', 'lateCheckout', 'firstMeal', 'lastMeal', 'specialMeal')
                                  if (normalize_string(previous_room.get(key)) != normalize_string(room.get(key))
                                      if key == 'roomType' else previous_room.get(key) != room.get(key))]
                        if item['keys'] != keys:
                            fields.extend(['person1Name', 'person2Name'])
                        name = ' / '.join(f"{p['firstname']} {p['lastname']}" for p in people if p['matchKey'] in set(keys) & set(item['keys']))
                        raise ImportValidationError('IMPORT_SHARED_PERSON_CONFLICT','Widersprüchliche Zimmerzuordnungen in den Teilmeldungen.',
                            details={'personName': name, 'fields': fields, 'sourceVersionId': version.id, 'row': room.get('rowNumber'),
                                     'sources': [conflict_source(previous_version, previous_source, previous_room, fields),
                                                 conflict_source(version, source, room, fields)],
                                     'nextAction': 'Zimmerwunsch und Aufenthaltsdaten gemeinsam mit der Nation klären. Keine automatische Zimmerzuordnung.'})
            source_rows = [
                {**entry, 'versionId': version.id, 'version': version.version}
                for entry in room.get('sourceRows', [{'row': room.get('rowNumber')}])
            ]
            previous=by_signature.get(signature)
            if previous:
                previous['room']['sourceRows'].extend(source_rows)
                continue
            room['sourceRows']=source_rows
            room['sourceRowKey']=signature
            item={'signature':signature,'room':room,'versionId':version.id,'keys':keys}
            for key in keys:room_for_person.setdefault(key,[]).append(item)
            by_signature[signature]=item
            rooms.append(room)
    source_only_participants = set()
    for room in rooms:
        members = {room.get('person1Key'), room.get('person2Key')}
        if room.get('person2Key') and members & source_only_keys:
            room['sourceOnlyPartner'] = True
            source_only_participants.update(members)
    for person in people:
        if person['matchKey'] in source_only_participants:
            person['sourceOnlyPartner'] = True
            person['sharedWithName'] = None
    cancellations = [{**p, 'sourceVersionId': v.id} for v, source in sources for p in source.get('cancelledPeople', [])]
    if cancellations:
        result['cancelledPeople'] = cancellations
    else:
        result.pop('cancelledPeople', None)
    if withheld:
        result['withheldPeople'] = withheld
    result.update(people=people,rooms=rooms,roomListHasNoData=all(p.get('roomListHasNoData') for p in people))
    for field in ('errors','warnings'):
        result[field]=[{**item,'sourceVersionId':v.id} for v,s in sources for item in s.get(field,[]) if not (field=='errors' and len(sources)>1 and (item.get('details') or {}).get('singleScopeReview'))]
    result['warnings'] += unresolved_warnings
    from .shared_accommodation import section_matches, stay_section_proposal
    source_by_version = {version.id: source for version, source in sources}
    row_people = {person['matchKey']: person for person in people}
    proposals = {}
    for issue in shared_issues:
        if issue['code'] == 'IMPORT_SHARED_STAY_SECTIONS':
            key = issue['details']['personKey']
            sections = stay_section_proposal(row_people[key], [item['room'] for item in room_for_person.get(key, [])],
                                             source_by_version, row_people, issue)
            if sections:
                proposals[key] = sections
    if proposals:
        result['staySectionProposals'] = proposals
    if len(sources) == 2:
        for person in people:
            if not person.get('confirmedOfficialLinkId'):
                continue
            existing = _find_existing_athlete(person, context.athlete_maps)
            if (existing and any(row.get('sourceFacts') for row in (existing.operative_stay_segments or []))
                    and not section_matches(existing.operative_stay_segments, proposals.get(person['matchKey'], []))):
                official_issues.append(dict(code='IMPORT_STAY_SECTION_SOURCE_CHANGED',
                    message='FIS-Aufenthalt oder Partnerwunsch geändert. Gespeicherte Abschnitte bleiben erhalten und müssen geprüft werden.',
                    details={'personKey': person['matchKey']}))
    result['sharedAccommodationIssues'] = shared_issues
    result['errors'] += shared_issues + official_issues
    if withheld and not people:
        result['errors'].append(dict(code='IMPORT_NO_SAFE_PEOPLE',
            message='In diesen Meldungen kann noch keine Person sicher übernommen werden.'))
    if shared_issues or official_issues:result['isValid']=False
    for field in ('entriesColumns','roomColumns','dayColumns'):
        result[field]=list(dict.fromkeys(value for _,s in sources for value in s.get(field,[])))
    def reviewed_values(field, value):
        if field == 'accommodationRateOverrides':
            return {'accommodationRateCategory': value.get('category')}
        if field == 'accommodationRequirementOverrides':
            return {'accommodationRequirement': value.get('requirement')}
        if field == 'operativeAccommodationOverrides':
            return {key: command.get('new') for key, command in value.items()}
        return {field: value}

    for field in ('accommodationRateOverrides','accommodationRequirementOverrides','operativeAccommodationOverrides','singleRoomQuotaExemptOverrides','singleRoomQuotaExemptOverrideRevisions'):
        commands={}
        command_sources={}
        for version,source in sources:
            for key,value in source.get(field,{}).items():
                canonical=aliases.get((version.id,key))
                if canonical is None:continue
                if canonical in commands and commands[canonical]!=value:
                    person = next(p for p in people if p['matchKey'] == canonical)
                    raise ImportValidationError('IMPORT_SHARED_PERSON_CONFLICT','Widersprüchliche geprüfte Vorgaben in den Teilmeldungen.',
                        details={'personKey': canonical, 'personName': f"{person['firstname']} {person['lastname']}", 'fields': [field],
                                 'sourceRows': person['sourceRows'],
                                 'sources': [{**command_sources[canonical], 'values': reviewed_values(field, commands[canonical])},
                                             {'family': source['replacementScope']['family'], 'versionId': version.id,
                                              'values': reviewed_values(field, value)}],
                                 'nextAction': 'Geprüfte Vorgaben beider Teilmeldungen abgleichen und den gemeinsamen Entwurf erneut prüfen.'})
                commands[canonical]=deepcopy(value)
                command_sources[canonical] = {'family': source['replacementScope']['family'], 'versionId': version.id}
        result[field]=commands
    if allow_unresolved and shared_issues:
        # Reuse the explicit decision only when the exact source files recur.
        if prior_unresolved_keys is None:
            unchanged_unresolved_keys()
        commands = result['accommodationRequirementOverrides']
        for person in people:
            key = person['matchKey']
            if key in prior_deferred_commands and key not in commands:
                existing = _find_existing_athlete(person, context.athlete_maps)
                if existing and existing.accommodation_requirement == 'UNRESOLVED' and can_defer_imported_requirement(existing):
                    commands[key] = {**prior_deferred_commands[key], 'base': requirement_projection(existing),
                                     'sharedDeferralReplay': True}
        from .shared_accommodation import is_shared_requirement_conflict
        reviewed_keys = {issue['details']['personKey'] for issue in shared_issues if is_shared_requirement_conflict(issue)}
        for person in people:
            key = person['matchKey']
            if key not in reviewed_keys or key in commands or key not in prior_requirement_decisions:
                continue
            existing = _find_existing_athlete(person, context.athlete_maps)
            prior = prior_requirement_decisions[key]
            if (existing and existing.accommodation_requirement_source == 'MANUAL'
                    and existing.accommodation_requirement == prior['requirement']):
                commands[key] = {**prior, 'base': requirement_projection(existing)}
    result['submissionSources']={(s.get('replacementScope') or {})['family']:v.id for v,s in sources}
    result['submissionSourceDigests']={str(v.id):digest(json.loads(v.preview_json)) for v,_ in sources}
    result['replacementScope']={'kind':'SPORT_FAMILY','families':sorted(result['submissionSources'])}
    result['summary']['people']['total']=len(people)
    result.pop('_workflow',None)
    result.pop('reviewSourceVersionId',None)
    context.merged_previews[cache_key] = deepcopy(result) if copy_result else result
    return result


def require_submission_sources(session, preview):
    from .change_plan import digest
    heads=submission_heads(session)
    for family, identity in preview.get('submissionSources',{}).items():
        version=heads.get(family)
        if not version or version.id!=identity or digest(json.loads(version.preview_json))!=preview['submissionSourceDigests'].get(str(identity)):
            raise ImportValidationError('STALE_PREVIEW','Eine verwendete Teilmeldung wurde geändert. Nationsentwurf erneut prüfen.')


def importable_preview(preview, read_context):
    """Project person-scoped failures into the existing withheld roster."""
    from excel_import import recalculate_fis_import_preview

    withheld = {}
    people = {person['matchKey']: person for person in preview['people']}
    for issue in preview.get('errors', []):
        key = (issue.get('details') or {}).get('personKey')
        if key not in people or issue['code'] not in {
                'ACCOMMODATION_REQUIREMENT_BOOKINGS', 'ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT',
                'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS', 'ACCOMMODATION_REQUIREMENT_PARTNER_STAY',
                'ACCOMMODATION_REQUIREMENT_SEGMENTS_PROTECTED', 'IMPORT_SHARED_ACCOMMODATION_CONFLICT',
                'IMPORT_SHARED_STAY_SECTIONS', 'IMPORT_STAY_SECTION_SOURCE_CHANGED', 'IMPORT_SHARED_PERSON_CONFLICT'}:
            return preview  # Unattributed errors or failed source validation protect the whole snapshot.
        withheld.setdefault(key, issue['message'])
    if not withheld or set(withheld) == people.keys():
        return preview
    # Room rows and confirmed stay sections can affect someone other than their owner.
    # Only import people independent of the withheld records.
    rows = preview['rooms'] + preview.get('operativeRooms', [])
    while True:
        affected = {key for room in rows
                    if {room.get('person1Key'), room.get('person2Key')} & withheld.keys()
                    for key in (room.get('person1Key'), room.get('person2Key'))
                    if key in people and key not in withheld}
        if not affected:
            break
        withheld.update(dict.fromkeys(sorted(affected), 'Zimmerwunsch hängt von einer zurückgestellten Person ab.'))
    if set(withheld) == people.keys():
        return preview
    result = deepcopy(preview)
    result['people'] = [person for person in result['people'] if person['matchKey'] not in withheld]
    result['rooms'] = [room for room in result['rooms']
                       if not {room.get('person1Key'), room.get('person2Key')} & withheld.keys()]
    result['withheldPeople'] = [*result.get('withheldPeople', []), *(
        {'groupKey': key, 'name': f"{people[key]['firstname']} {people[key]['lastname']}", 'reason': reason}
        for key, reason in withheld.items())]
    for field in ('errors', 'warnings', 'sharedAccommodationIssues'):
        if field in result:
            result[field] = [issue for issue in result[field]
                             if (issue.get('details') or {}).get('personKey') not in withheld]
    for field in ('accommodationRequirementOverrides', 'accommodationRateOverrides',
                  'operativeAccommodationOverrides', 'staySectionReviews'):
        for key in withheld:
            result.get(field, {}).pop(key, None)
    return recalculate_fis_import_preview(result, read_context=read_context)


def require_submission_consistency(session, preview, *, withheld=()):
    if (preview.get('replacementScope') or {}).get('kind')=='SPORT_FAMILY':
        merged=merge_submission_previews(list(submission_heads(session).values()), consistency_only=True,
            allow_unresolved=bool(preview.get('submissionSources')))
        official = next((error for error in merged['errors'] if error.get('code') == 'IMPORT_SHARED_PERSON_CONFLICT'
                         and (error.get('details') or {}).get('personKey') not in withheld), None)
        if official:
            raise ImportValidationError(official['code'], official['message'], details=official['details'])
        if (not preview.get('submissionSources')
                and any(person.get('sharedOfficialReview') for person in merged['people'])):
            raise ImportValidationError('IMPORT_SHARED_PERSON_CONFLICT', 'Geprüfte Official-Angaben nur im gemeinsamen Nationsentwurf übernehmen.')
        deferred = {key for key, command in preview.get('accommodationRequirementOverrides', {}).items()
                    if command.get('sharedDeferral') and command.get('requirement') == 'UNRESOLVED'}
        from .shared_accommodation import is_shared_requirement_conflict
        reviewed = {key for key, command in preview.get('accommodationRequirementOverrides', {}).items()
                    if command.get('sharedRequirementDecision')}
        from .shared_accommodation import section_matches, section_resolves, operative_stay_resolves
        sections = {p['matchKey']: evidence for p in preview['people']
                    if (evidence := merged.get('staySectionProposals', {}).get(p['matchKey']))
                    and section_matches(p.get('operativeStaySegments', []), evidence)
                    and preview.get('submissionSources') == merged.get('submissionSources')}
        reviewed_partners = {p['matchKey'] for p in preview['people']
                             if (p.get('accommodationRequirement') == 'NO_ROOM'
                                 and p.get('accommodationRequirementSource') == 'MANUAL'
                                 or 'sharedWithName' in p.get('operativeAccommodationFields', ()))}
        people_by_key = {person['matchKey']: person for person in preview['people']}
        conflicts=[e for e in merged.get('errors',[]) if e.get('code') in {'IMPORT_SHARED_ACCOMMODATION_CONFLICT','IMPORT_SHARED_STAY_SECTIONS','IMPORT_STAY_SECTION_SOURCE_CHANGED'}
                   and (e.get('details') or {}).get('personKey') not in withheld
                   and not section_resolves(e, sections)
                   and not (preview.get('submissionSources') == merged.get('submissionSources')
                            and operative_stay_resolves(e, people_by_key))
                   and not (e.get('details', {}).get('conflictKind') == 'PARTNER_WISH'
                            and e['details']['personKey'] in reviewed_partners
                            and preview.get('submissionSources') == merged.get('submissionSources'))
                   and not (preview.get('submissionSources') == merged.get('submissionSources')
                            and e in merged.get('sharedAccommodationIssues', [])
                            and ((e.get('details') or {}).get('personKey') in deferred
                                 or (is_shared_requirement_conflict(e) and e['details']['personKey'] in reviewed)))]
        if conflicts:raise ImportValidationError(conflicts[0]['code'],conflicts[0]['message'],details={'issues':conflicts})


def review_approvals(session, preview):
    """Referenced approvals are candidates, never automatically applicable.

    The existing exact person/context/cohort checks decide their applicability.
    Pending decisions from a different submission never block this selection.
    """
    versions={v.id:v for v in session.versions}
    referenced=set(preview.get('submissionSources',{}).values())
    if preview.get('reviewSourceVersionId'):referenced.add(preview['reviewSourceVersionId'])
    pending=list(referenced)
    while pending:
        identity=pending.pop()
        version=versions.get(identity)
        if not version:raise ImportValidationError('IMPORT_EVENT_MISMATCH','Ungültiger Quellversionsbezug.')
        ancestor=json.loads(version.preview_json or '{}').get('reviewSourceVersionId')
        if ancestor and ancestor not in referenced:referenced.add(ancestor);pending.append(ancestor)
    superseded={e.approval_id for e in session.history if e.event_type=='QUOTA_DECISION_REVISED_FROM'}
    return list({a.id:a for a in [*session.current_approvals,*[a for a in session.approvals
        if a.version_id in referenced and a.decision=='APPROVED' and a.id not in superseded]]}.values())


def restore_preview(value):
    def convert(item):
        if isinstance(item,list):return [convert(v) for v in item]
        if not isinstance(item,dict):return item
        result={}
        for k,v in item.items():
            if k in {'staySectionProposals', 'staySectionReviews', 'operativeStaySegments', 'withheldPeople'}:
                result[k] = deepcopy(v)
                continue
            if isinstance(v,str) and v and k in DATE_FIELDS:
                v=date.fromisoformat(v[:10])
            elif isinstance(v,str) and v and k in DATETIME_FIELDS:
                v=datetime.fromisoformat(v.replace('Z','+00:00')).replace(tzinfo=None)
            elif isinstance(v,(dict,list)):v=convert(v)
            result[k]=v
        return result
    # Workflow evidence is serialized JSON; do not re-type historical plan snapshots.
    workflow=value.get('_workflow')
    preview=convert({key: item for key, item in value.items() if key != '_workflow'})
    if isinstance(preview.get('createdAt'),str):
        preview['createdAt']=datetime.fromisoformat(preview['createdAt'].replace('Z','+00:00')).replace(tzinfo=None)
    if workflow:preview['_workflow']=deepcopy(workflow)
    return preview


def load_version_preview(version, *, read_context=None):
    cache_key = (version.id, version.preview_json)
    if read_context is not None and cache_key in read_context.version_previews:
        return deepcopy(read_context.version_previews[cache_key])
    preview=restore_preview(json.loads(version.preview_json or '{}'))
    validate_session_event(version.session,preview)
    if read_context is not None:
        read_context.version_previews[cache_key] = deepcopy(preview)
    return preview


def refresh_plan(session, preview=None, *, read_context=None, recalculate=True, verified_state=None):
    from excel_import import recalculate_fis_import_preview
    version=session.current_version
    if not version:raise ImportValidationError('IMPORT_REVIEW_REQUIRED','Keine aktuelle Importversion.')
    preview=restore_preview(preview) if preview is not None else load_version_preview(version)
    preview['_currentApprovalIds']=[a.id for a in review_approvals(session,preview)]
    read_context=read_context or ImportReadContext(session.event_id)
    if recalculate:recalculate_fis_import_preview(preview,read_context=read_context)
    from athlete_quota import reconcile_tasks
    reconcile_tasks(session,preview)
    db.session.flush()
    plan=build_plan(preview,read_context,version=version,verified_state=verified_state)
    preview['_workflow']={'state':'REVIEW','plan':plan}
    present_plan(preview,plan)
    preview['planStale']=False
    version.preview_json=encoded(preview)
    if session.status=='APPROVED':session.status='PROFESSIONALLY_REVIEWED'
    session.approved_at=session.approved_by=None
    return preview


def require_review(session, *, approved=False, accept_open_decisions=False, allow_withholding=False, read_context=None):
    if session.status == 'ARCHIVED':
        raise ImportValidationError('IMPORT_SESSION_CLOSED', 'Importsession geschlossen. Für eine neue Prüfung Dateien erneut hochladen.')
    preview=load_version_preview(session.current_version)
    require_submission_sources(session,preview)
    from quota_rules import rules_for_event, fingerprint, accommodation_rule_event
    from models import Event
    event=accommodation_rule_event(db.session.get(Event,session.event_id))
    if preview.get('quotaRulesDigest') and (preview['quotaRulesDigest']!=fingerprint(rules_for_event(session.event_id)) or preview.get('quotaRulesRevision',1)!=event.quota_rules_revision):
        raise ImportValidationError('QUOTA_RULES_CHANGED','Quotenregeln wurden geändert – bitte erneut prüfen.')
    workflow=preview.get('_workflow') or {}
    plan=workflow.get('plan')
    if allow_withholding:
        verify_plan(preview,plan)
    if allow_withholding or approved and workflow.get('acceptOpenDecisions') and (plan or {}).get('people', {}).get('withheld'):
        preview = importable_preview(preview, read_context or ImportReadContext(session.event_id))
    withheld = {item['groupKey'] for item in preview.get('withheldPeople', []) if item.get('name') and item.get('groupKey')}
    require_submission_consistency(session, preview, withheld=withheld)
    if not allow_withholding:
        verify_plan(preview,plan)
    if not (accept_open_decisions or (approved and workflow.get('acceptOpenDecisions') is True)) and any(
            e.event_type == 'NATION_QUESTION' for e in session.history):
        from import_control import build_import_control, nation_clarifications
        control = build_import_control(preview, ImportReadContext(session.event_id))
        pending = [i for i in nation_clarifications(session, preview, control)['items'] if i['required'] and i['state'] == 'OPEN' and i['relevant']]
        if pending:
            raise ImportValidationError('NATION_CLARIFICATION_REQUIRED', 'Verbindliche Rückfrage an die Nation ist noch offen.')
    if approved and (workflow.get('approvedDigest')!=plan['digest'] or workflow.get('confirmedScope')!=plan['snapshotScope']
            or (plan['requiresDestructiveConfirmation'] and not workflow.get('destructiveConfirmed'))):
        raise ImportValidationError('IMPORT_REVIEW_REQUIRED','Änderungsplan wurde nicht ausdrücklich freigegeben.')
    return preview,workflow,plan


def completed_result(session):
    if not session.current_version:return None
    workflow=json.loads(session.current_version.preview_json or '{}').get('_workflow') or {}
    return workflow.get('result') if workflow.get('state')=='IMPORTED' else None


def lock_import_snapshot():
    """Protect fingerprint-to-write interval, including inserts by admin writers.

    The existing advisory lock serializes import/booking writers first. Table
    locks additionally exclude non-cooperating source/mapping writers and phantom
    approvals during this short transaction. No schema/global rule engine.
    """
    from sqlalchemy import text
    if db.session.get_bind().dialect.name=='postgresql':
        db.session.execute(text('LOCK TABLE athlete, athlete_competition, room_booking, room_booking_occupant, '
            'room_assignment, fis_room_assignment, import_session, import_session_version, import_approval, import_session_event, '
            'championship_event, event_competition, competition, world_champion, world_champion_recognition, event_quota_revision, audit_event IN SHARE ROW EXCLUSIVE MODE'))


def present_plan(preview,plan):
    preview['changePlan']=plan
    analysis=preview.get('dispositionAnalysis') or {}
    categories=analysis.get('categories') or {}
    if 'removedAthletes' in categories:
        records=[{'personId':str(p['personId']),'athlete':p['name'],'nation':plan['nation'],
            'reason':p.get('removalReason') or 'Im bestätigten vollständigen Nationen-Snapshot nicht mehr gemeldet'} for p in plan['people']['remove']]
        categories['removedAthletes'].update(count=len(records),records=records)
        changes=[c for c in analysis.get('changes',[]) if c.get('type')!='PERSON_REMOVED']
        changes += [{'type':'PERSON_REMOVED','preview':'persons','entityId':str(p['personId']),
            'description':'Person aus vollständiger Meldung entfernen','severity':'warning'} for p in plan['people']['remove']]
        analysis['changes']=changes
    if 'summary' in preview:
        preview['summary']['people'].update(wouldCreate=len(plan['people']['create']),wouldUpdate=len(plan['people']['update']),
            wouldUnchanged=len(plan['people']['unchanged']),wouldRemove=len(plan['people']['remove']))


def fork_review_version(session, preview, username, *, source_version=None, preserve_overrides=False):
    """Reuse parsed facts while retaining the published version and its history."""
    import uuid
    prior=source_version or session.current_version
    preview=deepcopy(preview)
    if not preview.get('submissionSources'):
        preview['reviewSourceVersionId']=prior.id
    if not preserve_overrides:
        preview.pop('accommodationRateOverrides',None)
        preview.pop('accommodationRequirementOverrides',None)
        preview.pop('operativeAccommodationOverrides',None)
    preview['carriedSingleRoomQuotaExemptKeys']=list(preview.get('singleRoomQuotaExemptOverrides',{}))
    preview.pop('_workflow',None)
    token=uuid.uuid4().hex
    preview['previewToken']=token
    sources=preview.get('submissionSources')
    if sources:
        from .change_plan import digest
        source_hash=digest({v.id:v.source_hash for v in session.versions if v.id in sources.values()})
    else:
        source_hash=prior.source_hash
    version=ImportSessionVersion(session_id=session.id,version=session.next_version_number(),preview_token=token,
        preview_json=encoded(preview),source_hash=source_hash,entries_filename=None if sources else prior.entries_filename,
        room_filename=None if sources else prior.room_filename,uploaded_by=username)
    db.session.add(version);db.session.flush();session.current_version=version
    session.status='PROFESSIONALLY_REVIEWED'
    session.approved_at=session.approved_by=None
    db.session.flush()
    return preview
