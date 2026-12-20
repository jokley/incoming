"""Explicit cancellations reuse reviewed scope, membership and deletion safeguards."""
import copy
import io
import json
import os
from pathlib import Path
import pandas as pd
import pytest
from test_import_event_identity import events
from test_partial_nation_snapshots import owner, rows, upload, compose, snapshot
from test_safe_reimport import run, review, booking
from app import app
from models import db,Athlete,ImportSession,ImportApproval,RoomBooking,RoomBookingOccupant,Competition
from imports.change_plan import input_fingerprint
from imports.identity import _build_existing_athlete_maps,_find_existing_athlete
from imports.event_context import ImportValidationError

pytestmark=[pytest.mark.explicit_event_ownership,pytest.mark.quota_rule_lifecycle]


def cancelled_rows():
    data=rows('SB')
    for p in data:p['Present']='YES'
    data[0]['Present']='CANCELLED'
    return data


def test_cancelled_new_person_is_excluded_from_all_active_projections(owner):
    payload=upload(owner,'SB',data=cancelled_rows())
    assert len(payload['people'])==3 and payload['summary']['people']['total']==3
    assert len(payload['cancelledPeople'])==1
    assert all(p['firstname']!='SyntheticSB0' for p in payload['people'])
    assert all(p['firstname']!='SyntheticSB0' for p in payload.get('evaluationPeople',[]))
    assert len(payload['changePlan']['people']['create'])==3
    result=run(payload,owner);assert result['summary']['peopleCreated']==3
    assert Athlete.query.filter_by(firstname='SyntheticSB0').count()==0


def test_cancelled_existing_person_requires_confirmation_and_preserves_survivor_booking(owner):
    first=upload(owner,'SB');run(first,owner)
    target=Athlete.query.filter_by(firstname='SyntheticSB0').one();target_id=target.id
    survivor=Athlete.query.filter_by(firstname='SyntheticSB1').one()
    room=booking([target,survivor]);room_id=room.id
    approval=ImportApproval(session_id=int(first['session']['id']),version_id=int(first['session']['currentVersionId']),nation='ARG',username='test-admin',approval_type='NATION_APPROVED',description='Historical',decision='APPROVED')
    db.session.add(approval);db.session.commit();approval_id=approval.id
    payload=upload(owner,'SB',data=cancelled_rows())
    plan=payload['changePlan'];assert plan['requiresDestructiveConfirmation']
    assert plan['people']['remove'][0]['personId']==target_id
    assert plan['people']['remove'][0]['removalReason']=='Stornierte Meldung (Present = CANCELLED)'
    assert review(payload,owner).status_code==409
    assert db.session.get(Athlete,target_id) is not None
    result=run(payload,owner,True);assert result['summary']['peopleRemoved']==1
    assert db.session.get(Athlete,target_id) is None
    assert db.session.get(RoomBooking,room_id) is not None
    assert RoomBookingOccupant.query.filter_by(room_booking_id=room_id).count()==1
    assert db.session.get(ImportApproval,approval_id) is not None
    again=upload(owner,'SB',data=cancelled_rows());run(again,owner)
    assert Athlete.query.count()==3


def test_sb_cancellation_withdraws_only_sb_memberships_of_a_shared_person(owner):
    sb=upload(owner,'SB');run(sb,owner)
    data=rows('FS')
    for field in ('Firstname','Lastname','Fiscode','Competitorid/Staff ID'):data[0][field]=rows('SB')[0][field]
    fs=upload(owner,'FS',data=data);run(fs,owner)
    target=Athlete.query.filter_by(firstname='SyntheticSB0').one();target_id=target.id
    fs_ids={c.id for c in target.competitions if c.import_code.startswith('WSC_HP_M_8')}
    assert fs_ids
    payload=upload(owner,'SB',data=cancelled_rows())
    assert not payload['changePlan']['people']['remove']
    assert payload['changePlan']['memberships']['remove']
    assert all('CANCELLED' in p['reason'] for p in payload['changePlan']['memberships']['remove'])
    assert review(payload,owner).status_code==409
    plan, summary = confirm_takeover(payload)
    assert not plan['people']['remove'] and summary['peopleRemoved'] == 0
    assert {c.id for c in db.session.get(Athlete,target_id).competitions}==fs_ids
    assert Athlete.query.count()==10


