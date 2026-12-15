import { AthleteTariffSelection, tariffSelectionValid } from './AthleteTariffSelection';
import { type ReactNode, useEffect, useState } from 'react';
import { Dialog, DialogContent } from '@mui/material';
import { AlertTriangle, BedDouble, ChevronDown, ClipboardCheck } from 'lucide-react';

import { DialogFooter, DialogHeader, InfoPanel, OpsButton, SectionHeader, StatusChip } from '../design-system';
import { competitionDisplayName } from '../services/competitionPresentation';
import { canApproveSingleRoomSelection } from '../services/importPreview';

export { buildOperationsTask, quotaViolationLabel } from '../services/importDecision';
export type { OperationsTask } from '../services/importDecision';
import { type OperationsTask, initialSingleRoomSelection } from '../services/importDecision';

function taskTitle(task: OperationsTask) {
  if (task.approval.type === 'PRESERVED_APPROVED_EXTRA') return task.approval.description;
  return task.singleRoomCandidates.length ? `${task.discipline} · ${task.gender}` : task.approval.description;
}

export function OperationsDecisionDialog({ canWrite=true, saveError, task, saving, onClose, onSave }: {
  canWrite?: boolean;
  saveError?: string;
  task: OperationsTask | null;
  saving: boolean;
  onClose: () => void;
  onSave: (payload: {decision:'APPROVED'|'NEW_LIST_ANNOUNCED'; comment:string; approvalType?:'NATION_APPROVED'|'ORGANIZER_APPROVED'; approvalMethod:'EMAIL'|'PHONE'; approvalBy:string; approvalDate:string; contactSubject?:string; costCoverage?:string; deadlineAt?:string; approvedPersonKeys?:string[];tariffEffect?:'NONE'|'SPECIAL_SELECTED';approvedExtent?:import('../types').QuotaExtent}) => void;
}) {
  const completed = task?.approval.decision === 'APPROVED';
  const athleteQuota=task?.approval.quotaDetails?.decisionKind==='ATHLETE_QUOTA';
  const [tariffEffect,setTariffEffect]=useState<'NONE'|'SPECIAL_SELECTED'>('NONE');
  const [extent,setExtent]=useState<import('../types').QuotaExtent>({total:0,M:0,F:0});
  const selectionLimit = completed ? task?.approval.approvedPersonKeys?.length ?? 0 : task?.excessCount ?? 0;
  const now = () => new Date().toISOString().slice(0,16);
  const [decision, setDecision] = useState<'nation' | 'newList'>('nation');
  const [organizerApproval,setOrganizerApproval]=useState(false);
  const [comment, setComment] = useState('');
  const [contact, setContact] = useState(''); const [method,setMethod]=useState<'EMAIL'|'PHONE'>('EMAIL');
  const [date,setDate]=useState(now); const [subject,setSubject]=useState(''); const [deadline,setDeadline]=useState('');
  const [costCoverage,setCostCoverage]=useState('');
  const [approvedPersonKeys,setApprovedPersonKeys]=useState<string[]>(()=>initialSingleRoomSelection(task));
  useEffect(() => { setTariffEffect(task?.approval.quotaDetails?.tariffEffect ?? 'NONE'); setExtent(task?.approval.decision==='APPROVED'?task.approval.quotaDetails?.approvedExtent ?? {total:0,M:0,F:0}:task?.approval.quotaDetails?.uncoveredExtent ?? {total:0,M:0,F:0}); setDecision(task?.approval.decision==='NEW_LIST_ANNOUNCED'?'newList':'nation'); setOrganizerApproval(task?.approval.approvalType==='ORGANIZER_APPROVED'); setComment(task?.approval.comment ?? ''); setContact(task?.approval.approvalBy??''); setMethod(task?.approval.approvalMethod??'EMAIL'); setDate(task?.approval.approvalDate?.slice(0,16)??now()); setSubject(task?.approval.contactSubject??''); setCostCoverage(task?.approval.costCoverage??''); setDeadline(task?.approval.deadlineAt?.slice(0,16)??''); setApprovedPersonKeys(initialSingleRoomSelection(task)); }, [task]);

  const invalidSingleSelection = decision === 'nation' && Boolean(task?.singleRoomCandidates.length)
    && !canApproveSingleRoomSelection(approvedPersonKeys, selectionLimit);
  const saveMessage = saveError ?? (invalidSingleSelection
    ? `Bitte mindestens eine und höchstens ${selectionLimit} berechtigte Person auswählen.` : undefined);

  return <Dialog open={Boolean(task)} onClose={saving ? undefined : onClose} fullWidth maxWidth="md" slotProps={{ paper: { sx: { maxHeight: 'calc(100dvh - 32px)', display: 'flex', overflow: 'hidden' } } }}>
    {task && <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-[var(--ops-surface)] text-[var(--ops-text)]">
      <DialogHeader title={taskTitle(task) || 'Entscheidung bearbeiten'} subtitle="Von oben nach unten bearbeiten · anschließend speichern" />
      <DialogContent dividers className="min-h-0 flex-1 space-y-4 overflow-y-auto">
        <section><SectionHeader title="Problem" subtitle="Das ist zu klären" />
          <div className="mt-2 rounded-lg border border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] p-3">
            <div className="flex gap-3"><AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--ops-warning)]"/><p className="text-lg font-extrabold">{taskTitle(task)}</p></div>
            <div className="mt-3 grid grid-cols-3 gap-3"><DecisionFact label="Nation" value={task.nation}/><DecisionFact label="Disziplin" value={competitionDisplayName(task.discipline) || '—'}/><DecisionFact label="Gender" value={task.gender}/></div>
          </div>
        </section>

        {athleteQuota&&<section><SectionHeader title="Athleten-/Disziplinquote" subtitle="Gesamt- und Geschlechtergrenzen getrennt genehmigen. Tarifwirkung ausdrücklich festlegen."/><div className="mt-3 grid gap-3 sm:grid-cols-3">{(['total','M','F'] as const).map(key=><Field key={key} label={`${key==='total'?'Gesamt':key==='M'?'Männer':'Frauen'} · ${completed?'genehmigt':'offen'} ${completed?(task.approval.quotaDetails?.approvedExtent?.[key] ?? 0):(task.approval.quotaDetails?.uncoveredExtent?.[key] ?? 0)}`}><input type="number" min={0} max={completed?(task.approval.quotaDetails?.approvedExtent?.[key] ?? 0):(task.approval.quotaDetails?.uncoveredExtent?.[key] ?? 0)} step={1} value={extent[key]} onChange={e=>setExtent({...extent,[key]:Number(e.target.value)})} className="field"/></Field>)}</div><AthleteTariffSelection extent={extent} candidates={task.approval.quotaDetails?.candidates ?? []} selected={approvedPersonKeys} effect={tariffEffect} onEffect={setTariffEffect} onSelected={setApprovedPersonKeys}/></section>}
        {task.quota && <section className="grid grid-cols-2 gap-3 rounded-lg border border-[var(--ops-border)] p-3">{[
          ['Athleten', task.approval.quotaDetails?.athletesEntered], ['Officials Basis', task.approval.quotaDetails?.officialsBasis ?? task.approval.quotaDetails?.officialQuota], ['Officials gemeldet', task.approval.quotaDetails?.officialsReported ?? task.approval.quotaDetails?.importedOfficials], ['EZ Anspruch', task.quota.allowed], ['EZ angefordert', task.approval.quotaDetails?.singleRoomsRequested ?? task.quota.current], ['Zusätzliche EZ', task.excessCount],
        ].map(([label,value]) => <DecisionFact key={String(label)} label={String(label)} value={String(value ?? '—')}/>)}</section>}
        <InfoPanel tone="info" title="Empfehlung"><strong>{task.recommendation}</strong><span className="mt-1 block text-sm">Folgen Sie dieser Aktion oder dokumentieren Sie unten eine abweichende Entscheidung.</span></InfoPanel>

        {!completed && <section><SectionHeader title="Entscheidung" subtitle="Wie soll mit der Quotenverletzung weitergearbeitet werden?"/><div className="mt-3 grid gap-2">
          {([['nation','Ausnahme durch Nation genehmigt'],['newList','Neue Meldeliste angekündigt']] as const).map(([value,label])=><label key={value} className={`rounded-lg border px-3 py-2.5 ${decision===value?'border-[var(--ops-tone-primary-border)] bg-[var(--ops-tone-primary-surface)]':'border-[var(--ops-border)]'}`}><input type="radio" className="mr-3" checked={decision===value} onChange={()=>setDecision(value)}/><strong>{label}</strong></label>)}
        </div><div className="mt-3 rounded-lg border border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] p-3"><label className="font-bold"><input type="checkbox" className="mr-3" checked={organizerApproval} onChange={e=>{setOrganizerApproval(e.target.checked);if(e.target.checked)setDecision('nation')}}/>Organisatorische Freigabe (keine Reaktion innerhalb der Frist)</label>{organizerApproval&&<div className="mt-3"><Field label="Frist gesetzt bis"><input type="datetime-local" value={deadline} onChange={e=>setDeadline(e.target.value)} className="field"/></Field><div className="mt-2"><InfoPanel tone="warning" title="Ausnahme">Diese Freigabe wird ausdrücklich als organisatorische Entscheidung protokolliert.</InfoPanel></div></div>}</div></section>}

        {task.singleRoomReviewPeople.length > 0 && decision === 'nation' && <section><SectionHeader title="Betroffene Personen" subtitle={`Bis zu ${selectionLimit} zusätzliche EZ auswählen. Teilentscheidungen sind möglich.`}/><div className="mt-2 grid gap-2">{task.singleRoomReviewPeople.map(person=>{const eligible=task.singleRoomCandidates.some(candidate=>candidate.personKey===person.personKey);return <div key={person.personKey} className="flex flex-wrap items-center gap-3 rounded-lg border border-[var(--ops-border)] px-3 py-2"><label className="flex min-w-0 flex-1 items-center gap-3">{eligible&&<input type="checkbox" checked={approvedPersonKeys.includes(person.personKey)} onChange={event=>setApprovedPersonKeys(current=>event.target.checked?[...current,person.personKey]:current.filter(key=>key!==person.personKey))}/>}<span><strong className="block">{person.name}</strong><span className="text-xs text-[var(--ops-text-muted)]">{person.function || 'Official'} · Einzelzimmer</span></span></label></div>})}</div><p className="mt-2 text-xs text-[var(--ops-text-muted)]">{approvedPersonKeys.length} von {selectionLimit} ausgewählt. Diese Auswahl bestimmt Anspruch und Mehrkosten unabhängig vom später zugewiesenen Zimmertyp.</p></section>}

        <section><SectionHeader title="Dokumentation" subtitle="Rücksprache und fachliche Notiz festhalten"/><div className="mt-2 grid gap-3 rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] p-3 sm:grid-cols-2">
          <Field label="Ansprechpartner / Verantwortlicher"><input value={contact} onChange={e=>setContact(e.target.value)} className="field"/></Field>
          <Field label="Kommunikationsweg"><select value={method} onChange={e=>setMethod(e.target.value as 'EMAIL'|'PHONE')} className="field"><option value="EMAIL">E-Mail</option><option value="PHONE">Telefon</option></select></Field>
          <Field label="Datum und Uhrzeit"><input type="datetime-local" value={date} onChange={e=>setDate(e.target.value)} className="field"/></Field>
          <Field label="E-Mail-Betreff (optional)"><input value={subject} onChange={e=>setSubject(e.target.value)} className="field"/></Field>
          <Field label="Kostenübernahme (optional)"><input value={costCoverage} onChange={e=>setCostCoverage(e.target.value)} className="field"/></Field>
          <label htmlFor="decision-comment" className="block text-sm font-bold sm:col-span-2">Dispositionsnotiz (optional)<textarea id="decision-comment" value={comment} onChange={event=>setComment(event.target.value)} rows={3} placeholder="Telefonnotiz, E-Mail oder ergänzende Information …" className="mt-1 w-full resize-y rounded-lg border border-[var(--ops-border)] bg-[var(--ops-background)] p-2.5 text-sm text-[var(--ops-text)] outline-none placeholder:text-[var(--ops-text-subtle)] focus:border-[var(--ops-primary)]" /></label>
        </div></section>
        <details className="group rounded-xl border border-[var(--ops-border)]">
          <summary className="flex cursor-pointer list-none items-center justify-between p-4 text-sm font-bold text-[var(--ops-text-muted)]">Technische Details <ChevronDown className="h-4 w-4 transition group-open:rotate-180"/></summary>
          <div className="grid gap-3 border-t border-[var(--ops-divider)] p-4 text-sm sm:grid-cols-2"><DecisionFact label="Entscheidungs-ID" value={task.approval.id}/><DecisionFact label="Session-ID" value={task.approval.sessionId}/><DecisionFact label="Regeltyp" value={task.approval.type}/><DecisionFact label="Version" value="Aktuelle Importversion"/></div>
        </details>
      </DialogContent>
      <DialogFooter>{saveMessage && <p role="status" className="text-sm text-[var(--ops-error)]">{saveMessage}</p>}<OpsButton type="button" onClick={onClose} disabled={saving}>Abbrechen</OpsButton><OpsButton type="button" disabled={!canWrite||saving||(athleteQuota&&decision==='nation'&&!tariffSelectionValid(extent,task.approval.quotaDetails?.candidates ?? [],approvedPersonKeys,tariffEffect))||(athleteQuota&&!completed&&decision==='nation'&&!Object.values(extent).some(v=>v>0))||!contact||!date||(organizerApproval&&!deadline)||invalidSingleSelection} onClick={()=>onSave({decision:decision==='newList'?'NEW_LIST_ANNOUNCED':'APPROVED',comment,approvalType:decision==='newList'?undefined:organizerApproval?'ORGANIZER_APPROVED':'NATION_APPROVED',approvalMethod:method,approvalBy:contact,approvalDate:new Date(date).toISOString(),contactSubject:subject||undefined,costCoverage:costCoverage||undefined,deadlineAt:deadline?new Date(deadline).toISOString():undefined,approvedPersonKeys:decision==='nation'?approvedPersonKeys:[],tariffEffect:athleteQuota?tariffEffect:undefined,approvedExtent:athleteQuota?extent:undefined})} className="border-[var(--ops-tone-primary-border)] bg-[var(--ops-tone-primary-surface)]">{saving?'Wird gespeichert …':'Dokumentation speichern'}</OpsButton></DialogFooter>
    </div>}
  </Dialog>;
}

