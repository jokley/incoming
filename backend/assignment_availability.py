"""Read-only, request-local accommodation eligibility; never writes allocations."""
from accommodation_requirements import NO_BOOKABLE_DEMAND
from accommodation_scope import event_query
from datetime import date
from functools import cache
from types import SimpleNamespace
from accommodation_coverage import booking_intervals_overlap
from accommodation_mutations import physical_room_usage
from accommodation_defaults import default_counts_as_single


NO_SINGLE_CONTINGENT = ('NO_KONTINGENT', 'Kein einzelnes Kontingent deckt den gesamten Aufenthalt ab. '
                        'Bitte einen passenden Zeitraum oder getrennte Aufenthaltssegmente wählen.')


def inventory_covers(inventory, start, end):
    return bool(start and end and inventory.available_from <= start < end <= inventory.available_until)


def inventory_guard(inventories, bookings, start, end):
    overlapping = [b for b in bookings if booking_intervals_overlap(b.check_in_date, b.check_out_date, start, end)]
    # Compare supply and use over the same interval. A later contingent must
    # count when its bookings count; also check dates when supply decreases.
    checkpoints = sorted({start, end,
        *(value for i in inventories for value in (i.available_from, i.available_until) if start < value < end),
        *(value for b in overlapping for value in (b.check_in_date, b.check_out_date) if start < value < end)})
    for day, next_day in zip(checkpoints, checkpoints[1:]):
        rooms = sum(i.room_count for i in inventories if i.available_from <= day and i.available_until >= next_day)
        if not rooms:
            intervals = ', '.join(sorted({f'{i.available_from:%d.%m.%Y}–{i.available_until:%d.%m.%Y}' for i in inventories}))
            return 'NO_KONTINGENT', (f'Kein Kontingent am {day:%d.%m.%Y} für den Aufenthalt {start:%d.%m.%Y}–{end:%d.%m.%Y} (Check-out). '
                + (f'Kontingentintervalle: {intervals}.' if intervals else 'Keine Kontingentintervalle vorhanden.'))
        active = [b for b in overlapping if b.check_in_date <= day < b.check_out_date]
        used = physical_room_usage(active)
        if used >= rooms:
            return 'KONTINGENT_EXCEEDED', (f'Zimmer am {day:%d.%m.%Y} im benötigten Zeitraum nicht verfügbar. '
                f'{used} von {rooms} Kontingentzimmern belegt.')
    return None


def is_standard_multibed_room(capacity, name, layout):
    from app import _room_type_label
    if layout or not 2 <= capacity <= 4:
        return False
    room_kind = _room_type_label(name)
    # A 3BZ/4BZ designation describes the room, even when it is offered as a DZ.
    return room_kind == 'multi' or (capacity >= 3 and room_kind != 'appartment')


def shared_room_use(room_type, single_status):
    """An explicit sole-use wish or approval is never an implicit shared assignment."""
    from app import _room_type_label, _normalize_text
    return (single_status != 'APPROVED_EXTRA'
            and _room_type_label(room_type) != 'single'
            and _normalize_text(room_type) != 'double alone')


def multibed_use_allowed(capacity, person_count, *, shared_use, counts_as_single):
    if counts_as_single:
        return capacity == 2 and person_count == 1
    return shared_use


MULTIBED_SINGLE_USE_NOTE = 'Einzelbelegung im Mehrbettzimmer: wird als EZ gewertet.'
MULTIBED_USE_MISMATCH = 'Dieses Mehrbettzimmer erlaubt die gewünschte Belegungsart nicht.'


