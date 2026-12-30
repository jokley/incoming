"""Once-only source-bound consent, shared accommodation and unchanged strict identity."""
import copy,json,io,os
from pathlib import Path
import pandas as pd
import pytest
from test_import_event_identity import events
from test_partial_nation_snapshots import owner,upload,rows,compose,shared_fs
from test_safe_reimport import run,review
from app import app
from models import db,Athlete,ImportSessionEvent,ImportSession,EventAccess,ImportApproval,ImportSessionVersion,RoomBooking

pytestmark=[pytest.mark.explicit_event_ownership,pytest.mark.quota_rule_lifecycle]


def staff(part,room='Double shared',arrival='04.03.2027',departure='22.03.2027'):
    p=rows(part)[0]
    p.update(Firstname='Same',Lastname='Official',Fiscode=None,Function='NSA Coach',Room_type=room,Arrival_date=arrival,Departure_date=departure)
    p['Competitorid/Staff ID']='staff-'+part
    return [p]


def confirm(proposal,keys=None):
    details=proposal['details']
    return app.test_client().post(f"/api/import/sessions/{details['sessionId']}/history",json={
        'officialLinkAction':'CONFIRM','token':details['token'],'candidateKeys':keys if keys is not None else [p['key'] for p in details['candidates']],'confirmed':True})


def paired(owner,first='SB',second='FS',left=None,right=None,import_first=False,workbooks=None):
    a=upload(owner,first,data=left or staff(first),workbooks=workbooks)
    if import_first:run(a,owner)
    proposal=upload(owner,second,data=right or staff(second),expected=422,workbooks=workbooks)
    assert proposal['error']=='OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert len(proposal['details']['candidates'])==1
    accepted=confirm(proposal);assert accepted.status_code==201,accepted.json
    return a,upload(owner,second,data=right or staff(second),workbooks=workbooks),proposal


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
@pytest.mark.parametrize('import_first',[False,True])
def test_confirmed_official_is_one_person_with_two_memberships_and_reimport_aliases(owner,first,second,import_first):
    a,b,proposal=paired(owner,first,second,import_first=import_first)
    assert confirm(proposal).status_code==409
    combined=compose(b,owner);assert combined.status_code==200,combined.json
    payload={'session':combined.json}
    people=combined.json['preview']['people']
    assert len(people)==1 and len(people[0]['competitionIds'])==2
    assert {i['staffId'] for i in people[0]['sourceIdentities']}=={'staff-SB','staff-FS'}
    result=run(payload,owner)
    assert Athlete.query.count()==1
    p=Athlete.query.one();before=(p.id,p.competitor_id)
    again=upload(owner,first,data=staff(first));joint=compose(again,owner);assert joint.status_code==200
    run({'session':joint.json},owner)
    assert (Athlete.query.one().id,Athlete.query.one().competitor_id)==before
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()==1
    assert all('incoming.official-source-link' not in e['description'] for e in joint.json['history'])


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_missing_accommodation_retains_concrete_other_source_without_no_room(owner,first,second):
    data={part:staff(part) for part in ('SB','FS')};data['FS']=staff('FS',room=None,arrival=None,departure=None)
    a,b,_=paired(owner,first,second,left=data[first],right=data[second])
    combined=compose(b,owner);assert combined.status_code==200
    p=combined.json['preview']['people'][0]
    assert not combined.json['preview']['errors']
    assert p['roomType']=='Double shared' and p['accommodationRequirement']=='REQUIRED'
    assert str(p['arrivalDate'])[:10]=='2027-03-04' and str(p['departureDate'])[:10]=='2027-03-22'
    run({'session':combined.json},owner)
    saved=Athlete.query.one();assert saved.room_type=='Double shared' and saved.accommodation_requirement=='REQUIRED'


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_explicit_no_room_conflict_is_not_treated_as_missing(owner,first,second):
    data={'SB':staff('SB','No room'),'FS':staff('FS')}
    _,b,_=paired(owner,first,second,left=data[first],right=data[second])
    combined=compose(b,owner);assert combined.status_code==200
    preview=combined.json['preview']
    assert len(preview['people'])==1 and preview['isValid']
    assert any(e['code']=='IMPORT_SHARED_ACCOMMODATION_UNRESOLVED' for e in preview['warnings'])
    assert preview['people'][0]['accommodationRequirement'] == 'UNRESOLVED'


def test_disjoint_stays_are_flagged_not_stretched_into_a_contiguous_need(owner):
    _,b,_=paired(owner,left=staff('SB',arrival='16.03.2027',departure='21.03.2027'),right=staff('FS',arrival='09.03.2027',departure='15.03.2027'))
    joint=compose(b,owner);assert joint.status_code==200
    preview=joint.json['preview']
    issue=next(e for e in preview['errors'] if e['code']=='IMPORT_SHARED_STAY_SECTIONS')
    assert len(issue['details']['periods'])==2 and not preview['isValid']
    assert not (str(preview['people'][0]['arrivalDate'])[:10]=='2027-03-09' and str(preview['people'][0]['departureDate'])[:10]=='2027-03-21')
    assert review({'session':joint.json},owner).status_code==409


def test_confirmation_needs_current_scope_and_explicit_person_selection(owner):
    first=upload(owner,'SB',data=staff('SB'))
    proposal=upload(owner,'FS',data=staff('FS'),expected=422)
    assert confirm(proposal,[]).status_code==409
    assert confirm(proposal,['unknown']).status_code==409
    upload(owner,'SB',data=staff('SB'))
    assert confirm(proposal).status_code==409
    assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()


def test_a_changed_or_reused_strong_id_is_not_unconditionally_accepted(owner):
    a,b,_=paired(owner)
    joint=compose(b,owner);run({'session':joint.json},owner)
    person=Athlete.query.one();person.fis_code='9999001';db.session.commit()
    result=upload(owner,'FS',data=staff('FS'),expected=422)
    assert result['error']=='OFFICIAL_LINK_STALE'
    assert Athlete.query.count()==1


def test_manual_requirement_and_tariff_stay_protected_with_missing_other_source(owner):
    a=upload(owner,'SB',data=staff('SB'));run(a,owner)
    p=Athlete.query.one();p.accommodation_requirement='REQUIRED';p.accommodation_requirement_source='MANUAL'
    p.accommodation_rate_category='SPECIAL';p.accommodation_rate_source='MANUAL';db.session.commit()
    proposal=upload(owner,'FS',data=staff('FS',room=None),expected=422);assert confirm(proposal).status_code==201
    b=upload(owner,'FS',data=staff('FS',room=None));joint=compose(b,owner);assert joint.status_code==200
    run({'session':joint.json},owner)
    p=Athlete.query.one();assert p.accommodation_requirement_source=='MANUAL' and p.accommodation_rate_source=='MANUAL' and p.accommodation_rate_category=='SPECIAL'


def test_confirmation_cannot_be_used_by_a_viewer(owner,monkeypatch):
    upload(owner,'SB',data=staff('SB'))
    proposal=upload(owner,'FS',data=staff('FS'),expected=422)
    monkeypatch.setitem(app.config,'AUTH_DEV_GROUPS','incoming-viewer')
    assert confirm(proposal).status_code==403
    assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()


def test_staff_id_owned_by_a_different_person_is_not_a_link_candidate(owner):
    a=upload(owner,'SB',data=staff('SB'));run(a,owner)
    other=Athlete(event_id=owner.id,firstname='Other',lastname='Official',nation_code='ARG',function='NSA Coach',competitor_id='staff-FS')
    db.session.add(other);db.session.commit()
    result=upload(owner,'FS',data=staff('FS'),expected=422)
    assert result['error']=='OFFICIAL_LINK_CONFLICT'
    assert other.firstname=='Other' and Athlete.query.count()==2
    assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()


def test_fis_conflicts_and_same_family_staff_changes_do_not_get_alias_confirmation(owner):
    a=upload(owner,'SB',data=staff('SB'));run(a,owner)
    changed=staff('SB');changed[0]['Competitorid/Staff ID']='new-staff'
    result=upload(owner,'SB',data=changed,expected=422)
    assert result['error']=='IMPORT_IDENTITY_CONFLICT'
    p=Athlete.query.one();p.fis_code='9999001';db.session.commit()
    changed=staff('FS');changed[0]['Fiscode']='9999002'
    result=upload(owner,'FS',data=changed,expected=422)
    assert result['error']=='IMPORT_IDENTITY_CONFLICT'
    assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()


def test_identical_room_rows_are_not_counted_twice_for_a_confirmed_person(owner):
    # Single room avoids a synthetic missing-partner finding; formal quota checks stay separate.
    room=[dict(Firstname='Same',Lastname='Official',Nationcode='ARG',Room_type='Single',Arrival_date='04.03.2027',Departure_date='22.03.2027')]
    upload(owner,'SB',data=staff('SB','Single'),room_data=room)
    proposal=upload(owner,'FS',data=staff('FS','Single'),room_data=room,expected=422)
    assert confirm(proposal).status_code==201
    b=upload(owner,'FS',data=staff('FS','Single'),room_data=room)
    joint=compose(b,owner);assert joint.status_code==200
    preview=joint.json['preview'];assert len(preview['people'])==1 and len(preview['rooms'])==1
    assert len(preview['rooms'][0]['sourceRows'])==2


@pytest.fixture
def aut_files():
    keys=('AUT_SB_ENTRIES','AUT_SB_ROOMS','AUT_FS_ENTRIES','AUT_FS_ROOMS')
    values=[Path(os.environ.get(key,'')) for key in keys]
    if not all(p.is_file() for p in values):pytest.skip('AUT originals supplied via AUT_SB/FS_ENTRIES/ROOMS')
    return {'SB':values[:2],'FS':values[2:]}