function Field({label,children}:{label:string;children:ReactNode}) { return <label className="block text-sm font-bold">{label}<span className="mt-1 block [&_.field]:w-full [&_.field]:rounded-lg [&_.field]:border [&_.field]:border-[var(--ops-border)] [&_.field]:bg-[var(--ops-background)] [&_.field]:p-2.5 [&_.field]:text-[var(--ops-text)]">{children}</span></label>; }

function DecisionFact({label,value}:{label:string;value:string}) { return <div><div className="text-[11px] font-extrabold uppercase tracking-wide text-[var(--ops-text-subtle)]">{label}</div><div className="mt-1 text-sm font-bold">{value}</div></div>; }
export function OperationsTaskRow({ task, onOpen, primary = false }: { task: OperationsTask; onOpen: () => void; primary?: boolean }) {
  const done = task.approval.decision !== 'PENDING';
  const singleRoom = /single|einzel|\bsr\b/i.test(`${task.approval.type} ${task.approval.description}`);
  const preservedPeople = task.approval.type === 'PRESERVED_APPROVED_EXTRA'
    ? task.singleRoomCandidates.filter(person => task.approval.approvedPersonKeys?.includes(person.personKey))
    : [];
  return <button type="button" onClick={onOpen} className={`w-full rounded-lg border p-3 text-left transition hover:border-[var(--ops-border-strong)] hover:bg-[var(--ops-surface-overlay)] ${done?'border-[var(--ops-border)] bg-[var(--ops-surface)] opacity-80':'border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)]'} ${primary?'ring-1 ring-[var(--ops-warning)]':''}`}>
    <span className="flex items-start justify-between gap-3"><span className="flex items-center gap-2">{singleRoom?<BedDouble className="h-5 w-5 text-orange-400"/>:<ClipboardCheck className="h-5 w-5 text-yellow-400"/>}<strong>{taskTitle(task)}</strong></span><StatusChip tone={done?'success':'warning'}>{done?'Erledigt':'Offen'}</StatusChip></span>
    <span className="mt-3 block text-sm font-semibold">{task.nation}</span>
    <span className="block text-sm text-[var(--ops-text-muted)]">{competitionDisplayName(task.discipline) || '—'} {task.gender !== '—' ? `· ${task.gender}` : ''}</span>
    {preservedPeople.map(person => <span key={person.personKey} className="mt-1 block text-sm font-bold text-[var(--ops-success)]">{person.name} · Mehrpreis genehmigt</span>)}
    <span className="mt-2 flex items-center justify-between border-t border-[var(--ops-divider)] pt-2"><span><span className="block text-[10px] font-bold uppercase text-[var(--ops-text-subtle)]">Empfehlung</span><strong className="text-sm">{task.recommendation}</strong></span><span className="shrink-0 rounded-lg bg-[var(--ops-primary)] px-3 py-2 text-xs font-extrabold text-white">{done?'Entscheidung anzeigen / ändern':primary?'Jetzt bearbeiten':'Bearbeiten'}</span></span>
  </button>;
}