def standard_join_period(booking, start, end, *, shared_use):
    """Use one physical room for the union, with a genuine shared period."""
    from app import _room_type_label
    if booking.check_in_date == start and booking.check_out_date == end:
        return (start, end), None
    room_type = booking.room_type
    layout = room_type.apartment_layout if room_type else None
    single_double_apartment = (layout and layout['bedrooms'] == [2]
                               and room_type.max_persons == 2 and booking.bedroom_index == 1)
    if (booking.hotel.accommodation_type == 'EXTERNAL' or not room_type
            or ((layout or _room_type_label(room_type.name) == 'appartment') and not single_double_apartment)
            or not (booking.room_number or '').strip()
            or booking.effective_counts_as_single or not shared_use
            or not booking.check_in_date or not booking.check_out_date
            or not booking_intervals_overlap(booking.check_in_date, booking.check_out_date, start, end)):
        return None, 'Unterschiedliche Aufenthalte können nur im selben eindeutig zugeordneten Mehrbettzimmer mit gemeinsamen Nächten verbunden werden.'
    return (min(start, booking.check_in_date), max(end, booking.check_out_date)), None


def standard_join_inventory_guard(inventories, inventory, rows, start, end, *, assigned_rows, same_room):
    """Check the target as one occupied room across every night of the union."""
    failure = inventory_guard(inventories, rows, start, end)
    if failure:
        return failure
    if not inventory or not inventory_covers(inventory, start, end):
        return NO_SINGLE_CONTINGENT
    failure = inventory_guard([inventory], assigned_rows, start, end)
    if failure:
        return failure
    if any(booking_intervals_overlap(b.check_in_date, b.check_out_date, start, end) for b in same_room):
        return 'ROOM_BOOKING_OVERLAP', 'Zimmer im benötigten Zeitraum nicht verfügbar.'
    return None


def load_context(*, hotel_id=None):
    """Bulk-load only accommodation evidence, without quota/audit projections."""
    from app import _build_virtual_slots
    from models import Athlete, Hotel, HotelRoomInventory, RoomBooking, db
    from accommodation_coverage import athlete_accommodation_coverage
    people = event_query(Athlete).all()
    bookings = event_query(RoomBooking).options(db.joinedload(RoomBooking.occupants),
        db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type)).all()
    hotels_query = event_query(Hotel).options(db.joinedload(Hotel.room_inventories).joinedload(HotelRoomInventory.room_type))
    hotels = (hotels_query if hotel_id is None else hotels_query.filter_by(id=hotel_id)).all()
    by_person = {}
    for booking in bookings:
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(booking)
        for occupant in booking.occupants:
            by_person.setdefault(occupant.athlete_id, []).append(booking)
    occupants = [{'athleteId':str(person.id),
        'accommodationRequirement':person.accommodation_requirement,
        'single_room_status':person.single_room_status,
        'roomType':person.room_type, 'operativeStaySegments':person.operative_stay_segments or [],
        'accommodationCoverage':athlete_accommodation_coverage(person, by_person.get(person.id,[]))} for person in people]
    sections = []
    inventories = []
    for hotel in hotels:
        by_type = {}
        for inventory in hotel.room_inventories:
            inventories.append(inventory)
            by_type.setdefault(inventory.room_type_id, []).append(inventory)
        room_types = {rows[0].room_type_id: rows[0].room_type for rows in by_type.values()}
        room_types.update({b.room_type_id: b.room_type for b in bookings if b.hotel_id == hotel.id and b.room_type})
        sections.append({'hotelId':str(hotel.id),'accommodationType':hotel.accommodation_type,
            'slots':[] if hotel.accommodation_type == 'EXTERNAL' else [slot
                for type_id, room_type in room_types.items()
                for slot in _build_virtual_slots(hotel,room_type,by_type.get(type_id,[]),bookings)]})
    return {'units':{'assigned':[],'unassigned':[{'occupants':occupants}]},'hotels':sections}, (inventories,bookings)