def aut_upload(owner,files,*,reuse=False):
    entries,rooms=files
    return app.test_client().post('/api/import/fis/preview',data={'eventId':str(owner.id),'createSession':'true',
        'entriesList':(io.BytesIO(entries.read_bytes()),entries.name),'roomListDetailed':(io.BytesIO(rooms.read_bytes()),rooms.name),
        **({'reuseKnownFiles':'true','snapshotScope':'AUTO'} if reuse else {})})


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_aut_originals_have_six_candidates_and_95_people_but_explicit_housing_conflicts(owner,aut_files,first,second,monkeypatch):
    # Keep exercising the legacy fallback for a draft without exact section proof.
    from imports import shared_accommodation
    monkeypatch.setattr(shared_accommodation, 'stay_section_proposal', lambda *args: None)
    initial=aut_upload(owner,aut_files[first]);assert initial.status_code==200
    proposal=aut_upload(owner,aut_files[second]);assert proposal.status_code==422
    assert proposal.json['error']=='OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert len(proposal.json['details']['candidates'])==6
    assert Athlete.query.count()==0
    accepted=confirm(proposal.json);assert accepted.status_code==201
    following=aut_upload(owner,aut_files[second]);assert following.status_code==200,following.json.get('error')
    joint=compose(following.json,owner);assert joint.status_code==200,joint.json.get('error')
    preview=joint.json['preview']
    assert len(preview['people'])==95
    assert len([p for p in preview['people'] if p.get('confirmedOfficialLinkId')])==6
    assert all(len(p['sourceIdentities'])==2 for p in preview['people'] if p.get('confirmedOfficialLinkId'))
    people = {p['lastname'].upper(): p for p in preview['people']}
    walter = {request['family']: request for request in people['FORSTENPOINTNER']['reportedAccommodationRequests']}
    assert {family: (request['arrivalDate'], request['departureDate']) for family, request in walter.items()} == {
        'Freestyle': ('2027-03-09', '2027-03-15'), 'Snowboard': ('2027-03-16', '2027-03-21'),
    }
    assert 'RAFFETSEDER' in walter['Freestyle']['partner'].upper()
    assert 'LONDERO' in walter['Snowboard']['partner'].upper()
    christoph = people['WIESMAYER']['reportedAccommodationRequests']
    assert {request['roomType'] for request in christoph} == {'No room', 'Single'}
    andrea = people['LONDERO']['reportedAccommodationRequests']
    assert len(andrea) == 1
    assert andrea[0]['family'] == 'Snowboard' and 'FORSTENPOINTNER' in andrea[0]['partner'].upper()
    issues=preview['errors'];assert not preview['isValid']
    assert any(e['code']=='IMPORT_SHARED_STAY_SECTIONS' for e in issues)
    assert people['WIESMAYER']['accommodationRequirement'] == 'UNRESOLVED'
    assert review({'session':joint.json},owner).status_code==409
    assert Athlete.query.count()==0
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()==6
    christoph_person = people['WIESMAYER']
    requirement = 'REQUIRED' if first == 'FS' else 'NO_ROOM'
    chosen = next(request for request in christoph if request['roomType'] == ('Single' if requirement == 'REQUIRED' else 'No room'))
    staged = app.test_client().patch(
        f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{christoph_person['matchKey']}?view=workspace",
        json={'versionId': joint.json['currentVersionId'], 'planDigest': preview['changePlan']['digest'],
              'accommodationRequirement': requirement},
    )
    assert staged.status_code == 200, staged.json
    refreshed = staged.json['preview']
    corrected = next(person for person in refreshed['people'] if person['matchKey'] == christoph_person['matchKey'])
    assert corrected['accommodationRequirement'] == requirement
    assert any(request['family'] == chosen['family'] and request['roomType'] == chosen['roomType']
               for request in corrected['reportedAccommodationRequests'])
    assert any(issue['code'] == 'IMPORT_SHARED_STAY_SECTIONS' for issue in refreshed['errors'])
    assert corrected['accommodationRequirementSource'] == 'MANUAL'
    assert not any(issue.get('details', {}).get('personKey') == christoph_person['matchKey']
                   and issue['code'] == 'IMPORT_SHARED_ACCOMMODATION_CONFLICT' for issue in refreshed['errors'])
    session_url = f"/api/import/sessions/{joint.json['id']}"
    client = app.test_client()
    revalidated = client.get(f'{session_url}?view=workspace')
    assert revalidated.status_code == 200
    current = revalidated.json
    assert current['preview']['errors'] == refreshed['errors']
    assert current['preview']['changePlan']['digest'] == refreshed['changePlan']['digest']
    quota = next(approval for approval in current['approvals'] if approval['decision'] == 'PENDING')
    blocked = client.patch(f"{session_url}/approvals/{quota['id']}", json={})
    assert blocked.status_code == 409
    assert blocked.json['error'] == 'Blockierende Fehler müssen zuerst behoben werden.'
    assert blocked.json['validationErrors'] == refreshed['errors']
    assert review({'session': current}, owner).status_code == 409
    assert client.post(f'{session_url}/import', json={'versionId': current['currentVersionId']}).status_code == 409
    decision = ImportSessionEvent.query.filter_by(event_type='ACCOMMODATION_REQUIREMENT_MANUAL').one()
    assert json.loads(decision.description)['new']['accommodationRequirement'] == requirement
    if requirement == christoph_person['accommodationRequirement']:
        assert decision.title == 'Unterkunftsbedarf ausdrücklich bestätigt'
    assert RoomBooking.query.count() == 0
    required_keys = {p['matchKey'] for p in refreshed['people'] if p['accommodationRequirement'] == 'REQUIRED'}
    solo = next(room['person1Key'] for room in refreshed['rooms']
                if room['person1Key'] in required_keys and room['roomType'] == 'Single'
                and not room.get('person2Key') and not room.get('sharedWithRawName'))
    corrected_stay = client.patch(
        f'{session_url}/accommodation-requirements/{solo}?view=workspace',
        json={'versionId': current['currentVersionId'], 'planDigest': refreshed['changePlan']['digest'],
              'operativeAccommodation': {'roomType': 'Double'}},
    )
    assert corrected_stay.status_code == 200, corrected_stay.json
    refreshed = corrected_stay.json['preview']
    # Reproduce a legacy draft through the regular PATCH, with the old single-person
    # command semantics for that one save. An unkeyed issue has no verified owner.
    import sys
    routes = sys.modules['app']
    recalculate = routes.recalculate_fis_import_preview
    walter_key = people['FORSTENPOINTNER']['matchKey']
    andrea_key = people['LONDERO']['matchKey']
    unkeyed = {'code': 'IMPORT_SHARED_ACCOMMODATION_CONFLICT',
               'message': 'Widersprüchliche explizite Zimmerzuordnungen; keine automatische Übernahme.',
               'details': {'personKey': None}}

    def legacy_recalculate(draft, **kwargs):
        draft['accommodationRequirementOverrides'][walter_key].pop('sharedDeferral', None)
        if unkeyed not in draft['sharedAccommodationIssues']:
            draft['sharedAccommodationIssues'].append(unkeyed)
        return recalculate(draft, **kwargs)

    endpoint = f'{session_url}/accommodation-requirements/{walter_key}?view=workspace'
    command = {'versionId': current['currentVersionId'], 'accommodationRequirement': 'UNRESOLVED'}
    with monkeypatch.context() as legacy:
        legacy.setattr(routes, 'recalculate_fis_import_preview', legacy_recalculate)
        opened = client.patch(endpoint, json={**command, 'planDigest': refreshed['changePlan']['digest']})
    assert opened.status_code == 200, opened.json
    opened_preview = opened.json['preview']
    prior = opened_preview['accommodationRequirementOverrides'][walter_key]
    assert prior['requirement'] == 'UNRESOLVED' and not prior.get('sharedDeferral')
    assert any(issue['code'] == 'IMPORT_SHARED_STAY_SECTIONS' for issue in opened_preview['errors'])

    upgraded = client.patch(endpoint, json={**command, 'planDigest': opened_preview['changePlan']['digest']})
    assert upgraded.status_code == 200, upgraded.json
    reviewed = upgraded.json['preview']
    overrides = reviewed['accommodationRequirementOverrides']
    assert overrides[walter_key]['sharedDeferral'] is True
    assert overrides[walter_key]['roomWish'] == prior['roomWish']
    assert overrides[christoph_person['matchKey']] == opened_preview['accommodationRequirementOverrides'][christoph_person['matchKey']]
    assert reviewed['operativeAccommodationOverrides'] == opened_preview['operativeAccommodationOverrides']
    assert reviewed['submissionSources'] == opened_preview['submissionSources']
    assert reviewed['submissionSourceDigests'] == opened_preview['submissionSourceDigests']
    assert reviewed['errors'] == [unkeyed]
    people_by_key = {p['matchKey']: p for p in reviewed['people']}
    assert people_by_key[walter_key]['arrivalDate'] is None
    assert people_by_key[walter_key]['departureDate'] is None
    assert people_by_key[andrea_key]['accommodationRequirement'] == 'UNRESOLVED'
    assert people_by_key[andrea_key]['sharedWithName'] is None
    assert RoomBooking.query.count() == 0

    # Re-upload reuses consent even when the original byte hash is already known.
    again=aut_upload(owner,aut_files[second]);assert again.status_code==200
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()==6


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_aut_originals_keep_first_imported_people_and_decisions_while_housing_is_open(owner,aut_files,first,second):
    initial=aut_upload(owner,aut_files[first]);assert initial.status_code==200
    # Model an already lawfully approved first import. The original SB source
    # needs a separate male-quota decision; identity consent must never grant it.
    current=app.test_client().get(f"/api/import/sessions/{initial.json['session']['id']}").json
    from test_event_quota_rules import decision
    pending=[a for a in current['approvals'] if a['decision']=='PENDING']
    if pending:
        assert review(initial.json,owner).status_code==409
    for approval in pending:
        assert approval['quotaDetails'].get('decisionKind')=='ATHLETE_QUOTA'
        accepted=decision(current['id'],approval['id'],approval['quotaDetails']['uncoveredExtent'])
        assert accepted.status_code==200,accepted.json
    run(initial.json,owner)
    frozen={a.id:a.to_dict() for a in ImportApproval.query.filter_by(decision='APPROVED')}
    before={p.id:(p.competitor_id,p.accommodation_requirement,p.accommodation_rate_category,tuple(sorted(c.id for c in p.competitions))) for p in Athlete.query.all()}
    proposal=aut_upload(owner,aut_files[second]);assert proposal.status_code==422
    assert len(proposal.json['details']['candidates'])==6
    assert confirm(proposal.json).status_code==201
    following=aut_upload(owner,aut_files[second]);assert following.status_code==200,following.json.get('error')
    joint=compose(following.json,owner);assert joint.status_code==200
    assert len(joint.json['preview']['people'])==95 and not joint.json['preview']['isValid']
    assert review({'session':joint.json},owner).status_code==409
    assert {p.id:(p.competitor_id,p.accommodation_requirement,p.accommodation_rate_category,tuple(sorted(c.id for c in p.competitions))) for p in Athlete.query.all()}==before
    assert all(db.session.get(ImportApproval,key).to_dict()==value for key,value in frozen.items())


def test_confirmation_does_not_accept_another_event_session(owner):
    from test_import_event_identity import session as make_session
    from models import Event
    upload(owner,'SB',data=staff('SB'))
    proposal=upload(owner,'FS',data=staff('FS'),expected=422)
    other=Event.query.filter(Event.id!=owner.id).first();foreign=make_session(other)
    proposal['details']['sessionId']=str(foreign.id)
    assert confirm(proposal).status_code in {403,404,409}
    assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()


def test_unknown_explicit_room_value_is_not_absence(owner):
    _,b,_=paired(owner,left=staff('SB','Unknown room request'))
    joint=compose(b,owner);assert joint.status_code==200
    assert not joint.json['preview']['isValid']
    assert any(e['code']=='IMPORT_SHARED_ACCOMMODATION_CONFLICT' for e in joint.json['preview']['errors'])


def test_missing_room_information_does_not_hide_known_disjoint_source_periods(owner):
    _,b,_=paired(owner,left=staff('SB',arrival='16.03.2027',departure='21.03.2027'),right=staff('FS',room=None,arrival='09.03.2027',departure='15.03.2027'))
    joint=compose(b,owner);assert joint.status_code==200
    assert any(e['code']=='IMPORT_SHARED_STAY_SECTIONS' for e in joint.json['preview']['errors'])
    assert review({'session':joint.json},owner).status_code==409


def protected_housing_snapshot(person_id):
    from models import RoomBooking, RoomBookingOccupant

    db.session.expire_all()
    person = db.session.get(Athlete, person_id)
    protected_fields = (
        'event_id', 'arrival_date', 'departure_date', 'room_type', 'shared_with_name',
        'accommodation_requirement', 'accommodation_requirement_source',
        'accommodation_rate_category', 'accommodation_rate_source',
        'accommodation_rate_approval_id', 'single_room_status',
        'single_room_decision_id', 'single_room_quota_exempt_reason',
    )

    def table_rows(model):
        return [tuple(getattr(row, column.key) for column in model.__table__.columns)
                for row in model.query.order_by(*model.__table__.primary_key).all()]
    return (tuple(getattr(person, field) for field in protected_fields),
            table_rows(RoomBooking), table_rows(RoomBookingOccupant))


def confirm_with_protected_housing(session, owner, person_id, before):
    client = app.test_client()
    sid = session['id']
    plan = session['preview']['changePlan']
    assert plan['people']['remove'] == []
    assert plan['operations']['bookingIds'] == []
    assert plan['operations']['deleteEmptyBookingIds'] == []
    assert protected_housing_snapshot(person_id) == before

    approved = review({'session': session}, owner)
    assert approved.status_code == 200, approved.json
    assert protected_housing_snapshot(person_id) == before

    imported = client.post(f'/api/import/sessions/{sid}/import?eventId={owner.id}',
                           json={'versionId': session['currentVersionId']})
    assert imported.status_code == 200, imported.json
    assert imported.json['session']['status'] == 'IMPORTED'
    assert protected_housing_snapshot(person_id) == before
    assert Athlete.query.count() == 1
    assert len(db.session.get(Athlete, person_id).competitions) == 2

    detail = client.get(f'/api/athletes/{person_id}')
    assert detail.status_code == 200, detail.json
    assert {request['roomType'] for request in detail.json['reportedAccommodationRequests']} == {
        'Double shared', 'No room',
    }
    return detail.json


