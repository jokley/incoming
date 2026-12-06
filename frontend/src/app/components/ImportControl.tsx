import type { SharedOfficialDecision } from '../types';
import {FisAccommodationRequests, fisAccommodationRequirement} from './FisAccommodationRequests';
import {AccommodationRequirementField, FisDeviationBadge} from './AccommodationRequirementField';
import type {AccommodationRateCategory, AccommodationRequirement, OperativeAccommodationChanges, OperativeAccommodationField, FisAccommodationRequest} from '../types';
import { isOperativeRoomType, operativeRoomTypeOptions, requirementLabel } from '../services/accommodationRequirement';
import {MenuItem,TextField,Tooltip} from '@mui/material';
import type {NNPlanningControls} from '../types';
import {stayWindowText,stayWindowDetails} from '../services/stayWindow';
import {Fragment,useEffect,useRef,useState,type ReactNode} from 'react';
import {groupImportItems,quotaImportPlacement,sportClarifications} from '../services/importHints';
import type {QuotaPeopleFilter} from '../services/importHints';
import type {FisImportPreview,FisImportPreviewPerson,ImportControl} from '../types';
import type {ImportSession} from '../data/importSessions';
import {ContentCard,EnterpriseDialog,EnterpriseDialogActions,OpsButton,SectionHeader} from '../design-system';
import {disciplineDisplayName,sportAreaLabel} from '../services/competitionPresentation';
import {stayWindowNights} from '../services/stayWindow';
import {importFindings,findingField, findingSummary,sourceComparison,type ImportFinding} from '../services/importFindings';
import {AccommodationRateField} from './AccommodationRate';

export const visibleControlIssues=(control:ImportControl)=>control.issues.filter(issue=>issue.code!=='MULTIPLE_MEMBERSHIPS');
const value=(text?:string|null)=>text||'Nicht angegeben';
const entitlement=(status?:string|null)=>({IN_QUOTA:'Regulär abgedeckt',APPROVED_EXTRA:'Zusätzliches EZ genehmigt',APPROVAL_REQUIRED:'EZ-Genehmigung offen',QUOTA_EXEMPT:'EZ-Quoten-Ausnahme'}[status??''] ?? 'Keine EZ-Bewertung hinterlegt');
function Fact({label,children}:{label:string;children:ReactNode}) {return <div className="min-w-0"><dt className="text-xs text-[var(--ops-text-muted)]">{label}</dt><dd className="break-words text-sm">{children}</dd></div>;}
export type ImportPersonCorrection =
  | {field: 'requirement'; value: AccommodationRequirement | null}
  | {field: 'rate'; value: AccommodationRateCategory}
  | {field: 'operative'; value: OperativeAccommodationChanges}
  | {field: 'official'; value: SharedOfficialDecision}
  | {field: 'staySections'};