def project(planning, needs, population_ids, loaded=None, *, include_fit=True):
    from app import _room_type_label, _planned_room_key, _inventory_room_coordinates
    from apartment_occupancy import evaluate
    from models import HotelRoomInventory, RoomBooking, db
    inventories, bookings = loaded if loaded is not None else (
        event_query(HotelRoomInventory).all(),
        event_query(RoomBooking).options(db.joinedload(RoomBooking.occupants),
            db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type)).all())
    inv_index, booking_index = {}, {}
    for inv in inventories:
        inv_index.setdefault((str(inv.hotel_id), str(inv.room_type_id)), []).append(inv)
    for b in bookings:
        booking_index.setdefault((str(b.hotel_id), str(b.room_type_id)), []).append(b)
    people = {p['athleteId']: p for u in planning['units']['assigned'] + planning['units']['unassigned'] for p in u['occupants']}
    def requested_room(identity, start, end):
        person = people[identity]
        return next((row['roomType'] for row in person.get('operativeStaySegments', [])
                     if row['checkInDate'] <= start.isoformat() < end.isoformat() <= row['checkOutDate']),
                    person.get('roomType'))

    @cache
    def allows_shared(identity, start, end):
        return shared_room_use(requested_room(identity, start, end), people[identity].get('single_room_status'))

    @cache
    def slot_kind(name):
        return _room_type_label(name)

    @cache
    def shared_multibed_kind(capacity, name):
        return is_standard_multibed_room(capacity, name, None)

    def shared_use(ids, start, end):
        return all(allows_shared(i, start, end) for i in ids)

    def shared_multibed(slot):
        return not slot.get('apartmentLayout') and shared_multibed_kind(slot['capacity'], slot['roomTypeName'])


    validated = []
    seen = set()
    for need in needs:
        ids = list(dict.fromkeys(str(i) for i in need['athleteIds']))
        interval = {k: need[k] for k in ('checkInDate', 'checkOutDate')}
        start, end = (date.fromisoformat(interval[k]) for k in ('checkInDate', 'checkOutDate'))
        valid = bool(ids and len(ids) <= 4 and start < end)
        for identity in ids:
            person = people.get(identity)
            coverage = (person or {}).get('accommodationCoverage', {})
            valid = valid and bool(person and person.get('accommodationRequirement') not in NO_BOOKABLE_DEMAND and coverage.get('coverageStatus') != 'CONFLICT' and interval in coverage.get('openIntervals', []))
            marker = (identity, start, end)
            if marker in seen:
                raise ValueError('Doppelter offener Zeitraum')
            seen.add(marker)
        validated.append((need['key'], ids, start, end, valid))

    # The planning view already maps custom room numbers to their visible slot.
    # Consume that mapping for both serialized and request-local ORM snapshots.
    slot_booking_ids = {slot['slotId']: {str(b['bookingId'] if isinstance(b, dict) else b.id)
        for b in slot['bookings']} for hotel in planning['hotels'] for slot in hotel['slots']}

    booking_inventory = {identity: slot['inventoryId']
        for hotel in planning['hotels'] for slot in hotel['slots']
        for identity in slot_booking_ids[slot['slotId']]}
    inventories_by_id = {str(row.id): row for row in inventories}

    def belongs_to_slot(booking, slot):
        return (str(booking.id) in slot_booking_ids[slot['slotId']]
            or (booking.id < 0 and booking.room_number == slot['roomNumber']))

    guard_cache = {}

    def cached_guard(key, slot, rows, start, end, excluded=None, extra=()):
        inventory_id = slot['inventoryId']
        inventory = inventories_by_id.get(inventory_id)
        cache_key = (key, inventory_id, start, end, excluded,
                     tuple((b.id,b.room_number,b.check_in_date,b.check_out_date) for b in extra))
        if cache_key not in guard_cache:
            failure = inventory_guard(inv_index.get(key, []), rows, start, end)
            if not failure:
                if inventory and inventory_covers(inventory, start, end):
                    assigned = [b for b in rows if booking_inventory.get(str(b.id)) in (None, inventory_id)
                        and (b.id >= 0 or _inventory_room_coordinates(b.room_number)[0] == inventory.id)]
                    failure = inventory_guard([inventory], assigned, start, end)
                else:
                    failure = NO_SINGLE_CONTINGENT
            guard_cache[cache_key] = failure
        return guard_cache[cache_key]

    def single_use(slot, ids, start, end):
        capacity = slot['capacity']
        if (capacity == 2 and len(ids) == 1 and not shared_use(ids, start, end)
                and shared_multibed(slot)):
            return True
        return default_counts_as_single(capacity, len(ids),
            single_request=any(_room_type_label(requested_room(i, start, end)) == 'single' for i in ids),
            approved_extra=any(people[i].get('single_room_status') == 'APPROVED_EXTRA' for i in ids))

    def free_target(hotel, slot, ids, start, end, valid):
        reason = eligibility(hotel, slot, ids, start, end, valid, [])
        note = (not reason and slot['capacity'] == 2 and len(ids) == 1
                and shared_multibed(slot) and not allows_shared(ids[0], start, end))
        return {'slotId': slot['slotId'], 'status': 'blocked' if reason else 'warning' if note else 'valid',
                'messages': [reason] if reason else [MULTIBED_SINGLE_USE_NOTE] if note else []}

    def eligibility(hotel, slot, ids, start, end, valid, extra):
        if not valid:
            return 'Offenen Unterkunftsbedarf prüfen.'
        if hotel.get('accommodationType') == 'EXTERNAL':
            return 'Externes Hotel separat zuweisen.'
        if slot['capacity'] < len(ids):
            return f"Nur {slot['capacity']} Platz verfügbar."
        allowed = ['single', 'double'] if len(ids) == 1 else ['double']
        # A two-place apartment can accommodate the same one/two-person needs.
        # Keep larger apartments and all capacity/date/occupancy guards unchanged.
        if slot['capacity'] == 2:
            allowed.append('appartment')
        if shared_multibed(slot):
            can_share = shared_use(ids, start, end)
            single = not can_share and slot['capacity'] == 2 and len(ids) == 1
            if not multibed_use_allowed(slot['capacity'], len(ids), shared_use=can_share, counts_as_single=single):
                return MULTIBED_USE_MISMATCH
        elif slot_kind(slot['roomTypeName']) not in allowed:
            return 'Zimmer passt nicht zum Zimmerwunsch.'
        key = (hotel['hotelId'], slot['roomTypeId'])
        rows = booking_index.get(key, []) + extra
        failure = cached_guard(key, slot, rows, start, end, extra=extra)
        if failure:
            return failure[1]
        if any(belongs_to_slot(b, slot) and booking_intervals_overlap(b.check_in_date, b.check_out_date, start, end) for b in rows):
            return 'Zimmer im benötigten Zeitraum nicht verfügbar.'
        return None

    def join_reason(hotel, slot, booking, ids, start, end, valid, extra):
        if not valid:
            return 'Offenen Unterkunftsbedarf prüfen.'
        if (booking.effective_counts_as_single
                and not (booking.is_double_room and len(booking.occupants) == len(ids) == 1)):
            return 'Zimmer durch EZ-Nutzung gesperrt.'
        use_shared = shared_use(ids, start, end)
        if shared_multibed(slot) and not use_shared:
            return MULTIBED_USE_MISMATCH
        period, reason = standard_join_period(booking, start, end, shared_use=use_shared)
        if reason:
            return reason
        start, end = period
        key = (hotel['hotelId'], slot['roomTypeId'])
        rows = [b for b in booking_index.get(key, []) if b.id != booking.id] + extra
        count = len(booking.occupants) + len(ids)
        if slot.get('apartmentLayout'):
            if booking.bedroom_index is None:
                return 'Bestandsbuchung klären: zuerst einen Schlafraum zuordnen.'
            apartment = [b for b in rows if belongs_to_slot(b, slot)]
            reason, rules = evaluate(slot['apartmentLayout'], slot['capacity'], booking.bedroom_index,
                                     count, apartment, start, end)
            failure = cached_guard(key, slot, [b for b in rows if b not in apartment], start, end,
                                   excluded=slot['slotId'], extra=extra)
            return reason or (failure[1] if failure else None) or (
                'Ausnahme erforderlich: ' + ', '.join(rules) if rules else None)
        if count > slot['capacity']:
            return f"Nur {max(0, slot['capacity'] - len(booking.occupants))} Platz verfügbar."
        inventory_id = slot['inventoryId']
        assigned = [b for b in rows if booking_inventory.get(str(b.id)) in (None, inventory_id)
                    and (b.id >= 0 or str(_inventory_room_coordinates(b.room_number)[0]) == inventory_id)]
        room_key = _planned_room_key(booking.room_number) or booking.room_number
        same_room = [b for b in rows if belongs_to_slot(b, slot)
                     or (_planned_room_key(b.room_number) or b.room_number) == room_key]
        failure = standard_join_inventory_guard(inv_index.get(key, []), inventories_by_id.get(inventory_id),
            rows, start, end, assigned_rows=assigned, same_room=same_room)
        return failure[1] if failure else None

    def join_target(booking, reason):
        release = not reason and booking.effective_counts_as_single
        return {'slotId': f'booking:{booking.id}',
                'status': 'blocked' if reason else 'warning' if release else 'valid',
                'messages': [reason or 'EZ-Nutzung vor der gemeinsamen Belegung aufheben.'] if reason or release else []}

    def apartment_targets(hotel, slot, ids, start, end, valid, extra=()):
        layout = slot.get('apartmentLayout')
        if not layout:
            return []
        key = (hotel['hotelId'], slot['roomTypeId'])
        rows = [*booking_index.get(key, []), *extra]
        apartment = [row for row in rows if belongs_to_slot(row, slot)]
        failure = cached_guard(key, slot, [row for row in rows if row not in apartment], start, end,
                               excluded=slot['slotId'], extra=extra)
        targets = []
        for bedroom in range(1, len(layout['bedrooms']) + 1):
            reason, rules = evaluate(layout, slot['capacity'], bedroom, len(ids), apartment, start, end)
            message = ('Offenen Unterkunftsbedarf prüfen.' if not valid else failure[1] if failure else reason)
            targets.append({'slotId': f"{slot['slotId']}:bedroom:{bedroom}",
                            'status': 'blocked' if message else 'warning' if rules else 'valid',
                            'apartmentRules': rules if not message else [], 'bedroomIndex': bedroom,
                            'messages': [message] if message else
                                ['Ausnahme erforderlich: ' + ', '.join(rules)] if rules else []})
        return targets

    targets, fits = {}, {}
    for hotel in planning['hotels']:
        if hotel.get('accommodationType') == 'EXTERNAL':
            continue
        candidates = []
        for key, ids, start, end, valid in validated:
            options = []
            results = targets.setdefault(key, [])
            for slot in hotel['slots']:
                if slot.get('apartmentLayout'):
                    bedrooms = apartment_targets(hotel, slot, ids, start, end, valid)
                    results.extend(bedrooms)
                    options.extend({**slot, 'bedroomIndex': row['bedroomIndex']}
                                   for row in bedrooms if row['status'] == 'valid')
                    continue
                target = free_target(hotel, slot, ids, start, end, valid)
                results.append(target)
                if target['status'] != 'blocked':
                    options.append(slot)
            join_options=[]
            for slot in hotel['slots']:
                for booking in booking_index.get((hotel['hotelId'],slot['roomTypeId']),[]):
                    if not belongs_to_slot(booking, slot):
                        continue
                    reason=join_reason(hotel,slot,booking,ids,start,end,valid,[])
                    results.append(join_target(booking, reason))
                    # Apartment joins are available interactively. The aggregate witness
                    # does not track added occupants in existing apartment bookings.
                    if not reason and not booking.effective_counts_as_single and not slot.get('apartmentLayout'):
                        join_options.append((slot,booking))
            candidates.append((len(options)+len(join_options), key, ids, start, end, valid, options,join_options))
        # Individual buttons share this snapshot; no per-person HTTP requests.
        for key, ids, start, end, valid in validated:
            if len(ids) == 1:
                targets[f'{key}:athlete:{ids[0]}'] = targets[key]
                continue
            for identity in ids:
                results=targets.setdefault(f'{key}:athlete:{identity}', [])
                for slot in hotel['slots']:
                    if slot.get('apartmentLayout'):
                        results.extend(apartment_targets(hotel, slot, [identity], start, end, valid))
                    else:
                        results.append(free_target(hotel, slot, [identity], start, end, valid))
                    for booking in booking_index.get((hotel['hotelId'],slot['roomTypeId']),[]):
                        if belongs_to_slot(booking, slot):
                            reason=join_reason(hotel,slot,booking,[identity],start,end,valid,[])
                            results.append(join_target(booking, reason))
        if not include_fit:
            continue
        # A constructive feasibility witness, not an allocation or optimizer.
        # Constrained needs first. A partial result is explicitly a lower bound.
        extra_by_type, accommodated = {}, set()
        joined_counts={}
        for _, key, ids, start, end, valid, options, join_options in sorted(candidates, key=lambda c: (c[0], c[3], c[1])):
            if not valid:
                continue
            joined=False
            for slot,booking in join_options:
                if (len(booking.occupants)+joined_counts.get(booking.id,0)+len(ids) <= slot['capacity']
                        and join_reason(hotel,slot,booking,ids,start,end,valid,extra_by_type.get(slot['roomTypeId'],[])) is None):
                    joined_counts[booking.id]=joined_counts.get(booking.id,0)+len(ids)
                    extra = extra_by_type.setdefault(slot['roomTypeId'], [])
                    for left, right in ((start, booking.check_in_date), (booking.check_out_date, end)):
                        if left < right:
                            extra.append(SimpleNamespace(id=-len(extra)-1, room_number=slot['roomNumber'],
                                check_in_date=left, check_out_date=right, capacity=slot['capacity'],
                                occupant_count=len(ids), counts_as_single=True))
                    accommodated.update((identity,key) for identity in ids)
                    joined=True
                    break
            if joined:
                continue
            # Reuse a provisional shared room for an identical interval where the
            # existing join workflow would accept another occupant.
            shared=False
            for room_type_id, extra in extra_by_type.items():
                for reservation in extra:
                    provisional_slot = getattr(reservation, 'provisional_slot', None)
                    if (provisional_slot and reservation.check_in_date == start and reservation.check_out_date == end
                            and not reservation.counts_as_single
                            and reservation.occupant_count + len(ids) <= reservation.capacity
                            and (not shared_multibed(provisional_slot)
                                 or shared_use(ids, start, end))):
                        reservation.occupant_count+=len(ids)
                        accommodated.update((identity,key) for identity in ids)
                        shared=True
                        break
                if shared:
                    break
            if shared:
                continue
            for slot in sorted(options, key=lambda s: (s['capacity'], s['slotId'])):
                extra = extra_by_type.setdefault(slot['roomTypeId'], [])
                bedroom = slot.get('bedroomIndex')
                if bedroom:
                    target = apartment_targets(hotel, slot, ids, start, end, valid, extra)[bedroom - 1]
                    if target['status'] == 'valid':
                        extra.append(SimpleNamespace(id=-len(extra)-1, room_number=slot['roomNumber'],
                            check_in_date=start, check_out_date=end, bedroom_index=bedroom,
                            occupants=list(ids), occupant_count=len(ids), counts_as_single=len(ids)==1,
                            capacity=slot['apartmentLayout']['bedrooms'][bedroom-1]))
                        accommodated.update((identity, key) for identity in ids)
                        break
                    continue
                if eligibility(hotel, slot, ids, start, end, valid, extra) is None:
                    extra.append(SimpleNamespace(id=-len(extra)-1, room_number=slot['roomNumber'],
                        check_in_date=start, check_out_date=end, capacity=slot['capacity'],
                        occupant_count=len(ids), counts_as_single=single_use(slot, ids, start, end), provisional_slot=slot))
                    accommodated.update((identity, key) for identity in ids)
                    break
        required = {(identity, key) for key, ids, *_ in validated for identity in ids
                    if identity in people and people[identity].get('accommodationRequirement') not in NO_BOOKABLE_DEMAND}
        total_people = {identity for identity, _ in required}
        complete_people = total_people - {identity for identity, _ in required - accommodated}
        count = len(complete_people)
        used = any(str(o.athlete_id) in population_ids for b in bookings if str(b.hotel_id) == hotel['hotelId'] for o in b.occupants)
        state = 'FIT_ALL' if required and accommodated == required else 'FIT_PARTIAL' if accommodated else 'NO_FIT'
        fits[hotel['hotelId']] = {'state': state, 'count': count, 'total': len(total_people), 'alreadyUsed': used, 'conservative': state == 'FIT_PARTIAL'}
    return {'targets': targets, 'hotels': fits}