@pytest.mark.parametrize(('already_booked', 'explicit_decision'), [
    (False, False), (True, False), (True, True),
])
def test_italy_official_with_conflicting_room_requirements_imports_without_assignment(
        owner, already_booked, explicit_decision):
    from models import ImportSessionVersion, RoomBooking, RoomBookingOccupant
    from test_safe_reimport import booking

    freestyle = staff('FS', 'Double shared')
    snowboard = staff('SB', 'No room')
    for entry in freestyle + snowboard:
        entry['Nationcode'] = 'ITA'
    _, draft, _ = paired(owner, 'FS', 'SB', left=freestyle, right=snowboard,
                         import_first=already_booked)
    existing = Athlete.query.one() if already_booked else None
    if existing:
        if explicit_decision:
            manual = app.test_client().patch(f'/api/athletes/{existing.id}',
                                             json={'accommodationRequirement': 'REQUIRED'})
            assert manual.status_code == 200, manual.json
        retained = booking([existing])
        retained.check_in_date = existing.arrival_date
        retained.check_out_date = existing.departure_date
        db.session.commit()
        before = protected_housing_snapshot(existing.id)
    source_ids = [int(row['versionId']) for row in draft['session']['submissions']]
    source_json = {source_id: db.session.get(ImportSessionVersion, source_id).preview_json
                   for source_id in source_ids}

    joint = compose(draft, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    person, = preview['people']
    assert len(person['competitionIds']) == 2
    assert {int(row['versionId']) for row in person['sourceRows']} == set(source_ids)
    if existing:
        assert not preview['errors']
        assert person['accommodationRequirement'] == 'REQUIRED'
        assert person.get('sharedWithName') is None
        detail = confirm_with_protected_housing(joint.json, owner, existing.id, before)
        if explicit_decision:
            assert detail['accommodationDecisionLabel'] == 'Abweichung FIS'
            assert 'Unterkunftsbedarf' in detail['fisAccommodationDeviationReasons']
        assert RoomBooking.query.one().id == retained.id
        assert RoomBookingOccupant.query.one().athlete_id == existing.id
    else:
        conflict = next(e for e in preview['warnings'] if e['code'] == 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED')
        assert set(conflict['details']['requirements']) == {'REQUIRED', 'NO_ROOM'}
        assert person['accommodationRequirement'] == 'UNRESOLVED'
        run({'session': joint.json}, owner)
        saved = Athlete.query.one()
        assert saved.accommodation_requirement == 'UNRESOLVED'
        assert saved.accommodation_requirement_import_value is None
        assert saved.room_type is None and saved.shared_with_name is None
        assert len(saved.competitions) == 2 and RoomBooking.query.count() == 0
        client = app.test_client()
        detail = client.get(f'/api/athletes/{saved.id}').json
        assert detail['accommodationCoverage']['openIntervals'] == []
        assert detail['workflowStatus'] == 'CONFLICT'
        from app import _build_room_booking_units
        units, _ = _build_room_booking_units()
        assert str(saved.id) not in {p['athleteId'] for u in units for p in u['occupants']}
        from accommodation_requirements import require_assignable
        from accommodation_split import SplitError
        with pytest.raises(SplitError, match='Unterkunftsbedarf offen'):
            require_assignable(saved)
        rejected = client.post(f'/api/assignments/persons/{saved.id}/segments', json={
            'checkInDate': '2027-03-04', 'checkOutDate': '2027-03-22',
        })
        assert rejected.status_code == 400
        assert rejected.json['reasonCode'] == 'UNRESOLVED_ASSIGNMENT_FORBIDDEN'
        unchanged = client.patch(f'/api/athletes/{saved.id}', json={'accommodationRequirement': None})
        assert unchanged.status_code == 200 and unchanged.json['accommodationRequirement'] == 'UNRESOLVED'
        change = client.patch(f'/api/athletes/{saved.id}', json={'accommodationRequirement': 'REQUIRED'})
        assert change.status_code == 200, change.json
        assert change.json['accommodationCoverage']['openIntervals']
    assert {source_id: db.session.get(ImportSessionVersion, source_id).preview_json
            for source_id in source_ids} == source_json


def test_unresolved_athlete_remains_reported_without_operational_demand(owner):
    snowboard = rows('SB')[:1]
    freestyle = shared_fs()[:1]
    snowboard[0]['Room_type'] = 'No room'
    upload(owner, 'FS', freestyle)
    draft = upload(owner, 'SB', snowboard)
    joint = compose(draft, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert preview['people'][0]['accommodationRequirement'] == 'UNRESOLVED'
    assert {r['topLevelDiscipline']: r['athleteQuotaUsed'] for r in preview['athleteQuotaChecks']} == {
        'Freestyle': 1, 'Snowboard': 1,
    }
    run({'session': joint.json}, owner)
    athlete = Athlete.query.one()
    client = app.test_client()
    planning = client.get('/api/athletes/arrival-planning').json
    assert planning['reportedCount'] == 1
    area, = planning['rows']
    assert [p['personId'] for p in area['people']] == [str(athlete.id)]
    assert area['selectedPersonIds'] == []
    quotas = client.get('/api/official-quotas?nationCode=ARG&includeOperational=true').json
    assert quotas['rows'] and all(r['athletesEntered'] == 1 for r in quotas['rows'])
    assert quotas['operationalQuota']['rows']
    for row in quotas['operationalQuota']['rows']:
        assert row['expectedAthletes'] == 0
        assert row['singleRoomsRequested'] == row['singleRoomsUsed'] == 0
    assert client.get(f'/api/athletes/{athlete.id}').json['accommodationCoverage']['openIntervals'] == []


@pytest.mark.parametrize('manual_requirement', ['REQUIRED', 'NO_ROOM', 'NO_DISPO', None])
def test_identical_shared_reimport_preserves_explicit_accommodation_decision(owner, manual_requirement):
    from models import ImportSessionVersion

    freestyle = staff('FS', 'Double shared')
    snowboard = staff('SB', 'No room')
    workbooks = {}
    _, draft, _ = paired(owner, 'FS', 'SB', left=freestyle, right=snowboard, workbooks=workbooks)
    source_ids = [int(row['versionId']) for row in draft['session']['submissions']]
    source_json = {source_id: db.session.get(ImportSessionVersion, source_id).preview_json
                   for source_id in source_ids}
    joint = compose(draft, owner)
    run({'session': joint.json}, owner)
    athlete = Athlete.query.one()
    assert athlete.accommodation_requirement == 'UNRESOLVED'
    original_id = athlete.id
    memberships = {comp.id for comp in athlete.competitions}
    if manual_requirement is not None:
        changed = app.test_client().patch(
            f'/api/athletes/{original_id}', json={'accommodationRequirement': manual_requirement})
        assert changed.status_code == 200, changed.json
        assert changed.json['accommodationRequirement'] == manual_requirement
        assert changed.json['accommodationRequirementSource'] == 'MANUAL'

    same = upload(owner, 'SB', snowboard, workbooks=workbooks)
    assert same['knownFiles']
    joint = compose(same, owner)
    assert joint.status_code == 200, joint.json
    person, = joint.json['preview']['people']
    assert person['accommodationRequirement'] == (manual_requirement or 'UNRESOLVED')
    if manual_requirement is None:
        assert person['accommodationRequirementReviewRequired']
        assert person['roomType'] is None
    run({'session': joint.json}, owner)
    retained = Athlete.query.one()
    assert retained.id == original_id
    assert retained.accommodation_requirement == (manual_requirement or 'UNRESOLVED')
    assert retained.accommodation_requirement_source == ('MANUAL' if manual_requirement else 'IMPORT')
    assert {comp.id for comp in retained.competitions} == memberships
    assert {source_id: db.session.get(ImportSessionVersion, source_id).preview_json
            for source_id in source_ids} == source_json

    if manual_requirement != 'REQUIRED':
        return
    # A new source revision may retain protected live housing while preserving
    # both contradictory source wishes for the existing FIS deviation view.
    changed_source = upload(owner, 'SB', [{**snowboard[0], 'Lastupdate': '02.11.2026 12:00'}])
    changed_joint = compose(changed_source, owner)
    assert changed_joint.status_code == 200, changed_joint.json
    assert not changed_joint.json['preview']['errors']
    run({'session': changed_joint.json}, owner)
    retained = Athlete.query.one()
    assert retained.id == original_id
    assert (retained.accommodation_requirement, retained.accommodation_requirement_source) == ('REQUIRED', 'MANUAL')

    from models import RoomBooking, RoomBookingOccupant
    from test_safe_reimport import booking
    booking_id = booking([retained]).id
    same_again = upload(owner, 'SB', snowboard, workbooks=workbooks)
    booked_joint = compose(same_again, owner)
    assert booked_joint.status_code == 200, booked_joint.json
    assert not booked_joint.json['preview']['errors']
    run({'session': booked_joint.json}, owner)
    assert RoomBooking.query.one().id == booking_id
    assert RoomBookingOccupant.query.one().athlete_id == original_id
    assert Athlete.query.one().accommodation_requirement == 'REQUIRED'


def test_changed_source_retains_booked_manual_person_and_defers_source_partner(owner):
    from models import RoomBooking, RoomBookingOccupant
    from test_safe_reimport import booking

    def pair(part, room_type, revision=None):
        people = []
        for index, (firstname, staff_id, fis_code) in enumerate((
                ('Protected', 'protected', '9901001'), ('Dependent', 'dependent', '9901002'))):
            person = rows(part)[index]
            person.update(Firstname=firstname, Lastname='Official', Nationcode='ITA', Function='NSA Coach',
                Fiscode=fis_code, Room_type=room_type, Arrival_date='13.03.2027', Departure_date='22.03.2027')
            person['Competitorid/Staff ID'] = staff_id
            if revision:
                person['Lastupdate'] = revision
            people.append(person)
        room = [] if room_type == 'No room' else [dict(Firstname='Protected', Lastname='Official', Nationcode='ITA',
            Room_type='Double shared', Arrival_date='13.03.2027', Departure_date='22.03.2027',
            **{'Shared with Name': 'Official, Dependent'})]
        return people, room

    fs_people, fs_room = pair('FS', 'Double shared')
    sb_people, sb_room = pair('SB', 'No room')
    upload(owner, 'FS', data=fs_people, room_data=fs_room)
    sb = upload(owner, 'SB', data=sb_people, room_data=sb_room)
    initial = compose(sb, owner)
    assert initial.status_code == 200, initial.json
    assert len([i for i in initial.json['preview']['warnings']
                if i['code'] == 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED']) == 2
    run({'session': initial.json}, owner)

    protected = Athlete.query.filter_by(competitor_id='protected').one()
    dependent = Athlete.query.filter_by(competitor_id='dependent').one()
    protected.accommodation_requirement = 'REQUIRED'
    protected.accommodation_requirement_source = 'MANUAL'
    db.session.commit()
    booking_id = booking([protected]).id

    changed_people, changed_room = pair('FS', 'Double shared', '02.11.2026 12:00')
    changed = upload(owner, 'FS', data=changed_people, room_data=changed_room)
    joint = compose(changed, owner)
    assert joint.status_code == 200, joint.json
    assert not joint.json['preview']['errors']
    warning_keys = {i['details']['personKey'] for i in joint.json['preview']['warnings']
                    if i['code'] == 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED'}
    dependent_key = next(p['matchKey'] for p in joint.json['preview']['people']
                         if p['competitorId'] == 'dependent')
    assert warning_keys == {dependent_key}
    run({'session': joint.json}, owner)

    db.session.expire_all()
    assert RoomBooking.query.one().id == booking_id
    assert RoomBookingOccupant.query.one().athlete_id == protected.id
    assert (protected.accommodation_requirement, protected.accommodation_requirement_source) == ('REQUIRED', 'MANUAL')
    assert dependent.accommodation_requirement == 'UNRESOLVED'
    assert dependent.shared_with_name is None


def test_ita_originals_import_shared_requests_as_source_evidence(owner):
    from app import _build_room_booking_units
    from models import ImportSessionVersion, RoomBooking

    files = {}
    for part in ('FS', 'SB'):
        pair = [os.environ.get(f'ITA_{part}_{suffix}') for suffix in ('ENTRIES', 'ROOMS')]
        if not all(path and Path(path).is_file() for path in pair):
            pytest.skip('ITA originals supplied via ITA_SB/FS_ENTRIES/ROOMS')
        files[part] = tuple(map(Path, pair))

    first = aut_upload(owner, files['FS'])
    assert first.status_code == 200, first.json
    proposal = aut_upload(owner, files['SB'])
    assert proposal.status_code == 422, proposal.json
    assert len(proposal.json['details']['candidates']) == 5
    assert confirm(proposal.json).status_code == 201
    second = aut_upload(owner, files['SB'])
    assert second.status_code == 200, second.json
    assert review(second.json, owner).status_code == 409
    source_ids = [int(row['versionId']) for row in second.json['session']['submissions']]
    sources_before = {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids}
    joint = compose(second.json, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert preview['errors'] == []
    quotas = lambda data: {row['topLevelDiscipline']: row['athleteQuotaUsed'] for row in data['athleteQuotaChecks']}
    assert quotas(preview) == {**quotas(first.json), **quotas(second.json)}
    assert len(preview['people']) == 69
    assert sum(p['function'].lower() == 'athlete' for p in preview['people']) == 35
    assert sum(p['accommodationRequirement'] == 'UNRESOLVED' for p in preview['people']) == 5
    assert len([r for r in preview['rooms'] if r.get('sourceOnlyPartner')]) == 3
    client = app.test_client()
    target = next(p for p in preview['people'] if p['lastname'] == 'PALA')
    url = f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{target['matchKey']}"
    excluded = client.patch(url, json={'accommodationRequirement': 'NO_DISPO'})
    assert excluded.status_code == 200, excluded.json
    staged = next(p for p in excluded.json['preview']['people'] if p['matchKey'] == target['matchKey'])
    assert staged['accommodationRequirement'] == 'NO_DISPO'
    assert staged['fisAccommodationDeviationReasons'] == ['No Dispo']
    # The PATCH response uses its prepared plan. Independent readers still
    # resolve the current state, and must get the same reviewed values.
    independent = client.get(f"/api/import/sessions/{joint.json['id']}?eventId={owner.id}")
    assert independent.status_code == 200, independent.json
    for field in ('people', 'rooms', 'changePlan', 'planStale'):
        assert excluded.json['preview'][field] == independent.json['preview'][field]
    assert excluded.json['preview']['planStale'] is False
    rechecked = compose(second.json, owner)
    assert rechecked.status_code == 200, rechecked.json
    assert next(p for p in rechecked.json['preview']['people'] if p['matchKey'] == target['matchKey'])['accommodationRequirement'] == 'NO_DISPO'
    restored = client.patch(url, json={'accommodationRequirement': None})
    assert restored.status_code == 200, restored.json
    assert next(p for p in restored.json['preview']['people'] if p['matchKey'] == target['matchKey'])['accommodationRequirement'] == 'UNRESOLVED'
    athlete_to_exclude = next(p for p in restored.json['preview']['people'] if p['function'].lower() == 'athlete')
    athlete_path = f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{athlete_to_exclude['matchKey']}"
    joint = client.patch(athlete_path, json={'accommodationRequirement': 'NO_DISPO'})
    assert joint.status_code == 200, joint.json
    assert quotas(joint.json['preview']) == quotas(preview)
    memberships = {p['matchKey']: set(map(str, p['competitionIds'])) for p in preview['people']}
    run({'session': joint.json}, owner)

    people = Athlete.query.all()
    assert len(people) == 69
    assert {p.fis_code or p.competitor_id: {str(c.id) for c in p.competitions} for p in people} == memberships
    unresolved = {str(p.id) for p in people if p.accommodation_requirement == 'UNRESOLVED'}
    excluded_athlete = Athlete.query.filter_by(fis_code=athlete_to_exclude['fisCode']).one()
    assert excluded_athlete.accommodation_requirement == 'NO_DISPO'
    assert excluded_athlete.accommodation_requirement_source == 'MANUAL'
    assert len(unresolved) == 5
    klotz = Athlete.query.filter_by(lastname='KLOTZ', firstname='Siegmar').one()
    pala = Athlete.query.filter_by(lastname='PALA', firstname='Bartolomeo').one()
    assert klotz.accommodation_requirement == 'REQUIRED'
    assert klotz.shared_with_name is None
    client = app.test_client()
    detail = client.get(f'/api/athletes/{pala.id}').json
    assert len(detail['reportedAccommodationRequests']) == 2
    assert {r['partner'] for r in detail['reportedAccommodationRequests'] if r['partner']} == {'KLOTZ, Siegmar'}
    assert not detail['accommodationCoverage']['openIntervals']
    units, _ = _build_room_booking_units()
    occupants = [{p['athleteId'] for p in u['occupants']} for u in units]
    assert {str(klotz.id)} in occupants
    assert not any(group & unresolved for group in occupants)
    assert RoomBooking.query.count() == 0

    def repeat_original():
        again = aut_upload(owner, files['SB'])
        assert again.status_code == 200, again.json
        recomposed = compose(again.json, owner)
        assert recomposed.status_code == 200, recomposed.json
        assert recomposed.json['preview']['errors'] == []
        assert len([r for r in recomposed.json['preview']['rooms'] if r.get('sourceOnlyPartner')]) == 3
        run({'session': recomposed.json}, owner)

    repeat_original()
    assert excluded_athlete.accommodation_requirement == 'NO_DISPO'
    assert excluded_athlete.accommodation_requirement_source == 'MANUAL'
    assert pala.accommodation_requirement == 'UNRESOLVED'
    for value in ('REQUIRED', 'NO_ROOM', 'NO_DISPO'):
        edited = client.patch(f'/api/athletes/{pala.id}', json={'accommodationRequirement': value})
        assert edited.status_code == 200, edited.json
        repeat_original()
        assert pala.accommodation_requirement == value
        assert pala.accommodation_requirement_source == 'MANUAL'
        units, _ = _build_room_booking_units()
        assert not any({str(pala.id), str(klotz.id)} <= {p['athleteId'] for p in u['occupants']} for u in units)

    patch_url = f'/api/athletes/{pala.id}'
    departure = pala.departure_date
    selected = client.patch(patch_url, json={
        'accommodationRequirement': 'REQUIRED', 'roomType': 'Double shared', 'sharedWithName': 'KLOTZ, Siegmar',
    })
    assert selected.status_code == 200, selected.json
    assert selected.json['accommodationDecisionLabel'] == 'Abweichung FIS'
    assert pala.departure_date == departure
    assert client.patch(patch_url, json={'returnToFis': True}).status_code == 409
    repeat_original()
    assert (pala.accommodation_requirement, pala.room_type, pala.shared_with_name) == ('REQUIRED', 'Double shared', 'KLOTZ, Siegmar')
    assert next(row for row in client.get('/api/athletes').json if row['id'] == str(pala.id))['accommodationDecisionLabel'] == 'Abweichung FIS'
    no_dispo = client.patch(patch_url, json={'accommodationRequirement': 'NO_DISPO'})
    assert no_dispo.status_code == 200
    assert no_dispo.json['accommodationDecisionLabel'] == 'Nicht disponieren'
    assert no_dispo.json['hasFisAccommodationDeviation'] is True
    listed = next(row for row in client.get('/api/athletes').json if row['id'] == str(pala.id))
    assert listed['accommodationDecisionLabel'] == 'Nicht disponieren'
    assert listed['hasFisAccommodationDeviation'] is True
    assert client.patch(patch_url, json={'accommodationRequirement': 'REQUIRED'}).status_code == 200
    assert pala.shared_with_name == 'KLOTZ, Siegmar'

    regular_url = f'/api/athletes/{klotz.id}'
    confirmed_wish = client.patch(regular_url, json={
        'accommodationRequirement': 'REQUIRED', 'roomType': 'Double shared', 'sharedWithName': 'PALA, Bartolomeo',
    })
    assert confirmed_wish.status_code == 200, confirmed_wish.json
    assert confirmed_wish.json['accommodationDecisionLabel'] == 'FIS-Meldung bestätigt'
    assert confirmed_wish.json['hasFisAccommodationDeviation'] is False
    assert client.patch(regular_url, json={'returnToFis': True}).json['accommodationDecisionLabel'] == 'FIS-Meldung'

    # A changed partner date in the Room List cannot inherit clearance from the prior snapshot.
    changed_rooms = io.BytesIO()
    source = pd.read_excel(files['SB'][1])
    source.loc[source['Lastname'] == 'THIEBAT', 'Shared with\nDeparture_date'] = '14.03.2027'
    source.to_excel(changed_rooms, index=False, sheet_name='Data')
    changed_rooms.seek(0)
    changed = client.post('/api/import/fis/preview', data={
        'eventId': str(owner.id), 'createSession': 'true',
        'entriesList': (io.BytesIO(files['SB'][0].read_bytes()), files['SB'][0].name),
        'roomListDetailed': (changed_rooms, files['SB'][1].name),
        'reuseKnownFiles': 'true', 'snapshotScope': 'AUTO',
    })
    assert changed.status_code == 200, changed.json
    assert not changed.json.get('reusedKnownFiles')
    changed_joint = compose(changed.json, owner)
    assert changed_joint.status_code == 200, changed_joint.json
    assert review({'session': changed_joint.json}, owner).status_code == 409

    from test_safe_reimport import booking
    booking_id = booking([klotz]).id
    assert client.patch(regular_url, json={'roomType': 'Single'}).status_code == 409
    assert klotz.room_type == 'Double shared'
    same = aut_upload(owner, files['SB'])
    restored = compose(same.json, owner)
    assert restored.status_code == 200, restored.json
    assert not restored.json['preview']['errors']
    run({'session': restored.json}, owner)
    assert RoomBooking.query.one().id == booking_id
    booked_no_dispo = client.patch(regular_url, json={'accommodationRequirement': 'NO_DISPO'})
    assert booked_no_dispo.status_code == 200
    assert booked_no_dispo.json['accommodationCoverage']['segments']
    grouped = client.get('/api/room-bookings/grouped')
    assert grouped.status_code == 200
    occupant, = grouped.json[0]['occupants']
    assert occupant['athlete']['fisAccommodationDeviationReasons'] == ['No Dispo']
    from test_import_performance import sql_count
    from routes.athletes import fis_accommodation_decisions
    # Measure the projection with loaded people, as on the production read paths.
    loaded = Athlete.query.filter(Athlete.id.in_([klotz.id, pala.id, excluded_athlete.id])).all()
    with sql_count() as queries:
        single = fis_accommodation_decisions([klotz])
    with sql_count() as many_queries:
        multiple = fis_accommodation_decisions(loaded)
    assert single[klotz.id] == multiple[klotz.id]
    assert len(queries) == len(many_queries) <= 2

    assert RoomBooking.query.one().id == booking_id

    assert {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids} == sources_before

def test_no_dispo_without_comparable_fis_source_is_not_a_deviation():
    from types import SimpleNamespace
    from routes.athletes import add_accommodation_decision

    athlete = SimpleNamespace(accommodation_requirement='NO_DISPO', accommodation_requirement_source='MANUAL',
                              room_type=None, shared_with_name=None)
    for requests in ([], [{'roomType': 'keine Angabe', 'partner': None}]):
        result = {}
        add_accommodation_decision(result, athlete, requests)
        assert result == {'accommodationDecisionLabel': 'Nicht disponieren', 'hasFisAccommodationDeviation': False}

    athlete.accommodation_requirement = 'REQUIRED'
    athlete.room_type = 'Double shared'
    athlete.shared_with_name = 'Current Partner'
    request = {'roomType': 'Double shared', 'partner': None}
    result = {}
    add_accommodation_decision(result, athlete, [request])
    assert result['hasFisAccommodationDeviation'] is False
    assert 'matchesDecision' not in request

    add_accommodation_decision(result, athlete, [{'roomType': 'Single', 'partner': 'Reported Partner'}])
    assert result['fisAccommodationDeviationReasons'] == ['Zimmerpartner', 'Zimmertyp']


@pytest.mark.parametrize('first,second', [('SB', 'FS'), ('FS', 'SB')])
def test_ita_originals_after_one_sport_was_imported(owner, first, second):
    files = {}
    for part in ('FS', 'SB'):
        pair = [os.environ.get(f'ITA_{part}_{suffix}') for suffix in ('ENTRIES', 'ROOMS')]
        if not all(path and Path(path).is_file() for path in pair):
            pytest.skip('ITA originals supplied via ITA_SB/FS_ENTRIES/ROOMS')
        files[part] = tuple(map(Path, pair))

    initial = aut_upload(owner, files[first])
    assert initial.status_code == 200, initial.json
    run(initial.json, owner)
    original_ids = {p.id for p in Athlete.query.all()}
    upload_second = aut_upload(owner, files[second])
    assert upload_second.status_code == 422, upload_second.json
    assert len(upload_second.json['details']['candidates']) == 5
    assert confirm(upload_second.json).status_code == 201
    next_source = aut_upload(owner, files[second])
    assert next_source.status_code == 200, next_source.json
    duplicate = aut_upload(owner, files[second], reuse=True)
    assert duplicate.status_code == 200 and duplicate.json["reusedKnownFiles"]
    assert not duplicate.json["alreadyImported"]
    assert duplicate.json["session"]["currentVersionId"] == next_source.json["session"]["currentVersionId"]
    joint = compose(next_source.json, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert not preview['errors'], [e['code'] for e in preview['errors']]
    assert len(preview['people']) == 69
    assert sum(p['accommodationRequirement'] == 'UNRESOLVED' for p in preview['people']) == 5
    run({'session': joint.json}, owner)
    people = Athlete.query.all()
    assert len(people) == 69 and original_ids <= {p.id for p in people}
    assert sum(p.accommodation_requirement == 'UNRESOLVED' for p in people) == 5
    version_count = ImportSessionVersion.query.count()
    for part in (first, second):
        duplicate = aut_upload(owner, files[part], reuse=True)
        assert duplicate.status_code == 200, duplicate.json
        assert duplicate.json["reusedKnownFiles"] and duplicate.json["alreadyImported"]
        assert not duplicate.json["knownFilesRequiresReview"]
        assert ImportSessionVersion.query.count() == version_count
    # Same bytes after a change to the existing review context still require review.
    owner.name = 'Isolation fixture with updated event context'
    db.session.commit()
    duplicate = aut_upload(owner, files[first], reuse=True)
    assert duplicate.status_code == 200, duplicate.json
    assert duplicate.json["reusedKnownFiles"] and duplicate.json["knownFilesRequiresReview"]
    assert not duplicate.json["alreadyImported"]
    assert ImportSessionVersion.query.count() == version_count

@pytest.mark.parametrize('booked', [False, True])
def test_partial_import_protects_manual_requirement(owner, booked):
    from test_safe_reimport import booking
    from app import _build_room_booking_units

    _, draft, _ = paired(owner, 'FS', 'SB', left=staff('FS', 'Double shared'),
                         right=staff('SB', 'No room'), import_first=True)
    person = Athlete.query.one()
    person_id = person.id
    booking_id = booking([person]).id if booked else None
    manual = app.test_client().patch(f'/api/athletes/{person_id}', json={'accommodationRequirement': 'NO_DISPO'})
    assert manual.status_code == 200, manual.json
    before = protected_housing_snapshot(person_id)
    joint = compose(draft, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert not preview['errors']
    assert preview['people'][0]['accommodationRequirement'] == 'NO_DISPO'

    detail = confirm_with_protected_housing(joint.json, owner, person_id, before)
    assert detail['accommodationRequirement'] == 'NO_DISPO'
    assert detail['accommodationRequirementSource'] == 'MANUAL'
    assert 'No Dispo' in detail['fisAccommodationDeviationReasons']
    assert detail['accommodationCoverage']['openIntervals'] == []
    assert {segment['bookingId'] for segment in detail['accommodationCoverage']['segments']} == (
        {str(booking_id)} if booked else set())
    units, _ = _build_room_booking_units()
    assert str(person_id) not in {p['athleteId'] for unit in units for p in unit['occupants']}


@pytest.mark.parametrize('room_type', ['Double shared', 'Single'])
def test_joint_import_blocks_changed_protected_stay(owner, room_type):
    from test_safe_reimport import booking

    _, draft, _ = paired(owner, 'FS', 'SB', left=staff('FS', room_type),
                         right=staff('SB', 'No room', departure='23.03.2027'), import_first=True)
    person = Athlete.query.one()
    person_id = person.id
    booking([person])
    before = protected_housing_snapshot(person_id)

    corrected = upload(owner, 'FS', data=staff('FS', room_type, departure='23.03.2027'))
    assert corrected['session']['id'] == draft['session']['id']
    joint = compose(corrected, owner)
    assert joint.status_code == 200, joint.json
    assert any(error['code'] == 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
               for error in joint.json['preview']['errors'])
    assert review({'session': joint.json}, owner).status_code == 409
    sid = joint.json['id']
    response = app.test_client().post(f'/api/import/sessions/{sid}/import?eventId={owner.id}',
                                      json={'versionId': joint.json['currentVersionId']})
    assert response.status_code == 409
    assert protected_housing_snapshot(person_id) == before
    assert len(db.session.get(Athlete, person_id).competitions) == 1


def test_explicit_shared_stay_deferral_imports_one_person_without_fabricating_dates(owner):
    _, b, _ = paired(owner, left=staff('SB', arrival='16.03.2027', departure='21.03.2027'),
                     right=staff('FS', arrival='09.03.2027', departure='15.03.2027'))
    joint = compose(b, owner)
    assert joint.status_code == 200
    session = joint.json
    preview = session['preview']
    key = preview['people'][0]['matchKey']
    api = app.test_client()
    endpoint = f"/api/import/sessions/{session['id']}/accommodation-requirements/{key}"
    command = {'versionId': session['currentVersionId'], 'accommodationRequirement': 'UNRESOLVED'}
    saved = api.patch(endpoint, json={**command, 'planDigest': preview['changePlan']['digest']})
    assert saved.status_code == 200, saved.json
    assert not saved.json['preview']['errors']
    assert saved.json['preview']['people'][0]['arrivalDate'] is None
    reset = api.patch(endpoint, json={**command, 'accommodationRequirement': None,
                                      'planDigest': saved.json['preview']['changePlan']['digest']})
    assert reset.status_code == 200, reset.json
    assert any(i['code'] == 'IMPORT_SHARED_STAY_SECTIONS' for i in reset.json['preview']['errors'])
    saved = api.patch(endpoint, json={**command, 'planDigest': reset.json['preview']['changePlan']['digest']})
    assert saved.status_code == 200, saved.json
    run({'session': saved.json}, owner)
    person = Athlete.query.one()
    assert person.accommodation_requirement == 'UNRESOLVED'
    assert person.arrival_date is None and person.departure_date is None
    assert person.shared_with_name is None and not person.room_booking_memberships
    repeated = compose({'session': saved.json}, owner)
    assert repeated.status_code == 200, repeated.json
    assert not repeated.json['preview']['errors']
    run({'session': repeated.json}, owner)
    assert Athlete.query.count() == 1


def fra_style_workbooks(owner, room_type, nation='FRA'):
    """Two synthetic officials, explicitly linked across sports."""
    def source(part, wish):
        people = []
        for i in range(2):
            person = staff(part, wish)[0]
            person.update(Firstname=f'Synthetic{i}', Nationcode=nation)
            person['Competitorid/Staff ID'] = f'{nation.lower()}-{part}-{i}'
            people.append(person)
        return people

    freestyle, snowboard = source('FS', room_type), source('SB', 'No room')
    workbooks = {}
    fs = upload(owner, 'FS', freestyle, workbooks=workbooks)
    proposal = upload(owner, 'SB', snowboard, expected=422, workbooks=workbooks)
    assert proposal['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert len(proposal['details']['candidates']) == 2
    accepted = confirm(proposal)
    assert accepted.status_code == 201, accepted.json
    sb = upload(owner, 'SB', snowboard, workbooks=workbooks)
    return fs, sb, snowboard, workbooks


@pytest.mark.parametrize('room_type', ['Single', 'Double alone'])
@pytest.mark.parametrize('nation', ['FRA', 'SUI', 'NZL', 'AUS'])
def test_fra_style_binary_conflicts_import_and_keep_decision_on_identical_reimport(owner, room_type, nation):
    # Synthetic cross-nation cases, not the live review versions.
    fs, sb, snowboard, workbooks = fra_style_workbooks(owner, room_type, nation)
    source_ids = [int(uploaded['session']['currentVersionId']) for uploaded in (fs, sb)]
    sources = {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids}
    joint = compose(sb, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert preview['errors'] == []
    assert len(preview['people']) == 2
    assert {p['accommodationRequirement'] for p in preview['people']} == {'UNRESOLVED'}
    assert all(len(p['sourceRows']) == 2 for p in preview['people'])
    assert run({'session': joint.json}, owner)['summary']['peopleCreated'] == 2
    saved = Athlete.query.order_by(Athlete.id).all()
    ids = [person.id for person in saved]
    assert all(person.accommodation_requirement == 'UNRESOLVED' and person.room_type is None for person in saved)
    assert RoomBooking.query.count() == 0
    client = app.test_client()
    detail = client.get(f'/api/athletes/{ids[0]}').json
    assert {row['roomType'].lower() for row in detail['reportedAccommodationRequests']} == {room_type.lower(), 'no room'}
    response = client.patch(f'/api/athletes/{ids[0]}', json={'accommodationRequirement': 'NO_ROOM'})
    assert response.status_code == 200, response.json
    repeated = upload(owner, 'SB', snowboard, workbooks=workbooks)
    rechecked = compose(repeated, owner)
    assert rechecked.status_code == 200 and not rechecked.json['preview']['errors'], rechecked.json
    assert run({'session': rechecked.json}, owner)['summary']['peopleCreated'] == 0
    assert [(person.id, person.accommodation_requirement, person.accommodation_requirement_source)
            for person in Athlete.query.order_by(Athlete.id)] == [
        (ids[0], 'NO_ROOM', 'MANUAL'), (ids[1], 'UNRESOLVED', 'IMPORT')]
    assert RoomBooking.query.count() == 0
    assert {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids} == sources



@pytest.mark.parametrize('requirement', ['REQUIRED', 'NO_ROOM'])
@pytest.mark.parametrize('import_first', [False, True])
def test_joint_review_resolves_safe_source_requirement_before_import(owner, requirement, import_first):
    if import_first:
        _, sb, _ = paired(owner, 'FS', 'SB', left=staff('FS', 'Double alone'),
                          right=staff('SB', 'No room'), import_first=True)
    else:
        _, sb, _, _ = fra_style_workbooks(owner, 'Double alone', 'FRA')
    joint = compose(sb, owner)
    assert joint.status_code == 200, joint.json
    person = joint.json['preview']['people'][0]
    assert person['accommodationRequirement'] == 'UNRESOLVED'
    updated = app.test_client().patch(
        f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{person['matchKey']}",
        json=dict(accommodationRequirement=requirement, versionId=joint.json['currentVersionId'],
                  planDigest=joint.json['preview']['changePlan']['digest']))
    assert updated.status_code == 200, updated.json
    saved = next(p for p in updated.json['preview']['people'] if p['matchKey'] == person['matchKey'])
    assert saved['accommodationRequirement'] == requirement
    assert saved.get('sharedWithName') is None
    assert RoomBooking.query.count() == 0

def staggered_fra_pair(owner, *, changed_person_stay=False):
    periods = [('06.03.2027','21.03.2027'), ('12.03.2027','22.03.2027')]
    workbooks = {}
    people = {}
    for part in ('FS', 'SB'):
        people[part] = []
        for i, (start, end) in enumerate(periods):
            person = staff(part, 'Double shared' if part == 'FS' else 'No room', start, end)[0]
            person.update(Firstname=f'Synthetic{i}', Nationcode='FRA')
            person['Competitorid/Staff ID'] = f'fra-staggered-{part}-{i}'
            if changed_person_stay and part == 'SB' and i == 0:
                person['Arrival_date'] = '07.03.2027'
            people[part].append(person)
    rooms = [dict(Firstname=f'Synthetic{i}', Lastname='Official', Nationcode='FRA',
                  Room_type='Double shared', Arrival_date=start, Departure_date=end,
                  **{'Shared with Name': f'Official, Synthetic{1-i}'})
             for i, (start,end) in enumerate(periods)]
    fs = upload(owner,'FS',people['FS'],room_data=rooms,workbooks=workbooks)
    proposal = upload(owner,'SB',people['SB'],expected=422,workbooks=workbooks)
    assert proposal['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert len(proposal['details']['candidates']) == 2
    confirmed = confirm(proposal)
    assert confirmed.status_code == 201, confirmed.json
    sb = upload(owner,'SB',people['SB'],workbooks=workbooks)
    return fs, sb, people['SB'], workbooks


def test_fra_staggered_reciprocal_partner_stays_import_without_operational_pair(owner):
    fs, sb, snowboard, workbooks = staggered_fra_pair(owner)
    source_ids = [int(uploaded['session']['currentVersionId']) for uploaded in (fs,sb)]
    sources = {i: db.session.get(ImportSessionVersion,i).preview_json for i in source_ids}
    joint = compose(sb,owner)
    assert joint.status_code == 200 and not joint.json['preview']['errors'], joint.json
    preview = joint.json['preview']
    assert len(preview['rooms']) == 2 and all(room['sourceOnlyPartner'] for room in preview['rooms'])
    run({'session':joint.json},owner)
    client = app.test_client()
    saved = Athlete.query.order_by(Athlete.firstname).all()
    ids = [person.id for person in saved]
    assert len(saved) == 2
    for i, (person, (start,end)) in enumerate(zip(saved, [('2027-03-06','2027-03-21'), ('2027-03-12','2027-03-22')])):
        assert person.accommodation_requirement == 'UNRESOLVED' and person.shared_with_name is None
        assert (person.arrival_date.isoformat(),person.departure_date.isoformat()) == (start,end)
        requests = {row['family']: row for row in client.get(f'/api/athletes/{person.id}').json['reportedAccommodationRequests']}
        assert requests['Freestyle']['partner'] == f'Synthetic{1-i} Official'
        assert requests['Snowboard']['roomType'].lower() == 'no room'
        assert all((row['arrivalDate'],row['departureDate']) == (start,end) for row in requests.values())
    assert RoomBooking.query.count() == 0
    repeated = upload(owner,'SB',snowboard,workbooks=workbooks)
    recheck = compose(repeated,owner)
    assert recheck.status_code == 200 and not recheck.json['preview']['errors'], recheck.json
    assert run({'session':recheck.json},owner)['summary']['peopleCreated'] == 0
    response = client.patch(f'/api/athletes/{ids[0]}',json={'accommodationRequirement':'NO_ROOM'})
    assert response.status_code == 200 and response.json['accommodationRequirement'] == 'NO_ROOM'
    recheck = compose(repeated,owner)
    assert recheck.status_code == 200 and not recheck.json['preview']['errors'], recheck.json
    assert run({'session':recheck.json},owner)['summary']['peopleCreated'] == 0
    assert [(person.id, person.accommodation_requirement) for person in Athlete.query.order_by(Athlete.firstname)] == [
        (ids[0],'NO_ROOM'), (ids[1],'UNRESOLVED')]
    assert {i: db.session.get(ImportSessionVersion,i).preview_json for i in source_ids} == sources



def test_changed_reimport_reopens_staggered_source_pair_without_assigning_partner(owner):
    import pandas as pd
    _, sb, snowboard, workbooks = staggered_fra_pair(owner)
    run({'session': compose(sb, owner).json}, owner)
    entries, rooms = [pd.read_excel(io.BytesIO(data)).to_dict('records') for data in workbooks['FS']]
    upload(owner, 'FS', entries[::-1], room_data=rooms)
    draft = compose(upload(owner, 'SB', snowboard[::-1]), owner).json
    preview = draft['preview']
    assert not preview['errors']
    person = preview['people'][0]
    path = f"/api/import/sessions/{draft['id']}"
    saved = app.test_client().patch(f"{path}/accommodation-requirements/{person['matchKey']}", json={
        'versionId': draft['currentVersionId'], 'planDigest': preview['changePlan']['digest'],
        'accommodationRequirement': 'NO_ROOM',
    })
    assert saved.status_code == 200, saved.json.get('error')
    checked = app.test_client().post(f'{path}/recheck')
    assert checked.status_code == 200 and not checked.json['preview']['errors']
    run({'session': checked.json}, owner)
    assert {p.accommodation_requirement for p in Athlete.query.all()} == {'NO_ROOM', 'UNRESOLVED'}
    assert all(not p.shared_with_name for p in Athlete.query.all())
    assert RoomBooking.query.count() == 0


def test_fra_partner_deferral_keeps_same_person_stay_conflict_blocking(owner):
    _, sb, _, _ = staggered_fra_pair(owner, changed_person_stay=True)
    joint = compose(sb,owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    conflict = next(error for error in preview['errors'] if 'arrivalDate' in error.get('details', {}).get('fields', ()))
    key = conflict['details']['personKey']
    response = app.test_client().patch(f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{key}", json={
        'versionId':joint.json['currentVersionId'], 'planDigest':preview['changePlan']['digest'],
        'accommodationRequirement':'UNRESOLVED',
    })
    assert response.status_code == 409 and response.json['error'] == 'ACCOMMODATION_DEFERRAL_UNSAFE'
    assert review({'session':joint.json},owner).status_code == 409


def test_fra_saves_reported_stay_when_resolving_legacy_open_person(owner):
    fs, sb, _, _ = staggered_fra_pair(owner)
    joint = compose(sb, owner)
    assert joint.status_code == 200 and not joint.json['preview']['errors'], joint.json
    run({'session': joint.json}, owner)
    first, second = Athlete.query.order_by(Athlete.firstname).all()
    # Existing drafts can have open operative dates from explicit shared deferral.
    for person in (first, second):
        person.arrival_date = person.departure_date = None
    db.session.commit()
    source_ids = [int(uploaded['session']['currentVersionId']) for uploaded in (fs, sb)]
    sources = {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids}
    client = app.test_client()
    expected = {'arrivalDate': None, 'departureDate': None}
    endpoint = f'/api/athletes/{second.id}'
    details = client.get(endpoint).json
    wish = next(row for row in details['reportedAccommodationRequests'] if row['family'] == 'Freestyle')
    command = {'expectedStayDates': expected, 'accommodationRequirement': 'REQUIRED',
               'roomType': wish['roomType'], 'sharedWithName': wish['partner'],
               'arrivalDate': wish['arrivalDate'], 'departureDate': wish['departureDate']}
    bad = client.patch(endpoint, json={**command, 'departureDate': wish['arrivalDate']})
    assert bad.status_code == 400 and bad.json['field'] == 'departureDate'
    assert db.session.get(Athlete, second.id).accommodation_requirement == 'UNRESOLVED'

    saved = client.patch(endpoint, json=command)
    assert saved.status_code == 200, saved.json
    reopened = client.get(endpoint).json
    assert (reopened['arrivalDate'], reopened['departureDate'], reopened['accommodationRequirement']) == (
        '2027-03-12', '2027-03-22', 'REQUIRED')
    assert reopened['sharedWithName'] == 'Synthetic0 Official'
    assert db.session.get(Athlete, first.id).accommodation_requirement == 'UNRESOLVED'
    assert RoomBooking.query.count() == 0

    stale = client.patch(endpoint, json={**command, 'arrivalDate': '2027-03-11'})
    assert stale.status_code == 409 and stale.json['field'] == 'arrivalDate'
    assert client.get(endpoint).json['arrivalDate'] == '2027-03-12'

    other = f'/api/athletes/{first.id}'
    no_room = next(row for row in client.get(other).json['reportedAccommodationRequests'] if row['family'] == 'Snowboard')
    saved = client.patch(other, json={'accommodationRequirement':'NO_ROOM', 'expectedStayDates':expected,
                                        'arrivalDate':no_room['arrivalDate'], 'departureDate':no_room['departureDate']})
    assert saved.status_code == 200, saved.json
    reopened = client.get(other).json
    assert (reopened['arrivalDate'], reopened['departureDate'], reopened['accommodationRequirement']) == (
        '2027-03-06', '2027-03-21', 'NO_ROOM')
    assert RoomBooking.query.count() == 0
    assert {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids} == sources


def test_aus_october_reference_pair_reports_role_and_stay_conflict(owner):
    """Historical repository fixture only, not the current AUS review 19."""
    def upload_reference(name):
        source = json.loads((Path(__file__).parent / 'fixtures' / 'real_entries' / f'{name}.json').read_text())
        files = {}
        for field, part, filename in [('entries', 'entriesList', 'sourceEntries'), ('rooms', 'roomListDetailed', 'sourceRooms')]:
            stream = io.BytesIO()
            pd.DataFrame(source[field]).to_excel(stream, index=False, sheet_name='Data')
            stream.seek(0)
            files[part] = (stream, source[filename])
        return app.test_client().post('/api/import/fis/preview', data={'eventId': str(owner.id), 'createSession': 'true', **files})

    sb = upload_reference('AUS')
    assert sb.status_code == 200 and len(sb.json['people']) == 58
    proposal = upload_reference('AUS_FREESTYLE')
    assert proposal.status_code == 422 and proposal.json['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert len(proposal.json['details']['candidates']) == 21
    assert confirm(proposal.json).status_code == 201  # Isolated fixture consent, not a live identity decision.
    fs = upload_reference('AUS_FREESTYLE')
    assert fs.status_code == 200 and len(fs.json['people']) == 61
    versions = [int(p.json['session']['currentVersionId']) for p in (sb, fs)]
    saved = {i: db.session.get(ImportSessionVersion, i).preview_json for i in versions}
    result = compose(fs.json, owner)
    assert result.status_code == 409 and result.json['error'] == 'IMPORT_SHARED_PERSON_CONFLICT'
    details = result.json['details']
    assert details['personName'] and set(details['fields']) == {'function', 'arrivalDate', 'roomType', 'accommodationRequirement'}
    values = {s['family']: s['values'] for s in details['sources']}
    assert values['Freestyle']['function'] == 'NSA Coach' and values['Snowboard']['function'] == 'NSA Professional'
    assert values['Freestyle']['accommodationRequirement'] == 'REQUIRED' and values['Snowboard']['accommodationRequirement'] == 'NO_ROOM'
    assert Athlete.query.count() == RoomBooking.query.count() == 0
    assert {i: db.session.get(ImportSessionVersion, i).preview_json for i in versions} == saved


def test_aus_shared_official_keeps_source_roles_and_defers_accommodation(owner):
    left = staff('SB', room='No room')
    left[0]['Function'] = 'NSA Professional'
    right = staff('FS')
    _, latest, _ = paired(owner, left=left, right=right)
    combined = compose(latest, owner)
    assert combined.status_code == 200, combined.json
    person, = combined.json['preview']['people']
    assert person['function'] == 'Official'
    assert person['accommodationRequirement'] == 'UNRESOLVED'
    assert {i['family']: i['function'] for i in person['sourceIdentities']} == {
        'Freestyle': 'NSA Coach', 'Snowboard': 'NSA Professional',
    }
    run({'session': combined.json}, owner)
    saved = Athlete.query.one()
    person_id = saved.id
    assert saved.function == 'Official' and saved.accommodation_requirement == 'UNRESOLVED'
    assert RoomBooking.query.count() == 0
    repeat = upload(owner, 'FS', data=right)
    combined = compose(repeat, owner)
    assert combined.status_code == 200, combined.json
    run({'session': combined.json}, owner)
    assert Athlete.query.one().id == person_id
    assert Athlete.query.one().accommodation_requirement == 'UNRESOLVED'
    assert RoomBooking.query.count() == 0


def test_aus_november_original_sources(owner, monkeypatch):
    directory = os.environ.get('AUS_NOVEMBER_SOURCE_DIR')
    if not directory:
        pytest.skip('Set AUS_NOVEMBER_SOURCE_DIR with the four AUS original workbooks')
    paths = list(Path(directory).glob('ENTRIES*AUS*.xlsx'))
    assert len(paths) == 4

    def send(family, reuse=True):
        entries = next(p for p in paths if f'ENTRIES-LIST_2027_{family}_' in p.name)
        rooms = next(p for p in paths if f'ENTRIES-ROOM-LIST-DETAILED_2027_{family}_' in p.name)
        return app.test_client().post('/api/import/fis/preview', data={
            'eventId': str(owner.id), 'createSession': 'true', 'snapshotScope': 'AUTO',
            'reuseKnownFiles': str(reuse).lower(),
            'entriesList': (io.BytesIO(entries.read_bytes()), entries.name),
            'roomListDetailed': (io.BytesIO(rooms.read_bytes()), rooms.name),
        })

    import excel_import
    parse = excel_import.parse_entries_list

    def legacy_duplicate(*args, **kwargs):
        parsed = parse(*args, **kwargs)
        parsed['errors'].append({'code': 'ENTRY_DUPLICATE_PERSON', 'message': 'Duplicate entry',
                                 'details': {'row': 42, 'previousRow': 41}})
        parsed['cancelledPeople'] = [p for p in parsed['cancelledPeople'] if not p.get('supersededByActiveRow')]
        return parsed

    with monkeypatch.context() as legacy:
        legacy.setattr(excel_import, 'parse_entries_list', legacy_duplicate)
        blocked = send('FS')
    assert [issue['code'] for issue in blocked.json['errors']] == ['ENTRY_DUPLICATE_PERSON']
    previous_id = int(blocked.json['session']['currentVersionId'])
    previous = db.session.get(ImportSessionVersion, previous_id).preview_json
    fs = send('FS')
    assert fs.status_code == 200 and not fs.json['errors'], fs.json
    assert int(fs.json['session']['currentVersionId']) != previous_id
    assert fs.json['session']['id'] == blocked.json['session']['id']
    assert db.session.get(ImportSessionVersion, previous_id).preview_json == previous
    proposal = send('SB')
    assert proposal.status_code == 422 and proposal.json['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED'
    assert confirm(proposal.json).status_code == 201  # Isolated fixture consent.
    sb = send('SB')
    assert sb.status_code == 200 and not sb.json['errors'], sb.json
    result = compose(sb.json, owner)
    assert result.status_code == 200, result.json
    assert not result.json['preview']['errors'], result.json['preview']['errors']
    person, = [p for p in result.json['preview']['people'] if p['lastname'] == 'COX']
    assert person['accommodationRequirement'] == 'UNRESOLVED'
    assert person['function'] == 'Official'
    assert not person['sharedWithName']
    evidence = [p for p in result.json['preview']['cancelledPeople'] if p.get('supersededByActiveRow')]
    assert len(evidence) == 2
    expected_people = len(result.json['preview']['people'])
    assert expected_people == 96
    from test_event_quota_rules import decision

    def approve_fixture_quota(session):
        pending = [a for a in session['approvals'] if a['decision'] == 'PENDING']
        if pending:
            assert review({'session': session}, owner).status_code == 409
        for approval in pending:
            details = approval['quotaDetails']
            if details['decisionKind'] == 'ATHLETE_QUOTA':
                accepted = decision(session['id'], approval['id'], details['uncoveredExtent'])
            else:
                assert details['decisionKind'] == 'SINGLE_ROOM'
                keys = [p['personKey'] for p in details['singleRoomCandidates']][:details['excessCount']]
                accepted = app.test_client().patch(
                    f"/api/import/sessions/{session['id']}/approvals/{approval['id']}",
                    json=dict(decision='APPROVED', approvalType='NATION_APPROVED', approvalMethod='EMAIL',
                              approvalBy='Synthetic AUS fixture', approvalDate='2026-11-28T15:00:00Z',
                              approvedPersonKeys=keys))
            assert accepted.status_code == 200, accepted.json

    approve_fixture_quota(result.json)
    imported = run({'session': result.json}, owner)
    assert imported['summary']['peopleCreated'] == expected_people
    person_ids = {p.id for p in Athlete.query.all()}
    assert len(person_ids) == expected_people and RoomBooking.query.count() == 0
    assert Athlete.query.filter_by(lastname='COX').one().accommodation_requirement == 'UNRESOLVED'
    repeated = send('FS', reuse=False)
    assert repeated.status_code == 200 and repeated.json['knownFiles'], repeated.json
    result = compose(repeated.json, owner)
    assert result.status_code == 200 and not result.json['preview']['errors'], result.json.get('error')
    imported = run({'session': result.json}, owner)
    assert imported['summary']['peopleCreated'] == 0
    assert {p.id for p in Athlete.query.all()} == person_ids


def test_fra_room_decision_can_be_saved_before_partner_wish(owner):
    _, sb, snowboard, workbooks = staggered_fra_pair(owner)
    joint = compose(sb, owner)
    assert joint.status_code == 200 and not joint.json['preview']['errors'], joint.json
    run({'session': joint.json}, owner)
    person, partner = Athlete.query.order_by(Athlete.firstname).all()
    ids = person.id, partner.id
    client = app.test_client()
    url = f'/api/athletes/{person.id}'
    details = client.get(url).json
    proposal = next(source for source in details['reportedAccommodationRequests'] if source['family'] == 'Freestyle')
    decision = {'accommodationRequirement': 'REQUIRED', 'roomType': proposal['roomType']}
    rejected = client.patch(url, json={**decision, 'sharedWithName': 'Nicht eindeutig zugeordnet'})
    assert rejected.status_code == 409 and rejected.json['field'] == 'sharedWithName'
    assert db.session.get(Athlete, ids[0]).accommodation_requirement == 'UNRESOLVED'

    saved = client.patch(url, json={**decision, 'sharedWithName': None})
    assert saved.status_code == 200, saved.json
    assert saved.json['accommodationRequirement'] == 'REQUIRED'
    assert saved.json['sharedWithName'] is None
    assert [{key: value for key, value in source.items() if key != 'matchesDecision'}
            for source in saved.json['reportedAccommodationRequests']] == details['reportedAccommodationRequests']
    assert (saved.json['arrivalDate'], saved.json['departureDate']) == (proposal['arrivalDate'], proposal['departureDate'])
    assert RoomBooking.query.count() == 0

    repeated = upload(owner, 'SB', snowboard, workbooks=workbooks)
    recheck = compose(repeated, owner)
    assert recheck.status_code == 200 and not recheck.json['preview']['errors'], recheck.json
    assert run({'session': recheck.json}, owner)['summary']['peopleCreated'] == 0
    assert db.session.get(Athlete, ids[0]).accommodation_requirement == 'REQUIRED'
    assert db.session.get(Athlete, ids[0]).shared_with_name is None
    assert db.session.get(Athlete, ids[1]).accommodation_requirement == 'UNRESOLVED'

    resolved = client.patch(url, json={'sharedWithName': proposal['partner']})
    assert resolved.status_code == 200, resolved.json
    assert resolved.json['sharedWithName'] == proposal['partner']
    assert RoomBooking.query.count() == 0


def test_fra_paired_housing_can_be_decided_in_joint_import_dialog(owner):
    _, sb, snowboard, workbooks = staggered_fra_pair(owner)
    joint = compose(sb, owner)
    assert joint.status_code == 200 and not joint.json['preview']['errors'], joint.json
    preview = joint.json['preview']
    ludovic, julien = sorted(preview['people'], key=lambda row: row['firstname'])
    assert all(person['accommodationRequirement'] == 'UNRESOLVED' for person in (ludovic, julien))
    client = app.test_client()
    saved = client.patch(
        f"/api/import/sessions/{joint.json['id']}/accommodation-requirements/{ludovic['matchKey']}",
        json=dict(accommodationRequirement='REQUIRED', versionId=joint.json['currentVersionId'],
                  planDigest=preview['changePlan']['digest']))
    assert saved.status_code == 200 and not saved.json['preview']['errors'], saved.json
    assert all(room['sourceOnlyPartner'] for room in saved.json['preview']['rooms'])
    run({'session': saved.json}, owner)
    first, second = Athlete.query.order_by(Athlete.firstname).all()
    assert (first.accommodation_requirement, second.accommodation_requirement) == ('REQUIRED', 'UNRESOLVED')
    assert first.room_type == 'Double shared'
    assert first.shared_with_name is None and second.shared_with_name is None
    assert client.get(f'/api/athletes/{first.id}').json['reportedAccommodationRequests'][0]['partner']
    assert RoomBooking.query.count() == 0
    repeated = compose(upload(owner, 'SB', snowboard, workbooks=workbooks), owner)
    assert repeated.status_code == 200 and not repeated.json['preview']['errors'], repeated.json
    assert run({'session': repeated.json}, owner)['summary']['peopleCreated'] == 0
    assert first.accommodation_requirement == 'REQUIRED' and first.shared_with_name is None

    person_url = f'/api/athletes/{first.id}'
    details = client.get(person_url).json
    wish = details['reportedAccommodationRequests'][0]['partner']
    approval_count = ImportApproval.query.count()
    edited = client.patch(person_url, json={
        'expectedStaySegments': [],
        'expectedStayDates': {field: details[field] for field in ('arrivalDate', 'departureDate')},
        'arrivalDate': '2027-03-09',
        'departureDate': '2027-03-21',
        'operativeStaySegments': [
            dict(checkInDate='2027-03-09', checkOutDate='2027-03-16', roomType='Double shared', sharedWithName=wish),
            dict(checkInDate='2027-03-16', checkOutDate='2027-03-21', roomType='Double shared',
                 sharedWithName='Anderer Wunsch', accommodationRateCategory='SPECIAL'),
        ],
    })
    assert edited.status_code == 200, edited.json
    saved_segments = edited.json['operativeStaySegments']
    repeated = compose(upload(owner, 'SB', snowboard, workbooks=workbooks), owner)
    assert repeated.status_code == 200 and repeated.json['preview']['errors']
    assert review({'session': repeated.json}, owner).status_code == 409
    assert client.get(person_url).json['operativeStaySegments'] == saved_segments
    assert Athlete.query.count() == 2 and ImportApproval.query.count() == approval_count
    assert RoomBooking.query.count() == 0


def test_identical_reimport_retains_manual_stay_segments(owner):
    original = upload(owner, 'SB')
    run(original, owner)
    person = Athlete.query.order_by(Athlete.id).first()
    client = app.test_client()
    person_url = f'/api/athletes/{person.id}'
    edited = client.patch(person_url, json={'expectedStaySegments': [], 'operativeStaySegments': [
        dict(checkInDate='2027-03-04', checkOutDate='2027-03-16', roomType='Double shared', sharedWithName='Erster Wunsch'),
        dict(checkInDate='2027-03-16', checkOutDate='2027-03-22', roomType='Double shared', sharedWithName='Zweiter Wunsch',
             accommodationRateCategory='SPECIAL'),
    ]})
    assert edited.status_code == 200, edited.json
    saved = edited.json['operativeStaySegments']
    repeated = upload(owner, 'SB')
    assert run(repeated, owner)['summary']['peopleCreated'] == 0
    assert client.get(person_url).json['operativeStaySegments'] == saved
    assert RoomBooking.query.count() == 0


@pytest.mark.parametrize('first,second', [('FS', 'SB'), ('SB', 'FS')])
def test_aut_original_separate_stays_become_two_operative_sections(owner, aut_files, first, second, tmp_path):
    from test_event_quota_rules import decision
    from routes.accommodation_segments import coverage_for

    initial = aut_upload(owner, aut_files[first])
    assert initial.status_code == 200
    proposal = aut_upload(owner, aut_files[second])
    assert proposal.status_code == 422 and confirm(proposal.json).status_code == 201
    following = aut_upload(owner, aut_files[second])
    joint = compose(following.json, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert len(preview['people']) == 95
    walter, = [p for p in preview['people'] if p['lastname'].upper() == 'FORSTENPOINTNER']
    key = walter['matchKey']
    sections = preview['staySectionProposals'][key]
    assert [(s['family'], s['checkInDate'], s['checkOutDate'], s['entryRow'], s['roomRow']) for s in sections] == [
        ('Freestyle', '2027-03-09', '2027-03-15', 27, 23),
        ('Snowboard', '2027-03-16', '2027-03-21', 39, 20),
    ]
    assert [s['sharedWithName'].lower() for s in sections] == ['stefan raffetseder', 'andrea londero']
    client = app.test_client()
    url = f"/api/import/sessions/{joint.json['id']}"
    assert all(row['source'] == 'IMPORT' for row in walter['operativeStaySegments'])
    assert not any(issue['code'] == 'SHARED_PARTNER_NOT_EVIDENCED' and key in issue['personKeys']
                   for issue in joint.json['importControl']['issues'])
    assert not any(issue.get('details', {}).get('personKey') == key for issue in preview['errors'])
    assert sum(person['accommodationRequirement'] == 'UNRESOLVED' for person in preview['people']) == 4
    if first == 'FS':
        result = joint.json
    else:
        updated = client.post(f'{url}/recheck', json={
            'sourceVersionIds': list(preview['submissionSources'].values()), 'versionId': joint.json['currentVersionId'],
            'planDigest': preview['changePlan']['digest'], 'staySectionsPersonKey': key,
            'staySections': [{**row, 'sharedWithName': row['sharedWithName'].title()} for row in sections],
        })
        assert updated.status_code == 200, updated.json
        result = updated.json
    assert not result['preview']['errors'], result['preview']['errors']
    def untouched(data):
        return {p['matchKey']: tuple(p.get(field) for field in
            ('arrivalDate', 'departureDate', 'roomType', 'accommodationRequirement', 'competitionIds'))
            for p in data['people'] if p['matchKey'] != key}
    assert untouched(result['preview']) == untouched(preview)
    for approval in result['approvals']:
        if approval['decision'] == 'PENDING':
            assert approval['quotaDetails']['decisionKind'] == 'ATHLETE_QUOTA'
            approved = decision(result['id'], approval['id'], approval['quotaDetails']['uncoveredExtent'])
            assert approved.status_code == 200, approved.json
    run({'session': result}, owner)
    person = Athlete.query.filter(db.func.upper(Athlete.lastname) == 'FORSTENPOINTNER').one()
    assert Athlete.query.count() == 95
    assert RoomBooking.query.count() == 0
    assert person.shared_with_name is None
    persisted = client.get(f'/api/athletes/{person.id}').json['operativeStaySegments']
    assert [s['sharedWithName'].lower() for s in persisted] == ['stefan raffetseder', 'andrea londero']
    assert coverage_for(person)['openIntervals'] == [
        dict(checkInDate='2027-03-09', checkOutDate='2027-03-15'),
        dict(checkInDate='2027-03-16', checkOutDate='2027-03-21'),
    ]
    person_url = f'/api/athletes/{person.id}'

    def source_values(data):
        return [(row['arrivalDate'], row['departureDate'], row['roomType'], row['partner'])
                for row in data['reportedAccommodationRequests']]

    original = client.get(person_url).json
    approval_count = ImportApproval.query.count()
    edited = client.patch(person_url, json={'expectedStaySegments': persisted, 'operativeStaySegments': [
        {**persisted[0], 'checkOutDate': '2027-03-16', 'accommodationRateCategory': 'STANDARD'},
        {**persisted[1], 'accommodationRateCategory': 'SPECIAL'},
    ]})
    assert edited.status_code == 200, edited.json
    persisted = edited.json['operativeStaySegments']
    assert 'Aufenthaltszeitraum' in edited.json['fisAccommodationDeviationReasons']
    assert 'Zimmerpartner' not in edited.json['fisAccommodationDeviationReasons']
    assert source_values(edited.json) == source_values(original)
    assert coverage_for(person)['openIntervals'] == [
        dict(checkInDate='2027-03-09', checkOutDate='2027-03-16'),
        dict(checkInDate='2027-03-16', checkOutDate='2027-03-21'),
    ]
    assert client.get(person_url).json['operativeStaySegments'] == persisted
    assert Athlete.query.count() == 95 and ImportApproval.query.count() == approval_count
    assert RoomBooking.query.count() == 0

    repeated = compose(aut_upload(owner, aut_files[second]).json, owner)
    assert repeated.status_code == 200 and not repeated.json['preview']['errors'], repeated.json
    assert run({'session': repeated.json}, owner)['summary']['peopleCreated'] == 0
    assert person.operative_stay_segments == persisted
    assert RoomBooking.query.count() == 0

    if first == 'FS':
        from datetime import date
        from openpyxl import load_workbook
        from models import Hotel, HotelRoomInventory, RoomType
        hotel, room = Hotel(name='Isolierter Abschnittstest'), RoomType(name='Double', max_persons=2)
        db.session.add_all([hotel, room])
        db.session.flush()
        db.session.add(HotelRoomInventory(event_id=owner.id, hotel=hotel, room_type=room, room_count=1,
            available_from=date(2027, 3, 1), available_until=date(2027, 3, 31)))
        db.session.commit()
        for row in persisted:
            booked = client.post(f'/api/assignments/persons/{person.id}/segments', json={
                'hotelId': str(hotel.id), 'roomTypeId': str(room.id), 'roomNumber': 'Zimmer 01',
                'checkInDate': row['checkInDate'], 'checkOutDate': row['checkOutDate'],
            })
            assert booked.status_code == 201, booked.json
        bookings = [(row.id, row.check_in_date, row.check_out_date) for row in RoomBooking.query.order_by(RoomBooking.id)]
        assert len(bookings) == 2

        changed_files = []
        for original, edits in zip(aut_files['SB'], [
            [(39, 27, '17.03.2027'), (47, 27, '17.03.2027')],
            [(20, 8, '17.03.2027'), (20, 19, '17.03.2027')],
        ]):
            changed = tmp_path / original.name
            workbook = load_workbook(original)
            for row, column, value in edits:
                workbook.worksheets[0].cell(row, column, value)
            workbook.save(changed)
            changed_files.append(changed)
        fresh = aut_upload(owner, changed_files)
        assert fresh.status_code == 200, fresh.json
        changed = compose(fresh.json, owner)
        assert changed.status_code == 200, changed.json
        assert changed.json['preview']['errors']
        assert review({'session': changed.json}, owner).status_code == 409
        assert person.operative_stay_segments == persisted
        assert [(row.id, row.check_in_date, row.check_out_date) for row in RoomBooking.query.order_by(RoomBooking.id)] == bookings


def test_person_editor_saves_official_and_accommodation_changes_together(owner):
    _, latest, _ = paired(owner, left=staff('SB', room='Double'),
                          right=[{**staff('FS', room='Double')[0], 'Function': 'NSA Team Coach'}])
    combined = compose(latest, owner)
    assert combined.status_code == 200, combined.json
    draft = combined.json
    person = draft['preview']['people'][0]
    key = person['matchKey']
    path = f"/api/import/sessions/{draft['id']}"
    client = app.test_client()
    command = {
        'versionId': draft['currentVersionId'], 'planDigest': draft['preview']['changePlan']['digest'],
        'accommodationRequirement': 'REQUIRED', 'accommodationRateCategory': 'SPECIAL',
        'operativeAccommodation': {'arrivalDate': '2027-03-05', 'departureDate': '2027-03-21',
                                   'roomType': 'Double shared', 'sharedWithName': ''},
        'officialFields': [{'field': 'function', 'origin': 'MANUAL', 'value': 'NSA Team Coach',
                           'fingerprint': person['sharedOfficialReview']['fields']['function']['fingerprint']}],
    }
    rejected = {**command, 'officialFields': [{**command['officialFields'][0], 'value': 'Athlete'}]}
    result = client.patch(f'{path}/accommodation-requirements/{key}', json=rejected)
    assert result.status_code == 409, result.json
    assert client.get(path).json['preview']['changePlan']['digest'] == command['planDigest']
    audit_count = ImportSessionEvent.query.count()
    checked = client.patch(f'{path}/accommodation-requirements/{key}', json={**command, 'validateOnly': True, 'requireComplete': True})
    assert checked.status_code == 200 and checked.json['canSave'], checked.json
    assert ImportSessionEvent.query.count() == audit_count
    assert client.get(path).json['preview']['changePlan']['digest'] == command['planDigest']
    result = client.patch(f'{path}/accommodation-requirements/{key}', json=command)
    assert result.status_code == 200, result.json
    assert Athlete.query.count() == 0
    assert not result.json['preview']['errors']
    for projection in (result.json, client.get(path).json, client.post(f'{path}/recheck').json):
        saved = projection['preview']['people'][0]
        assert saved['function'] == 'NSA Team Coach'
        assert saved['accommodationRequirement'] == 'REQUIRED'
        assert saved['accommodationRateCategory'] == 'SPECIAL'
        assert saved['roomType'] == 'Double shared'
        assert saved['arrivalDate'][:10] == '2027-03-05'
        assert saved['departureDate'][:10] == '2027-03-21'
    run({'session': result.json}, owner)
    assert Athlete.query.one().function == 'NSA Team Coach'


def test_explicit_departure_resolves_shared_no_room_dates_on_identical_reimport(owner):
    left = staff('SB', room='No room', departure='18.03.2027')
    right = staff('FS', room='No room', departure='19.03.2027')
    _, latest, _ = paired(owner, left=left, right=right)
    draft = compose(latest, owner).json
    finding = draft['preview']['errors'][0]
    assert finding['code'] == 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
    assert finding['details']['fields'] == ['departureDate']
    key = finding['details']['personKey']
    client = app.test_client()
    changed = client.patch(f"/api/import/sessions/{draft['id']}/accommodation-requirements/{key}", json={
        'versionId': draft['currentVersionId'], 'planDigest': draft['preview']['changePlan']['digest'],
        'operativeAccommodation': {'departureDate': '2027-03-20'},
    })
    assert changed.status_code == 200, changed.json
    assert not changed.json['preview']['errors']
    run({'session': changed.json}, owner)
    assert Athlete.query.one().departure_date.isoformat() == '2027-03-20'
    same = compose(upload(owner, 'FS', data=right), owner)
    assert same.status_code == 200, same.json
    assert not same.json['preview']['errors']
    run({'session': same.json}, owner)
    assert Athlete.query.one().departure_date.isoformat() == '2027-03-20'


@pytest.mark.parametrize('changed_family', ['FS', 'SB'])
def test_same_value_requires_explicit_confirmation_in_current_shared_context(owner, changed_family):
    client = app.test_client()
    first = upload(owner, 'SB', data=staff('SB', room='No room', departure='18.03.2027'))
    path = f"/api/import/sessions/{first['session']['id']}"
    key = first['people'][0]['matchKey']
    changed = client.patch(f'{path}/accommodation-requirements/{key}', json={
        'versionId': first['session']['currentVersionId'], 'planDigest': first['changePlan']['digest'],
        'operativeAccommodation': {'departureDate': '2027-03-20'},
    })
    assert changed.status_code == 200, changed.json
    right = staff('FS', room='No room', departure='19.03.2027')
    proposal = upload(owner, 'FS', data=right, expected=422)
    assert confirm(proposal).status_code == 201
    latest = upload(owner, 'FS', data=right)
    joint = compose(latest, owner)
    assert joint.status_code == 200, joint.json
    draft = joint.json
    person, = draft['preview']['people']
    key = person['matchKey']
    assert person['departureDate'] == '2027-03-20'
    assert person['operativeAccommodationDeviations']['departureDate']['reviewRequired']
    source_ids = [str(i) for i in draft['preview']['submissionSources'].values()]
    originals = {i: db.session.get(ImportSessionVersion, int(i)).preview_json for i in source_ids}

    command = {'versionId': draft['currentVersionId'], 'planDigest': draft['preview']['changePlan']['digest'],
               'operativeAccommodation': {'departureDate': '2027-03-20'}}
    unchanged = client.patch(f'{path}/accommodation-requirements/{key}', json=command)
    assert unchanged.status_code == 200, unchanged.json
    assert unchanged.json['preview']['people'][0]['operativeAccommodationDeviations']['departureDate']['reviewRequired']
    command.update(versionId=unchanged.json['currentVersionId'], planDigest=unchanged.json['preview']['changePlan']['digest'],
                   confirmOperativeFields=['departureDate'])
    denied = client.patch(f'{path}/accommodation-requirements/{key}', json={**command, 'planDigest': 'obsolete'})
    assert denied.status_code == 409
    source = db.session.get(ImportSessionVersion, int(source_ids[0]))
    source.preview_json = json.dumps({**json.loads(source.preview_json), 'changedSourceEvidence': True})
    db.session.commit()
    denied = client.patch(f'{path}/accommodation-requirements/{key}', json=command)
    assert denied.status_code == 409
    assert denied.json['error'] == 'STALE_PREVIEW'
    source.preview_json = originals[source_ids[0]]
    db.session.commit()
    saved = client.patch(f'{path}/accommodation-requirements/{key}', json=command)
    assert saved.status_code == 200, saved.json
    assert not saved.json['preview']['errors']
    assert not saved.json['preview']['people'][0]['operativeAccommodationDeviations']['departureDate']['reviewRequired']
    for _ in range(2):
        repeated = client.post(f'{path}/recheck', json={'sourceVersionIds': source_ids})
        assert repeated.status_code == 200, repeated.json
        assert not repeated.json['preview']['errors']
        assert repeated.json['preview']['people'][0]['departureDate'] == '2027-03-20'
    assert {i: db.session.get(ImportSessionVersion, int(i)).preview_json for i in source_ids} == originals
    assert Athlete.query.count() == 0
    assert any(json.loads(row.description).get('confirmedFields') == ['departureDate']
               for row in ImportSessionEvent.query.filter_by(event_type='OPERATIVE_ACCOMMODATION_MANUAL'))
    run({'session': repeated.json}, owner)
    person = Athlete.query.one()
    assert person.departure_date.isoformat() == '2027-03-20'
    identity = person.id
    identical = client.post(f'{path}/recheck', json={'sourceVersionIds': source_ids})
    assert identical.status_code == 200, identical.json
    assert not identical.json['preview']['errors']
    run({'session': identical.json}, owner)
    assert Athlete.query.one().id == identity
    assert Athlete.query.one().departure_date.isoformat() == '2027-03-20'

    newer = upload(owner, changed_family, data=staff(changed_family, room='No room', departure='21.03.2027'))
    rechecked = compose(newer, owner)
    assert rechecked.status_code == 200, rechecked.json
    assert rechecked.json['preview']['errors']
    assert rechecked.json['preview']['people'][0]['operativeAccommodationDeviations']['departureDate']['reviewRequired']


@pytest.mark.parametrize('fields, operative', [
    ('departureDate', {'departureDate': '2027-03-20'}),
    (['unknown'], {'departureDate': '2027-03-20'}),
    (['departureDate'], None),
    (['departureDate', 'departureDate'], {'departureDate': '2027-03-20'}),
])
def test_operative_confirmation_requires_explicit_field_values(owner, fields, operative):
    draft = upload(owner, 'SB')
    key = draft['people'][0]['matchKey']
    response = app.test_client().patch(f"/api/import/sessions/{draft['session']['id']}/accommodation-requirements/{key}",
        json={'versionId': draft['session']['currentVersionId'], 'planDigest': draft['changePlan']['digest'],
              'operativeAccommodation': operative, 'confirmOperativeFields': fields})
    assert response.status_code == 400
    assert response.json['error'] == 'INVALID_OPERATIVE_CONFIRMATION'


def test_same_value_confirmation_preserves_bookings_but_actual_change_is_blocked(owner):
    from test_safe_reimport import booking
    run(upload(owner, 'SB'), owner)
    person = Athlete.query.order_by(Athlete.id).first()
    booked = booking([person])
    before = booked.to_dict()
    draft = upload(owner, 'SB')
    key = next(p['matchKey'] for p in draft['people'] if p.get('existingAthleteId') == str(person.id) or p['fisCode'] == person.fis_code)
    result = app.test_client().patch(f"/api/import/sessions/{draft['session']['id']}/accommodation-requirements/{key}",
        json={'versionId': draft['session']['currentVersionId'], 'planDigest': draft['changePlan']['digest'],
              'operativeAccommodation': {'departureDate': person.departure_date.isoformat()}, 'confirmOperativeFields': ['departureDate']})
    assert result.status_code == 200, result.json
    from datetime import timedelta
    command = {'versionId': result.json['currentVersionId'], 'planDigest': result.json['preview']['changePlan']['digest'],
               'operativeAccommodation': {'departureDate': (person.departure_date + timedelta(days=1)).isoformat()},
               'confirmOperativeFields': ['departureDate']}
    for validate in (True, False):
        denied = app.test_client().patch(f"/api/import/sessions/{draft['session']['id']}/accommodation-requirements/{key}",
                                         json={**command, 'validateOnly': validate})
        assert denied.status_code == 409, denied.json
        assert any(issue['field'] == 'departureDate' for issue in denied.json['fieldErrors'])
    assert db.session.get(RoomBooking, booked.id).to_dict() == before


@pytest.mark.parametrize('open_partner', [False, True])
def test_complete_disposition_confirmation_resolves_source_conflicts_without_booking_changes(owner, open_partner):
    from test_safe_reimport import booking
    _, incoming, _ = paired(owner, import_first=True,
        left=staff('SB', room='No room'), right=staff('FS', room='Single', arrival='05.03.2027', departure='20.03.2027'))
    person = Athlete.query.one()
    person.accommodation_requirement = 'REQUIRED'
    person.accommodation_requirement_source = 'MANUAL'
    person.room_type = 'Double shared'
    person.shared_with_name = 'Existing Partner'
    db.session.commit()
    booked = booking([person])
    def booking_state():
        return ({c.name: getattr(booked, c.name) for c in booked.__table__.columns},
                [{c.name: getattr(item, c.name) for c in item.__table__.columns} for item in booked.occupants])
    before = booking_state()
    joint = compose(incoming, owner)
    assert joint.status_code == 200, joint.json
    draft = joint.json
    preview = draft['preview']
    key = preview['people'][0]['matchKey']
    assert preview['errors']
    path = f"/api/import/sessions/{draft['id']}/accommodation-requirements/{key}"
    command = dict(versionId=draft['currentVersionId'], planDigest=preview['changePlan']['digest'], requireComplete=True,
        accommodationRequirement='REQUIRED', confirmOperativeFields=['arrivalDate', 'departureDate', 'roomType', 'sharedWithName'],
        operativeAccommodation=dict(arrivalDate=person.arrival_date.isoformat(), departureDate=person.departure_date.isoformat(),
                                    roomType=person.room_type, sharedWithName='' if open_partner else person.shared_with_name))
    client = app.test_client()
    for _ in range(2):
        checked = client.patch(path, json={**command, 'validateOnly': True})
        assert checked.status_code == 200 and checked.json['canSave'], checked.json
        assert booking_state() == before
    saved = client.patch(path, json=command)
    assert saved.status_code == 200, saved.json
    assert not saved.json['preview']['errors']
    assert booking_state() == before
    run({'session': saved.json}, owner)
    db.session.refresh(person)
    assert person.shared_with_name == 'Existing Partner'
    assert booking_state() == before
    repeated = compose(incoming, owner)
    assert repeated.status_code == 200 and not repeated.json['preview']['errors'], repeated.json
    run({'session': repeated.json}, owner)
    assert booking_state() == before
    assert Athlete.query.count() == 1
    changed = upload(owner, 'FS', data=staff('FS', room='Single', arrival='06.03.2027', departure='20.03.2027'))
    renewed = compose(changed, owner)
    assert renewed.status_code == 200 and renewed.json['preview']['errors'], renewed.json
    assert not renewed.json['preview']['people'][0].get('operativeDispositionRetained')


@pytest.mark.parametrize('requirement,assigned', [
    ('REQUIRED', False), ('NO_ROOM', False), ('NO_DISPO', False), ('UNRESOLVED', False), ('NO_ROOM', True),
])
def test_reimport_reopens_shared_athlete_requirement(owner, requirement, assigned):
    from models import FisRoomAssignment
    fs = rows('FS')[:2]
    sb = rows('SB')[:2]
    for left, right in zip(fs, sb):
        left['Room_type'] = 'Double alone'
        right.update(Firstname=left['Firstname'], Fiscode=left['Fiscode'], Room_type='No room')
        right['Competitorid/Staff ID'] = left['Competitorid/Staff ID']
    upload(owner, 'FS', fs)
    initial = compose(upload(owner, 'SB', sb), owner).json
    assert run({'session': initial}, owner)['summary']['peopleCreated'] == 2
    assert all(p.accommodation_requirement == 'UNRESOLVED' for p in Athlete.query.all())
    person_id = Athlete.query.filter_by(fis_code=fs[0]['Fiscode']).one().id
    assignment = FisRoomAssignment(person1_id=person_id, source_row_key='fis-request', room_type='Double alone',
                                   room_number='101' if assigned else None)
    db.session.add(assignment)
    db.session.commit()
    sb.append(rows('SB')[2])
    draft = compose(upload(owner, 'SB', sb), owner).json
    assert 'preview' in draft, (draft.get('error'), draft.get('message'))
    target = next(p for p in draft['preview']['people'] if p['fisCode'] == fs[0]['Fiscode'])
    assert target['unresolvedSourceAccommodation'] is not assigned
    key = target['matchKey']
    path = f"/api/import/sessions/{draft['id']}/accommodation-requirements/{key}"
    command = dict(accommodationRequirement=requirement, versionId=draft['currentVersionId'],
                   planDigest=draft['preview']['changePlan']['digest'])
    client = app.test_client()
    checked = client.patch(path, json={**command, 'validateOnly': True, 'requireComplete': True})
    if assigned:
        assert checked.status_code == 409 and checked.json['error'] == 'ACCOMMODATION_REQUIREMENT_UNRESOLVED'
        assert run({'session': draft}, owner)['summary']['peopleCreated'] == 1
        assert FisRoomAssignment.query.one().room_number == '101'
        assert db.session.get(Athlete, person_id).accommodation_requirement == 'UNRESOLVED'
        return
    assert checked.status_code == 200 and checked.json['canSave'], checked.json.get('error')
    assert all(p.accommodation_requirement == 'UNRESOLVED' for p in Athlete.query.all())
    saved = client.patch(path, json=command)
    assert saved.status_code == 200, saved.json.get('error')
    assert not saved.json['preview']['errors']
    assert run({'session': saved.json}, owner)['summary']['peopleCreated'] == 1
    assert {p.accommodation_requirement for p in Athlete.query.filter_by(function='Athlete')} == {requirement, 'UNRESOLVED'}
    assert RoomBooking.query.count() == 0
    if requirement == 'UNRESOLVED':
        upload(owner, 'FS', [*fs, rows('FS')[2]])
        repeated = compose(upload(owner, 'SB', sb[::-1]), owner).json
        resolved = client.patch(path, json=dict(accommodationRequirement='REQUIRED',
            versionId=repeated['currentVersionId'], planDigest=repeated['preview']['changePlan']['digest']))
        assert resolved.status_code == 200, resolved.json.get('error')
        run({'session': resolved.json}, owner)
        assert db.session.get(Athlete, person_id).accommodation_requirement == 'REQUIRED'