export function PersonControlDetails({person, preview, control, findings, requirement, tariff, dates, roomType, suggestions}: {
  person: FisImportPreviewPerson; preview: FisImportPreview; control?: ImportControl;
  findings?: ImportFinding[]; requirement?: ReactNode; tariff?: ReactNode; dates?: ReactNode; roomType?: ReactNode; suggestions?: ReactNode;
}) {
  const row = control?.people.find(item => item.personKey === person.matchKey);
  const rooms = preview.rooms.filter(room => room.person1Key === person.matchKey || room.person2Key === person.matchKey);
  const partners = [...new Set(rooms.map(room => {
    const partner = room.person1Key === person.matchKey ? room.person2Name : room.person1Name;
    return partner || room.sharedWithRawName;
  }).filter(Boolean))];
  const issues = (findings ?? importFindings(preview, control))
    .filter(issue => issue.kind !== 'info' && issue.personKeys.includes(person.matchKey));
  const requirementIssues = issues.filter(issue => findingField(issue) === 'Unterkunftsbedarf');
  const partnerIssues = issues.filter(issue => findingField(issue) === 'Zimmerpartner');
  const typeIssues = issues.filter(issue => findingField(issue) === 'Zimmertyp');
  const stayIssues = issues.filter(issue => issue.category === 'stay');
  const otherIssues = issues.filter(issue => !requirementIssues.includes(issue) && !stayIssues.includes(issue) && !partnerIssues.includes(issue) && !typeIssues.includes(issue));
  const messages = (items: ImportFinding[]) => [...new Set(items.map(item => item.code === 'IMPORT_SHARED_STAY_SECTIONS'
    ? 'Die Meldungen enthalten getrennte Aufenthalte. Diese können hier noch nicht gemeinsam korrigiert werden.'
    : item.category === 'technical' ? findingSummary(item) : item.message))].map(message => <p key={message} className={items.some(item => item.kind === 'error')
      ? 'text-sm text-[var(--ops-warning)]' : 'text-sm text-[var(--ops-text-muted)]'}>{message}</p>);
  const source = person.entryAccommodationSource ?? person.operativeAccommodationSource;
  return <div className="ops-import-ui space-y-4 [overflow-wrap:anywhere]">
    <p className="text-sm text-[var(--ops-text-muted)]">{[person.nationCode, person.function,
      row?.competitions.map(competition => competition.name).join(', ') || disciplineDisplayName(person.discipline ?? '')].filter(Boolean).join(' · ')}</p>
    {suggestions}
    <section aria-label="Aufenthalt und Unterkunft" className="space-y-3 border-t border-[var(--ops-divider)] pt-3">
      {dates && <h3 className="text-sm font-bold">Operative Entscheidung</h3>}
      {dates ?? <dl className="grid gap-2 sm:grid-cols-2">
        <Fact label="Anreise">{value(person.arrivalDate)}</Fact>
        <Fact label="Abreise">{value(person.departureDate)}</Fact>
      </dl>}
      {!dates && messages(stayIssues)}
      {stayIssues.length === 0 && stayWindowText(row?.stayWindow) && <p className="text-sm" title={stayWindowDetails(row?.stayWindow)}>{stayWindowText(row?.stayWindow)} {stayWindowNights(row?.stayWindow)}</p>}
      {requirement ?? <dl><Fact label="Unterkunftsbedarf">{requirementLabel(person.accommodationRequirement)} <FisDeviationBadge person={person} field="requirement"/></Fact></dl>}
      {suggestions && requirementIssues.length
        ? <p className="text-sm text-[var(--ops-warning)]">Unterkunftsbedarf klären.</p>
        : messages(requirementIssues)}
      <div className="grid items-start gap-3 sm:grid-cols-2">
        {roomType ?? <dl><Fact label="Zimmertyp">{value(person.roomType)}{messages(typeIssues)}</Fact></dl>}
        <dl className="min-w-0"><Fact label="Zimmerpartner">{partners.join(', ') || value(person.sharedWithName)}{partnerIssues.some(i=>i.kind==='error')
          ? <p className="text-sm text-[var(--ops-warning)]">Die Zimmerpartnerwünsche widersprechen sich.</p> : messages(partnerIssues)}</Fact></dl>
      </div>
      {suggestions && otherIssues.length
        ? <p className="text-sm text-[var(--ops-warning)]">Weitere Prüfpunkte stehen in den Details.</p>
        : messages(otherIssues)}
    </section>
    {tariff ?? <dl><Fact label="Unterkunftstarif">{person.accommodationRateCategory === 'SPECIAL' ? 'Sondertarif' : 'Regulärer Tarif'} <FisDeviationBadge person={person} field="rate"/></Fact></dl>}
    <details className="text-sm text-[var(--ops-text-muted)]">
      <summary className="cursor-pointer font-bold">FIS-Meldung und Quellen</summary>
      <p className="mt-2">Entries List · {person.sourceRows?.map(item => `Version ${item.version} · Zeile ${item.row ?? '–'}`).join(', ') || `Zeile ${person.rowNumber}`}</p>
      <p>{value(source ? source.roomType : person.roomType)} · {value(source ? source.arrivalDate : person.arrivalDate)} – {value(source ? source.departureDate : person.departureDate)}</p>
      {rooms.map((room, index) => <p key={index}>Room List · {room.sourceRows?.map(item => `Version ${item.version} · Zeile ${item.row ?? '–'}`).join(', ') || `Zeile ${room.rowNumber}`} · {room.roomType} · {value(room.checkInDate)} – {value(room.checkOutDate)} · {value(room.sharedWithRawName)}</p>)}
      {issues.map(issue=><p key={issue.id}>{issue.message} · {issue.code}</p>)}
      {issues.flatMap(issue => sourceComparison(issue, preview)).map((entry, index) =>
        <p key={index}>{entry.family} · Zeile {entry.row ?? '–'} · {entry.requirement} · {entry.arrival} – {entry.departure}</p>)}
      <p>EZ-Status · {entitlement(person.singleRoomEntitlement)}{person.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' && ' · Weltmeister-EZ-Ausnahme'}</p>
    </details>
  </div>;
}

export function ImportPersonDialog({person, preview, session, findings, onClose, canWrite, busy, onSave}: {
  person: FisImportPreviewPerson; preview: FisImportPreview; session: ImportSession | null; findings: ImportFinding[];
  onClose: () => void; canWrite: boolean; busy: boolean;
  onSave: (correction: ImportPersonCorrection, reason: string, advance: boolean) => Promise<boolean>;
}) {
  const [correction, setCorrection] = useState<ImportPersonCorrection | null>(null);
  const [reason, setReason] = useState('');
  const [manualStay, setManualStay] = useState({arrivalDate: '', departureDate: ''});
  const [error, setError] = useState('');
  const [errorField, setErrorField] = useState<OperativeAccommodationField>();
  const [saved, setSaved] = useState(false);
  const [selectedSuggestion, setSelectedSuggestion] = useState<number>();
  const [suggestionNotice, setSuggestionNotice] = useState('');
  const blockers = findings.filter(issue => issue.kind === 'error' && issue.personKeys.includes(person.matchKey));
  const blocked = blockers.length > 0;
  const stayBlocked = blockers.some(issue => issue.category === 'stay');
  const needIssue = blockers.some(issue => issue.code === 'ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT');
  const sharedNeedIssue = blockers.some(issue => issue.code === 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
      && findingField(issue) === 'Unterkunftsbedarf');
  const stagedOpen = !person.existingAthleteId && person.accommodationRequirement === 'UNRESOLVED'
    && findings.some(issue => issue.code === 'ACCOMMODATION_DEFERRED' && issue.personKeys.includes(person.matchKey));
  const hasSharedDeferralConflict = Boolean(person.confirmedOfficialLinkId && preview.submissionSources
    && blockers.some(issue => ['IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'].includes(issue.code)));
  const conflictingStay = blockers.some(({code, details}) =>
    ['IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'].includes(code)
    && Array.isArray(details?.requirements) && details.requirements.includes('REQUIRED') && details.requirements.includes('NO_ROOM')
    && Array.isArray(details?.fields) && details.fields.some(field => field === 'arrivalDate' || field === 'departureDate'));
  const canDefer = !conflictingStay && !person.existingAthleteId && Boolean(person.fisCode || person.competitorId)
    && (hasSharedDeferralConflict || blockers.some(issue => ['ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT',
      'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS', 'ACCOMMODATION_REQUIREMENT_PARTNER_STAY'].includes(issue.code)));
  const operative = correction?.field === 'operative' ? correction.value : {};
  const dateValue = (field: 'arrivalDate' | 'departureDate') => operative[field] ?? person[field] ?? '';
  const arrival = dateValue('arrivalDate');
  const departure = dateValue('departureDate');
  const invalidDates = correction?.field === 'operative' && (!arrival || !departure || departure <= arrival);
  const canSave = canWrite && !busy && correction !== null && !invalidDates;
  const requirement = correction?.field === 'requirement' && correction.value
    ? {...person, accommodationRequirement: correction.value} : person;
  const choose = (next: ImportPersonCorrection | null) => {
    if (correction?.field !== next?.field) setReason('');
    if (!next || next.field === 'rate' || (next.field === 'requirement' && (!next.value || next.value === 'UNRESOLVED'))) {
      setSelectedSuggestion(undefined);
      setSuggestionNotice('');
    }
    setCorrection(next);
    setError('');
    setErrorField(undefined);
    setSaved(false);
  };
  const save = async (advance: boolean) => {
    if (!canSave || !correction) return;
    setError('');
    try {
      if (await onSave(correction, reason.trim(), advance)) {
        setCorrection(null);
        setReason('');
        setSaved(true);
      }
    } catch (failure) {
      if (failure instanceof Error && 'field' in failure)
        setErrorField(failure.field as OperativeAccommodationField);
      setError(failure instanceof Error && !/^[A-Z_]+$/.test(failure.message) ? failure.message : 'Die Änderung konnte nicht gespeichert werden.');
    }
  };
  const editOperative = (field: OperativeAccommodationField, value: string) => {
    const changes = {...operative};
    if (value === (person[field] ?? '')) delete changes[field];
    else changes[field] = value;
    choose(Object.keys(changes).length ? {field: 'operative', value: changes} : null);
  };
  const paired = Boolean(person.sharedWithName || preview.rooms.some(room =>
    (room.person1Key === person.matchKey || room.person2Key === person.matchKey)
      && (room.person2Key || room.sharedWithRawName)));
  const selectSuggestion = (request: FisAccommodationRequest, index: number) => {
    const requested = fisAccommodationRequirement(request);
    const current = person.accommodationRequirement ?? 'REQUIRED';
    const canSetNeed = !stayBlocked && current !== 'UNRESOLVED';
    const needsDecision = requested && (requested !== current || needIssue || sharedNeedIssue);
    const changes: OperativeAccommodationChanges = {};
    let notice = '';
    if (needsDecision && canSetNeed) {
      choose({field: 'requirement', value: requested});
      notice = 'Unterkunftsbedarf ausgewählt. Weitere Werte können nach dem Speichern geprüft werden.';
    } else if ((!paired && !request.partner) || current === 'UNRESOLVED') {
      if (request.arrivalDate && request.departureDate && request.arrivalDate < request.departureDate) {
        if (request.arrivalDate !== person.arrivalDate) changes.arrivalDate = request.arrivalDate;
        if (request.departureDate !== person.departureDate) changes.departureDate = request.departureDate;
      }
      const type = request.roomType;
      if (current === 'REQUIRED' && requested === 'REQUIRED' && isOperativeRoomType(type) && type !== person.roomType)
        changes.roomType = type;
      choose(Object.keys(changes).length ? {field: 'operative', value: changes} : null);
    } else {
      choose(null);
    }
    if (paired || request.partner)
      notice += (notice ? ' ' : '') + (Object.keys(changes).length || needsDecision && canSetNeed
        ? 'Der Zimmerpartnerwunsch bleibt zur Klärung offen.'
        : 'Zimmerpartner zuerst klären oder Unterkunft offen übernehmen, sofern angeboten.');
    if (!notice && !Object.keys(changes).length)
      notice = needsDecision ? 'Diese Meldung erfordert eine separate Klärung.' : 'Die speicherbaren Angaben stehen bereits im Formular.';
    setSelectedSuggestion(index);
    setSuggestionNotice(notice);
  };
  const deferredByReview = person.accommodationRequirement === 'UNRESOLVED' && !stagedOpen
    && (person.unresolvedSourceAccommodation || findings.some(issue =>
      issue.code === 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED' && issue.personKeys.includes(person.matchKey)));
  const officialReview = person.sharedOfficialReview;
  const sections = preview.staySectionProposals?.[person.matchKey];
  const allowOperative = !sections && !officialReview?.fields.stay && canWrite && !deferredByReview && !busy && (!correction || correction.field === 'operative');
  const fieldMessage = (field: OperativeAccommodationField) => {
    if (errorField === field) return error;
    if (field === 'arrivalDate' && invalidDates && !arrival) return 'Bitte eine Anreise eingeben.';
    if (field === 'departureDate' && invalidDates && arrival)
      return 'Bitte eine Abreise nach der Anreise eingeben.';
    const hit = blockers.find(issue => field === 'roomType' ? findingField(issue) === 'Zimmertyp'
      : field === 'departureDate' && issue.category === 'stay');
    if (hit?.code === 'IMPORT_SHARED_STAY_SECTIONS' || hit?.code === 'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS')
      return 'FIS meldet getrennte Aufenthalte.';
    return hit && (field === 'roomType' ? 'Zimmertyp prüfen.' : 'Gemeldeten Aufenthalt prüfen.');
  };
  const dateField = (field: 'arrivalDate' | 'departureDate', label: string) => {
    const invalid = errorField === field || Boolean(invalidDates && (field === 'arrivalDate' ? !arrival : arrival));
    const message = fieldMessage(field);
    return <div className="flex items-center gap-1.5">
      <TextField fullWidth type="date" size="small" label={label} value={dateValue(field)}
        disabled={!allowOperative} error={invalid} helperText={message}
        FormHelperTextProps={{sx: {color: message && !invalid ? 'warning.main' : undefined}}}
        slotProps={{inputLabel: {shrink: true}}} onChange={event => editOperative(field, event.target.value)}/>
      <FisDeviationBadge person={person} field={field}/>
    </div>;
  };
  const roomTypeValue = operative.roomType ?? person.roomType ?? '';
  const rateProtected = person.accommodationRateSource === 'APPROVAL'
    || person.accommodationRateApprovalId != null || Boolean(person.accommodationRateApprovalIds?.length)
    || ['NO_DISPO', 'NO_ROOM', 'UNRESOLVED'].includes(person.accommodationRequirement ?? '');
  return <EnterpriseDialog open title={`${person.firstname} ${person.lastname}`} size="medium" busy={busy} onClose={onClose}
    actions={<EnterpriseDialogActions cancelLabel="Schließen" submitLabel={blocked ? 'Speichern & weiter' : 'Speichern'}
      busy={busy} submitDisabled={!canSave} onCancel={onClose} onSubmit={() => void save(blocked)}
      secondary={correction && <OpsButton disabled={busy} onClick={() => choose(null)}>Änderung verwerfen</OpsButton>}/>}>
    {sections && <section aria-label="Getrennte Aufenthaltsabschnitte" className="mb-3 space-y-2 border-b pb-3 text-sm">
      <h3 className="font-semibold">{person.operativeStaySegments?.length
        ? 'Operative Aufenthaltsabschnitte' : 'Getrennte FIS-Aufenthalte'}</h3>
      {(person.operativeStaySegments ?? sections).map(section => <div key={section.family}>
        <strong>{section.family}</strong> · {section.checkInDate} – {section.checkOutDate}
        <p>Doppelzimmer · Wunschpartner {section.sharedWithName}</p>
        <small>Revision {section.sourceVersionId} · Entries List Zeile {section.entryRow} · Room List Zeile {section.roomRow}</small>
      </div>)}
      {!person.operativeStaySegments?.length && <OpsButton disabled={!canWrite || busy}
        onClick={() => choose({field: 'staySections'})}>Beide Abschnitte übernehmen</OpsButton>}
      {correction?.field === 'staySections' && <p>Getrennte Abschnitte zum Speichern ausgewählt.</p>}
    </section>}
    {officialReview && (['function', 'stay'] as const).map(field => {
      const review = officialReview.fields[field];
      if (!review) return null;
      const label = field === 'function' ? 'Operative Official-Funktion' : 'Operativer Aufenthalt';
      const text = (value: SharedOfficialDecision['value']) => typeof value === 'string'
        ? value : value ? `${value.arrivalDate} – ${value.departureDate}` : '—';
      const select = (origin: string, value?: SharedOfficialDecision['value']) =>
        choose({field: 'official', value: {field, origin, value, fingerprint: review.fingerprint}});
      const disabled = !canWrite || busy || review.blocked;
      return <fieldset key={field} disabled={disabled} className="mb-3 space-y-2 border-b pb-3">
        <legend className="font-semibold">{label}</legend>
        <p className="text-sm">{review.decision ? `Gespeichert: ${text(review.decision.value)} · ${review.decision.origin === 'MANUAL' ? 'Manuell' : review.decision.origin}`
          : review.previous ? `Quelle geändert · erneut prüfen · bisher ${text(review.previous.value)}` : 'Offen · gemeinsame Prüfung blockiert'}</p>
        {review.blocked && <p className="text-sm">Geschützte Bestandsdaten oder Room-List-Zuordnung zuerst klären.</p>}
        <div className="grid grid-cols-2 gap-2">
          {officialReview.sources.map(source => <div key={source.family}>
            <strong>{source.family}</strong> · Revision {source.versionId}{source.row ? ` · Zeile ${source.row}` : ''}
            <p>{field === 'function' ? source.function : `${source.arrivalDate ?? '—'} – ${source.departureDate ?? '—'}`}</p>
            <OpsButton disabled={disabled || (field === 'stay' && (!source.arrivalDate || !source.departureDate
              || source.arrivalDate >= source.departureDate))} onClick={() => select(source.family)}>
              {source.family} übernehmen
            </OpsButton>
          </div>)}
        </div>
        {field === 'function' ? <label>Manuelle Funktion <select defaultValue="" disabled={disabled}
          onChange={event => event.target.value && select('MANUAL', event.target.value)}>
          <option value="">Funktion wählen</option>
          {officialReview.roles.map(role => <option key={role}>{role}</option>)}
        </select></label> : <div className="flex flex-wrap gap-2">
          {(['arrivalDate', 'departureDate'] as const).map(key => <TextField key={key} type="date" size="small"
            label={key === 'arrivalDate' ? 'Manuelle Anreise' : 'Manuelle Abreise'}
            slotProps={{inputLabel: {shrink: true}}} value={manualStay[key]} disabled={disabled}
            onChange={event => setManualStay(current => ({...current, [key]:event.target.value}))}/>)}
          <OpsButton disabled={disabled || !manualStay.arrivalDate || !manualStay.departureDate
            || manualStay.arrivalDate >= manualStay.departureDate} onClick={() => select('MANUAL', manualStay)}>Zeitraum auswählen</OpsButton>
        </div>}
        {correction?.field === 'official' && correction.value.field === field &&
          <p className="text-sm">Ausgewählt: {correction.value.origin === 'MANUAL' ? text(correction.value.value) : correction.value.origin}</p>}
      </fieldset>;
    })}
    <PersonControlDetails person={person} preview={preview} control={session?.importControl} findings={findings}
      suggestions={<>
        <FisAccommodationRequests requests={person.reportedAccommodationRequests} operative={person}
          confirmationRequired={needIssue || sharedNeedIssue} actionLabel="Vorschlag ins Formular übernehmen"
          selected={selectedSuggestion} onSelect={canWrite && !officialReview && !sections ? selectSuggestion : undefined} disabled={() => busy}/>
        {suggestionNotice && <p role="status" className="text-sm text-[var(--ops-warning)]">{suggestionNotice}</p>}
      </>}
      dates={<div className="grid gap-2 sm:grid-cols-2">{dateField('arrivalDate', 'Anreise')}{dateField('departureDate', 'Abreise')}</div>}
      roomType={<div className="flex items-center gap-1.5">
        <TextField id="import-operative-room-type" select fullWidth size="small" label="Zimmertyp" value={roomTypeValue}
          slotProps={{inputLabel: {shrink: true}, select: {notched: true, SelectDisplayProps: {'aria-label': 'Zimmertyp'}}}}
          disabled={!allowOperative || person.accommodationRequirement !== 'REQUIRED'}
          error={errorField === 'roomType'} helperText={fieldMessage('roomType')}
          FormHelperTextProps={{sx: {color: errorField !== 'roomType' ? 'warning.main' : undefined}}}
          onChange={event => editOperative('roomType', event.target.value)}>
          {roomTypeValue && !isOperativeRoomType(roomTypeValue) && <MenuItem value={roomTypeValue} disabled>{roomTypeValue}</MenuItem>}
          {operativeRoomTypeOptions.map(({value, label}) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
        </TextField>
        <FisDeviationBadge person={person} field="roomType"/>
      </div>}
      requirement={<>
        <div className="flex items-center gap-1.5"><div className="min-w-0 flex-1"><AccommodationRequirementField person={requirement} hiddenProvenance allowNoDispo
          error={Boolean(error && correction?.field === 'requirement')}
          disabled={!canWrite || stayBlocked || (correction !== null && correction.field !== 'requirement') || (person.accommodationRequirement === 'UNRESOLVED' && !person.unresolvedSourceAccommodation)}
          unresolvedOnlyNoDispo={person.accommodationRequirement === 'UNRESOLVED'} onChange={value => choose(value === (person.accommodationRequirement ?? 'REQUIRED') ? null : {field: 'requirement', value})}/></div>
          {correction?.field !== 'requirement' && <FisDeviationBadge person={person} field="requirement"/>}</div>
        {person.accommodationRequirementSource === 'MANUAL' && <OpsButton disabled={!canWrite || stayBlocked || (correction !== null && correction.field !== 'requirement') || person.accommodationRequirement === 'UNRESOLVED'}
          onClick={() => choose({field: 'requirement', value: null})}>Zurück zur FIS-Meldung</OpsButton>}
        {person.accommodationRequirementSource !== 'MANUAL' && needIssue && !stayBlocked && correction?.field !== 'rate' && person.accommodationRequirement !== 'UNRESOLVED' && <OpsButton disabled={!canWrite}
          onClick={() => choose({field: 'requirement', value: person.accommodationRequirement || 'REQUIRED'})}>Angezeigten Bedarf bestätigen</OpsButton>}
        {deferredByReview && <p className="text-sm text-[var(--ops-warning)]">
          Unterkunft wird offen importiert. Bedarf{person.reportedAccommodationRequests?.some(request => request.partner) ? ' und Zimmerpartner' : ''} später im Athletendetail klären.
        </p>}
        {stagedOpen && <OpsButton disabled={!canWrite} onClick={() => choose({field: 'requirement', value: null})}>
          Offene Übernahme zurücknehmen
        </OpsButton>}
        {canDefer && <OpsButton disabled={!canWrite || correction?.field === 'rate'}
          onClick={() => choose({field: 'requirement', value: 'UNRESOLVED'})}>{stagedOpen && hasSharedDeferralConflict ? 'Gemeinsame offene Übernahme bestätigen' : 'Unterkunft offen übernehmen'}</OpsButton>}
        {correction?.field === 'requirement' && correction.value === 'UNRESOLVED' && <p className="text-sm text-[var(--ops-warning)]">Unterkunft im Athletendetail klären. Bis dahin ist keine Zuweisung möglich.{person.confirmedOfficialLinkId && preview.submissionSources && ' Betroffene Zimmerpartner bleiben ebenfalls offen.'}</p>}
        {correction?.field === 'requirement' && correction.value === null && <p className="text-sm">Beim Speichern wird der Quellwert erneut geprüft.</p>}
        {error && correction?.field === 'requirement' && <p role="alert" className="text-sm text-[var(--ops-error)]">{error}</p>}
      </>}
      tariff={<>
        <AccommodationRateField compact decision={person} value={correction?.field === 'rate' ? correction.value : person.accommodationRateCategory}
          disabled={!canWrite || rateProtected || (correction !== null && correction.field !== 'rate')}
          onChange={value => choose(value === (person.accommodationRateCategory ?? 'STANDARD') ? null : {field: 'rate', value})}/>
        {error && correction?.field === 'rate' && <p role="alert" className="text-sm text-[var(--ops-error)]">{error}</p>}
      </>}/>
    {correction && (correction.field === 'staySections' || correction.value !== null) && <TextField sx={{mt: 2}} fullWidth size="small" label="Bemerkung (optional)" value={reason}
      disabled={busy} slotProps={{htmlInput: {maxLength: 500}}} onChange={event => setReason(event.target.value)}/>}
    {error && (correction?.field === 'staySections' || correction?.field === 'operative' && !errorField) && <p role="alert" className="text-sm text-[var(--ops-error)]">{error}</p>}
    {saved && <p role="status" className="mt-2 text-sm">
      {blocked ? 'Gespeichert. Für diese Person ist noch eine Klärung nötig.' : 'Gespeichert und erneut geprüft.'}
      {!blocked && preview.errors.length > 0 && ' In der Meldung sind noch Fehler offen.'}
    </p>}
  </EnterpriseDialog>;
}
export function CompetitionDistribution({grouped=false,control,preview,nation,onPeople,focusSport}:{nn?:NNPlanningControls;grouped?:boolean;control?:ImportControl;preview?:FisImportPreview;nation?:string;onPeople?:(filter:QuotaPeopleFilter)=>void;focusSport?:boolean}) {
 const tableRef=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(focusSport)tableRef.current?.querySelector('[data-sport-review="true"]')?.scrollIntoView({block:'center'});},[focusSport,control,nation]);
 if(!control||!preview)return null;
 const athletes=preview.people.filter(p=>p.function?.toLowerCase()==='athlete'&&(!nation||p.nationCode===nation));
 const keys=new Set(athletes.map(p=>p.matchKey));
 const people=control.people.filter(p=>keys.has(p.personKey));
 const participating=control.competitions.filter(c=>people.some(p=>p.competitions.some(m=>m.id===c.id)));
 // Pair display rows only; rule values and assessments remain server-owned.
 const competitions=control.competitions.filter(c=>participating.some(p=>p.group===c.group&&disciplineDisplayName(p.name)===disciplineDisplayName(c.name)));
 if(!competitions.length)return null;
 const reviewIds=new Set(sportClarifications(control,nation).map(row=>row.id));
 const groups=[...new Set(competitions.map(c=>c.group))];
 const counts=(ids:Set<string>)=>{
  const members=people.filter(p=>p.competitions.some(c=>ids.has(c.id)));
  const personKeys=new Set(members.map(p=>p.personKey));
  const list=athletes.filter(p=>personKeys.has(p.matchKey));
  return [list.filter(p=>p.gender==='M').length,list.filter(p=>p.gender==='F'||p.gender==='W').length,list.length];
 };
 const entries=(ids:Set<string>)=>[0,1].map(i=>{
  const competition=competitions.find(c=>ids.has(c.id)&&(i===0?c.gender==='M':['F','W'].includes(c.gender??'')));
  const entry=competition?.sportEntries?.find(row=>row.nation===nation);
  return {competition,reported:entry?.reported??counts(ids)[i],entry};
 });
 const cells=(ids:Set<string>)=>{
  const genders=entries(ids);
  const team=competitions.filter(c=>ids.has(c.id)).flatMap(c=>c.sportEntries??[]).find(row=>row.nation===nation&&row.status==='TEAM_RULE');
  const assessed=genders.filter(row=>row.reported>0);
  const review=assessed.some(({entry})=>entry?.status==='REVIEW_REQUIRED'||(entry?.unverifiedAdditional??0)>0||(entry?.sharedPoolUnverifiedAdditional??0)>0);
  const missing=!assessed.length||assessed.some(({entry})=>!entry?.status||entry.status==='INCOMPLETE'||entry.regularMax==null||(entry.aboveRegular>0&&!entry.unverifiedAdditional&&!entry.champions.length));
  const champion=assessed.some(row=>row.entry?.status==='TITLE_COVERED');
  const hint=[...(team?[team]:[]),...genders.flatMap(row=>row.entry?[row.entry]:[])].map(entry=>`${entry.reason??'Gespeicherte Sportbewertung.'} Endgültige FIS-Zuteilung nicht bestätigt.${entry.sharedPoolReported!==null?` Gemeinsamer Slopestyle-/Big-Air-Pool: ${entry.sharedPoolReported} eindeutige Personen dieses Geschlechts / ${entry.sharedPoolRegularMax??'—'} regulär.`:''}${entry.champions.length?` Titelquelle: ${entry.champions.map(c=>c.source).join(', ')}`:''}`).join(' ')||'Keine eindeutige gespeicherte Wettbewerbsbewertung.';
  const action=(label:string,personKeys:string[],description:string)=>onPeople&&nation&&personKeys.length?<button type="button" className="text-left underline decoration-dotted underline-offset-2" style={{fontSize:'inherit',fontWeight:'inherit'}} aria-label={description} onClick={()=>onPeople({nation,role:'athletes',personKeys})}>{label}</button>:label;
  const explanations=genders.filter(({entry,reported})=>reported>0&&entry&&entry.status!=='INCOMPLETE'&&(entry.unverifiedAdditional>0||(entry.sharedPoolUnverifiedAdditional??0)>0||(entry.aboveRegular>0&&entry.champions.length>0)||entry.status==='REVIEW_REQUIRED'));
  const chip=<span data-tone={team||missing?'neutral':review?'warning':'success'} className={`min-w-0 whitespace-normal text-xs [overflow-wrap:anywhere] ${review?'text-[var(--ops-warning)]':'text-[var(--ops-text-muted)]'}`}>
   {team?'Teamwettbewerb – gesonderte Regel':<>
    {missing&&<span className="block">Bewertung unvollständig</span>}
    {!missing&&!review&&!champion&&'Innerhalb der Grenze'}
    {explanations.map(({entry,competition},i)=>{
     const title=entry.unverifiedAdditional>0?entry.championStarters:entry.aboveRegular;
     const gender=competition?.gender==='M'?'Männer':'Frauen';
     return <span key={i} className="block">{gender}: {title>0&&entry.champions.length>0&&<>{action(`${entry.regularMax} regulär + ${title} WM`,entry.champions.map(c=>c.personKey),`${competition?.name}: verifiziertes Weltmeisterrecht – Personen anzeigen`)}{entry.unverifiedAdditional>0?' · ':''}</>}
      {entry.unverifiedAdditional>0&&action(`${entry.unverifiedAdditional} zusätzliche ${entry.unverifiedAdditional===1?'Meldung':'Meldungen'} klären`,entry.personKeys,`${competition?.name}: zusätzliche Meldungen klären – Personen anzeigen`)}
      {(entry.sharedPoolUnverifiedAdditional??0)>0&&<span className="block">{action(entry.unverifiedAdditional>0?'Gemeinsamen Pool ebenfalls klären':`Gemeinsamer Pool: ${entry.sharedPoolUnverifiedAdditional} zusätzliche ${entry.sharedPoolUnverifiedAdditional===1?'Person':'Personen'} klären`,entry.poolPersonKeys??entry.personKeys,`${competition?.name}: gemeinsamen Pool klären – Personen anzeigen`)}</span>}
      {entry.status==='REVIEW_REQUIRED'&&!entry.unverifiedAdditional&&!entry.sharedPoolUnverifiedAdditional&&'Zusätzliche Meldungen klären'}
     </span>;
    })}
   </>}
  </span>;
  return <>
   {genders.map(({competition,reported,entry},i)=>{
    const aboveRegular=entry&&entry.regularMax!=null&&entry.status!=='INCOMPLETE'&&entry.status!=='TEAM_RULE'&&(entry.aboveRegular??0)>0;
    return <td key={i} className="whitespace-nowrap px-1 py-1 text-right tabular-nums sm:px-2">
    {onPeople&&nation&&entry?<button type="button" className="ops-import-link" style={{fontSize:'inherit'}} aria-label={`${competition?.name}: ${reported} Athleten anzeigen`} onClick={()=>onPeople({nation,role:'athletes',personKeys:entry.personKeys,competition:competition?.name})}>{reported}</button>:reported} / {aboveRegular?<Tooltip title={`${reported} gemeldet, ${entry.regularMax} regulär erlaubt. ${entry.status==='TITLE_COVERED'?'Verifiziertes Weltmeisterrecht berücksichtigt.':'Sportliche Übermeldung prüfen.'}`}><span tabIndex={0} className="font-semibold text-[var(--ops-warning)]">{entry.regularMax}</span></Tooltip>:entry?.regularMax??'—'}

   </td>;})}
   <td className="ops-table-wrap px-1 py-1 sm:px-2 [&_svg]:hidden sm:[&_svg]:block" title={hint}>{chip}</td>
  </>;
 };

 return <div ref={tableRef} className="min-w-0 overflow-x-auto" role="region" tabIndex={0} aria-label="Wettbewerbsteilnehmer – Tabelle horizontal scrollbar">
  <table className="w-full table-fixed text-[11px] sm:table-auto sm:text-sm"><caption className="pb-2 text-left text-xs text-[var(--ops-text-muted)]">Sportliche Meldungen · FIS-Zuteilung nicht bestätigt</caption>
   <colgroup><col className="w-[24%] sm:w-auto"/><col className="w-[18%] sm:w-auto"/><col className="w-[18%] sm:w-auto"/><col className="w-[40%] sm:w-auto"/></colgroup>
   <thead><tr><th scope="col" rowSpan={2} className="ops-table-wrap px-1 py-2 text-left sm:px-2">Wettbewerb</th><th scope="colgroup" colSpan={2} className="ops-table-wrap px-1 py-1 text-center font-normal sm:px-2">Gemeldete Starts / regulär</th><th scope="col" rowSpan={2} className="ops-table-wrap px-1 py-2 text-left sm:px-2">Bewertung</th></tr><tr>{['Männer','Frauen'].map(label=><th scope="col" key={label} className="px-1 pb-2 text-right sm:px-2">{label}</th>)}</tr></thead>
   <tbody>{(grouped?groupImportItems(groups,group=>({area:quotaImportPlacement(group??'',control).area})):[{area:'',items:groups}]).map(section=><Fragment key={section.area}>{grouped&&<tr><th scope="rowgroup" colSpan={4} className="bg-[var(--ops-surface-elevated)] px-1 py-2 text-left sm:px-2">{section.area}</th></tr>}{section.items.map(group=>{
    const list=competitions.filter(c=>c.group===group);
    const names=[...new Set(list.map(c=>disciplineDisplayName(c.name)))];
    return <Fragment key={group??'unknown'}>
     <tr className="border-t border-[var(--ops-divider)]"><th scope="rowgroup" colSpan={4} className="ops-table-wrap px-1 py-2 text-left sm:px-2">{group||'Nicht zugeordnet'}</th></tr>
     {names.map(name=><tr key={name} data-sport-review={list.some(c=>disciplineDisplayName(c.name)===name&&reviewIds.has(c.id))} className={list.some(c=>disciplineDisplayName(c.name)===name&&reviewIds.has(c.id))?'border-l-2 border-l-[var(--ops-warning)]':undefined}><th scope="row" className="ops-table-wrap py-1 pl-1 pr-1 text-left font-normal sm:pl-5 sm:pr-2">{name}</th>{cells(new Set(list.filter(c=>disciplineDisplayName(c.name)===name).map(c=>c.id)))}</tr>)}
    </Fragment>;
   })}</Fragment>)}</tbody>
  </table>
  <p className="mt-2 text-xs text-[var(--ops-text-muted)]">Keine FIS-Startfreigabe. Wettbewerbe nicht addieren.</p>
 </div>;
}