def test_unmapped_legacy_cancellation_requires_confirmed_source_provenance(owner):
    data=rows('SB');data[0]['WSC_HP_M_6174']='';data[0]['Function']='NSA Coach'
    first=upload(owner,'SB',data=data);run(first,owner)
    target=Athlete.query.filter_by(firstname='SyntheticSB0').one();assert not target.competitions
    data[0]['Present']='CANCELLED'
    payload=upload(owner,'SB',data=data)
    assert payload['changePlan']['people']['remove'][0]['personId']==target.id
    run(payload,owner,True);assert Athlete.query.count()==3


def test_unmapped_person_without_import_proof_is_not_deleted_by_partial_cancellation(owner):
    data=cancelled_rows()
    target=Athlete(event_id=owner.id,firstname=data[0]['Firstname'],lastname=data[0]['Lastname'],nation_code='ARG',fis_code=data[0]['Fiscode'],competitor_id=data[0]['Competitorid/Staff ID'])
    db.session.add(target);db.session.commit()
    response=upload(owner,'SB',data=data,expected=422)
    assert response['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert Athlete.query.count()==1


def test_only_cancelled_file_still_requires_review_and_preserves_other_family(owner):
    sb=upload(owner,'SB');run(sb,owner);fs=upload(owner,'FS');run(fs,owner)
    fs_saved=snapshot(Athlete.query.filter(Athlete.firstname.like('SyntheticFS%')).all())
    data=[{**p,'Present':'CANCELLED'} for p in rows('SB')]
    payload=upload(owner,'SB',data=data)
    assert payload['people']==[] and payload['summary']['people']['total']==0
    assert len(payload.get('evaluationPeople',[]))==7
    assert len(payload['changePlan']['people']['remove'])==4
    assert review(payload,owner).status_code==409
    run(payload,owner,True)
    assert Athlete.query.count()==7
    assert snapshot(Athlete.query.all())==fs_saved


def test_cancellation_evidence_is_fingerprinted_and_legacy_hash_is_unchanged(owner):
    payload=upload(owner,'SB',data=cancelled_rows())
    session=db.session.get(ImportSession,int(payload['session']['id']))
    parsed=json.loads(session.current_version.preview_json)
    before=input_fingerprint(parsed)
    parsed['cancelledPeople'][0]['competitorId']='changed'
    assert input_fingerprint(parsed)!=before
    current=json.loads(session.current_version.preview_json)
    current['cancelledPeople'][0]['competitorId']='changed'
    session.current_version.preview_json=json.dumps(current);db.session.commit()
    assert review(payload,owner).status_code==409


def test_identity_diagnostics_preserve_strong_id_and_exact_name_conflicts(owner):
    row=rows('SB')[0]
    p=Athlete(event_id=owner.id,firstname=row['Firstname'],lastname=row['Lastname'],nation_code='ARG',fis_code=row['Fiscode'],competitor_id='old-staff')
    db.session.add(p);db.session.commit()
    response=upload(owner,'SB',expected=422)
    assert response['error']=='IMPORT_IDENTITY_CONFLICT'
    assert response['details']['matchedBy']==['fisCode']
    assert response['details']['conflictingIdentifiers']==['competitorId']
    assert response['details']['candidates'][0]['id']==p.id
    assert response['details']['incoming']['row']==2
    assert row['Fiscode'] in response['message'] and 'old-staff' in response['message']
    assert p.competitor_id=='old-staff'
    # Disjoint strong identifiers plus exact same name are a review case, never a merge.
    p.fis_code='9999001';db.session.commit()
    response=upload(owner,'SB',expected=422)
    assert response['details']['matchedBy']==['name']
    assert set(response['details']['conflictingIdentifiers'])=={'fisCode','competitorId'}


@pytest.mark.parametrize('status',['NO','',None])
def test_non_cancelled_presence_values_keep_existing_semantics(owner,status):
    data=[{**p,'Present':status} for p in rows('SB')]
    assert len(upload(owner,'SB',data=data)['people'])==4


def test_composed_review_keeps_cancellation_and_replaces_only_its_memberships(owner):
    sb=upload(owner,'SB');run(sb,owner)
    fs_data=rows('FS')
    for field in ('Firstname','Lastname','Fiscode','Competitorid/Staff ID'):fs_data[0][field]=rows('SB')[0][field]
    upload(owner,'FS',data=fs_data)
    latest=upload(owner,'SB',data=cancelled_rows())
    combined=compose(latest,owner);assert combined.status_code==200
    current=combined.json
    assert len(current['preview']['cancelledPeople'])==1
    assert len(current['preview']['people'])==10
    run({'session':current},owner,True)
    assert Athlete.query.count()==10
    person=Athlete.query.filter_by(firstname='SyntheticSB0').one()
    assert all(c.import_code.startswith('WSC_HP_M_8') for c in person.competitions)


def test_unimported_source_is_not_proof_for_deleting_an_unmapped_person(owner):
    data=rows('SB');data[0]['WSC_HP_M_6174']='';data[0]['Function']='NSA Coach'
    upload(owner,'SB',data=data)
    p=Athlete(event_id=owner.id,firstname=data[0]['Firstname'],lastname=data[0]['Lastname'],nation_code='ARG',fis_code=data[0]['Fiscode'],competitor_id=data[0]['Competitorid/Staff ID'])
    db.session.add(p);db.session.commit()
    data[0]['Present']='CANCELLED'
    result=upload(owner,'SB',data=data,expected=422)
    assert result['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert Athlete.query.count()==1


def test_legacy_preview_without_cancellation_metadata_retains_its_input_fingerprint():
    legacy={'people':[],'rooms':[],'replacementScope':{'kind':'SPORT_FAMILY','family':'Snowboard'}}
    assert input_fingerprint(legacy)=='1eda8b20f10cf4a846e0bf49a2f3fef2691496bf5fc3af37ad909cb47f5fce4e'


def test_cancellation_cannot_hide_duplicate_strong_identifiers(owner):
    data=cancelled_rows();data[1]['Competitorid/Staff ID']=data[0]['Competitorid/Staff ID']
    result=upload(owner,'SB',data=data,expected=422)
    assert result['error']=='IMPORT_IDENTITY_CONFLICT'
    assert result['details']['identifier']=='staff' and result['details']['rows']==[3,2]
    assert Athlete.query.count()==0


def test_shared_cancellation_does_not_bypass_existing_approval_protection(owner):
    first=upload(owner,'SB');run(first,owner)
    data=rows('FS')
    for field in ('Firstname','Lastname','Fiscode','Competitorid/Staff ID'):data[0][field]=rows('SB')[0][field]
    fs=upload(owner,'FS',data=data);run(fs,owner)
    target=Athlete.query.filter_by(firstname='SyntheticSB0').one()
    approval=ImportApproval(session_id=int(first['session']['id']),version_id=int(first['session']['currentVersionId']),nation='ARG',username='test-admin',approval_type='NATION_APPROVED',description='Historical protected reference',decision='APPROVED')
    db.session.add(approval);db.session.flush();target.single_room_decision_id=approval.id;db.session.commit()
    saved={c.id for c in target.competitions};decision=approval.to_dict()
    result=upload(owner,'SB',data=cancelled_rows(),expected=422)
    assert result['error']=='IMPORT_SHARED_PERSON_CONFLICT'
    assert {c.id for c in target.competitions}==saved and approval.to_dict()==decision


def test_unmapped_withdrawal_needs_a_current_strong_id_not_only_a_name(owner):
    data=rows('SB');data[0]['WSC_HP_M_6174']='';data[0]['Function']='NSA Coach'
    first=upload(owner,'SB',data=data);run(first,owner)
    data[0].update(Present='CANCELLED',Fiscode=None)
    data[0]['Competitorid/Staff ID']=None
    result=upload(owner,'SB',data=data,expected=422)
    assert result['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert Athlete.query.count()==4


@pytest.mark.parametrize('cancelled_first', [False, True])
def test_active_row_supersedes_one_cancelled_row_with_same_identity(owner, cancelled_first):
    data = rows('SB')
    cancelled = {**data[0], 'Present': 'CANCELLED', 'Function': 'NSA Guest'}
    data[0]['Present'] = 'YES'
    data.insert(0 if cancelled_first else 1, cancelled)
    payload = upload(owner, 'SB', data=data)
    assert not payload['errors']
    evidence, = payload['cancelledPeople']
    assert evidence['sourceValues']['Function'] == 'NSA Guest'
    assert evidence['rowNumber'] == (2 if cancelled_first else 3)
    assert evidence['supersededByActiveRow'] == (3 if cancelled_first else 2)
    run(payload, owner)
    prior = {person.id for person in Athlete.query.all()}
    repeat = upload(owner, 'SB', data=data)
    assert not repeat['changePlan']['people']['remove']
    run(repeat, owner)
    assert {person.id for person in Athlete.query.all()} == prior


@pytest.mark.parametrize('status, name', [('YES', 'SyntheticSB0'), ('CANCELLED', 'Different')])
def test_active_duplicate_or_conflicting_cancelled_identity_stays_blocking(owner, status, name):
    data = rows('SB')
    data.insert(1, {**data[0], 'Present': status, 'Firstname': name, 'Function': 'NSA Guest'})
    payload = upload(owner, 'SB', data=data)
    assert [error['code'] for error in payload['errors']] == ['ENTRY_DUPLICATE_PERSON']
    assert review(payload, owner).status_code == 409


def test_cancelled_official_with_different_staff_id_cannot_withdraw_same_sport(owner):
    active = {**rows('SB')[0], 'Fiscode': None, 'Function': 'NSA Coach', 'Present': 'YES'}
    first = upload(owner, 'SB', data=[active])
    run(first, owner)
    existing = Athlete.query.one()
    cancelled = {**active, 'Competitorid/Staff ID': 'different-staff-id', 'Present': 'CANCELLED'}
    blocked = upload(owner, 'SB', data=[cancelled], expected=422)
    assert blocked['error'] == 'IMPORT_IDENTITY_CONFLICT'
    assert Athlete.query.one().id == existing.id


def confirm_takeover(draft):
    path = f"/api/import/sessions/{draft['session']['id']}"
    client = app.test_client()
    prepared = client.get(f'{path}?view=takeover')
    assert prepared.status_code == 200, prepared.json
    review = prepared.json
    plan = review['plan']
    consent = {'planDigest': review['reviewedDigest'], 'takeoverDigest': plan['digest'],
               'expectedVersionId': review['versionId'], 'snapshotScope': plan['snapshotScope'],
               'acceptOpenDecisions': True}
    if plan['requiresDestructiveConfirmation']:
        denied = client.post(f'{path}/approve', json=consent)
        assert denied.status_code == 409 and denied.json['error'] == 'IMPORT_DELETION_CONFIRMATION_REQUIRED'
    approved = client.post(f'{path}/approve', json={**consent, 'confirmDestructiveChanges': True})
    assert approved.status_code == 200, approved.json
    result = client.post(f'{path}/import', json={'versionId': review['versionId'], 'planDigest': plan['digest']})
    assert result.status_code == 200, result.json
    return plan, result.json['summary']


def test_takeover_explicit_cancellation_removes_single_wish_and_keeps_shared_booking(owner, events):
    active = upload(owner, 'SB')
    run(active, owner)
    target = Athlete.query.filter_by(firstname='SyntheticSB0').one()
    survivor = Athlete.query.filter_by(firstname='SyntheticSB1').one()
    target_id, survivor_id = target.id, survivor.id
    booking_id = booking([target, survivor]).id
    approval = ImportApproval(session_id=int(active['session']['id']), version_id=int(active['session']['currentVersionId']),
                              nation='ARG', username='test-admin', approval_type='NATION_APPROVED',
                              description='Historical cancellation evidence', decision='APPROVED')
    db.session.add(approval)
    db.session.flush()
    target.room_type, target.single_room_decision_id = 'Single', approval.id
    other = Athlete(event_id=events[1].id, firstname=target.firstname, lastname=target.lastname,
                    nation_code=target.nation_code, fis_code=target.fis_code, competitor_id=target.competitor_id)
    db.session.add(other)
    db.session.commit()
    other_id, approval_id, approval_before = other.id, approval.id, approval.to_dict()
    cancelled = upload(owner, 'SB', data=cancelled_rows())
    plan, summary = confirm_takeover(cancelled)
    assert [person['personId'] for person in plan['people']['remove']] == [target_id]
    assert plan['operations']['bookingIds'] == [booking_id]
    assert plan['operations']['deleteEmptyBookingIds'] == []
    assert summary['peopleRemoved'] == 1
    assert db.session.get(Athlete, target_id) is None
    assert db.session.get(Athlete, other_id) is not None
    assert db.session.get(ImportApproval, approval_id).to_dict() == approval_before
    assert db.session.get(RoomBooking, booking_id) is not None
    assert [row.athlete_id for row in RoomBookingOccupant.query.filter_by(room_booking_id=booking_id)] == [survivor_id]
    archive = app.test_client().get(f"/api/import/sessions/{active['session']['id']}").json
    assert archive['preview']['cancelledPeople'][0]['firstname'] == 'SyntheticSB0'
    assert any(event['type'] == 'IMPORTED' for event in archive['history'])

    registered = upload(owner, 'SB')
    _, summary = confirm_takeover(registered)
    assert summary['peopleCreated'] == 1
    assert Athlete.query.filter_by(event_id=owner.id, firstname='SyntheticSB0').count() == 1


def test_known_files_reopen_cancellation_retained_by_an_older_takeover(owner, monkeypatch):
    from imports import change_plan

    run(upload(owner, 'SB'), owner)
    target = Athlete.query.filter_by(firstname='SyntheticSB0').one()
    target.room_type = 'Single'
    target_id = target.id
    db.session.commit()

    # Emulate the old distinction only on the takeover path. Preserve the
    # actual cancellation evidence and the approved plan fingerprint.
    build_plan = change_plan.build_plan

    def legacy_build_plan(preview, context, **options):
        if not options.get('preserve_protected_removals'):
            return build_plan(preview, context, **options)
        plan = build_plan({**preview, 'cancelledPeople': []}, context, **options)
        plan['inputFingerprint'] = input_fingerprint(preview)
        plan['digest'] = change_plan.digest({key: value for key, value in plan.items() if key != 'digest'})
        return plan

    workbooks = {}
    files = cancelled_rows()
    old = upload(owner, 'SB', data=files, workbooks=workbooks)
    with monkeypatch.context() as legacy:
        legacy.setattr(change_plan, 'build_plan', legacy_build_plan)
        plan, result = confirm_takeover(old)
    assert result['peopleRemoved'] == 0
    assert [person['personId'] for person in plan['people']['withheld']] == [target_id]

    def resend():
        entries, rooms = workbooks['SB']
        response = app.test_client().post('/api/import/fis/preview', data={
            'eventId': str(owner.id), 'createSession': 'true', 'reuseKnownFiles': 'true', 'snapshotScope': 'AUTO',
            'files': [(io.BytesIO(entries), 'entries.xlsx'), (io.BytesIO(rooms), 'rooms.xlsx')],
        })
        assert response.status_code == 200, response.json
        return response.json

    same = resend()
    assert same['reusedKnownFiles'] and same['knownFilesRequiresReview'] and not same['alreadyImported']
    ready = compose(same, owner)
    assert ready.status_code == 200, ready.json
    _, result = confirm_takeover({'session': ready.json})
    assert result['peopleRemoved'] == 1 and not result['peopleCreated']
    assert db.session.get(Athlete, target_id) is None
    again = resend()
    assert again['alreadyImported'] and not again['knownFilesRequiresReview']
    assert Athlete.query.filter_by(event_id=owner.id).count() == 3


@pytest.mark.parametrize('missing_person', [False, True])
def test_takeover_cancellation_with_withheld_person_imports_only_independent_changes(owner, missing_person):
    run(upload(owner, 'SB'), owner)
    target = Athlete.query.filter_by(firstname='SyntheticSB0').one()
    withheld = Athlete.query.filter_by(firstname='SyntheticSB1').one()
    survivor = Athlete.query.filter_by(firstname='SyntheticSB2').one()
    missing = Athlete.query.filter_by(firstname='SyntheticSB3').one()
    target_id, withheld_id, survivor_id, missing_id = target.id, withheld.id, survivor.id, missing.id
    shared = booking([target, survivor])
    shared_id = shared.id
    protected = RoomBooking(event_id=owner.id, hotel_id=shared.hotel_id, room_type_id=shared.room_type_id,
                            check_in_date=shared.check_in_date, check_out_date=shared.check_out_date)
    db.session.add(protected); db.session.flush()
    db.session.add(RoomBookingOccupant(room_booking_id=protected.id, athlete_id=withheld_id))
    db.session.commit()
    protected_before = protected.to_dict()
    missing_before = snapshot([missing])
    data = cancelled_rows()
    data[1]['Room_type'] = 'No Room'
    if missing_person:
        data = data[:3]
    data.append({**rows('SB')[2], 'Firstname': 'IndependentNew', 'Fiscode': '9000199',
                 'Competitorid/Staff ID': 'staff9000199', 'Present': 'YES'})
    draft = upload(owner, 'SB', data=data)
    assert any(e['code'] == 'ACCOMMODATION_REQUIREMENT_BOOKINGS' for e in draft['errors'])
    plan, summary = confirm_takeover(draft)  # Also rejects approval without destructive consent.
    assert summary['peopleCreated'] == summary['peopleWithheld'] == summary['peopleRemoved'] == 1
    assert plan['requiresDestructiveConfirmation']
    assert [p['personId'] for p in plan['people']['remove']] == [target_id]
    assert db.session.get(Athlete, target_id) is None
    assert RoomBookingOccupant.query.filter_by(room_booking_id=shared_id, athlete_id=survivor_id).count() == 1
    assert db.session.get(RoomBooking, protected.id).to_dict() == protected_before
    assert db.session.get(Athlete, withheld_id).accommodation_requirement == 'REQUIRED'
    if missing_person:
        assert snapshot([db.session.get(Athlete, missing_id)]) == missing_before
    ids = {person.id for person in Athlete.query.all()}
    _, repeated = confirm_takeover(upload(owner, 'SB', data=data))
    assert repeated['peopleCreated'] == repeated['peopleRemoved'] == 0
    assert {person.id for person in Athlete.query.all()} == ids


@pytest.mark.parametrize('protection', ['source-key', 'fis-key', 'staff-key', 'name-key', 'person-id', 'weak-cancellation'])
def test_partial_roster_does_not_remove_withheld_or_weakly_identified_cancellation(owner, protection):
    from imports.change_plan import build_plan
    from imports.identity import build_name_key
    from imports.read_context import ImportReadContext

    run(upload(owner, 'SB'), owner)
    target = Athlete.query.filter_by(firstname='SyntheticSB0').one()
    draft = upload(owner, 'SB', data=cancelled_rows())
    preview = copy.deepcopy(draft)
    entry = preview['cancelledPeople'][0]
    withheld = {'groupKey': 'unrelated', 'reason': 'Unresolved test conflict'}
    if protection == 'source-key':
        entry['matchKey'] = withheld['groupKey'] = 'reviewed-source-alias'
    elif protection == 'fis-key': withheld['groupKey'] = target.fis_code
    elif protection == 'staff-key': withheld['groupKey'] = target.competitor_id
    elif protection == 'name-key': withheld['groupKey'] = build_name_key(target.lastname, target.firstname, target.nation_code)
    elif protection == 'person-id': withheld['personId'] = target.id
    else: entry['fisCode'] = entry['competitorId'] = None
    preview['withheldPeople'] = [withheld]
    session = db.session.get(ImportSession, int(draft['session']['id']))
    plan = build_plan(preview, ImportReadContext(owner.id), version=session.current_version,
                      preserve_protected_removals=True)
    assert not plan['people']['remove'] and not plan['memberships']['remove']
    assert not plan['operations']['bookingIds']
    assert Athlete.query.count() == 4


def test_partial_roster_cancellation_preserves_other_sport_memberships(owner):
    from imports.change_plan import build_plan
    from imports.read_context import ImportReadContext
    from test_partial_nation_snapshots import shared_fs

    run(upload(owner, 'SB'), owner)
    run(upload(owner, 'FS', data=shared_fs()), owner)
    target = Athlete.query.filter_by(firstname='SyntheticSB0').one()
    fs_ids = {c.id for c in target.competitions if c.import_code.startswith('WSC_HP_M_8')}
    assert fs_ids
    before = snapshot(Athlete.query.filter(Athlete.firstname.like('SyntheticFS%')).all())
    draft = upload(owner, 'SB', data=cancelled_rows())
    preview = copy.deepcopy(draft)
    preview['withheldPeople'] = [{'groupKey': rows('SB')[1]['Fiscode'], 'reason': 'Unresolved test conflict'}]
    session = db.session.get(ImportSession, int(draft['session']['id']))
    plan = build_plan(preview, ImportReadContext(owner.id), version=session.current_version,
                      preserve_protected_removals=True)
    assert not plan['people']['remove']
    assert not any(row['competitionId'] in fs_ids for row in plan['memberships']['remove'])
    assert snapshot(Athlete.query.filter(Athlete.firstname.like('SyntheticFS%')).all()) == before
