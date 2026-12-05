import {useMemo} from 'react';
import {FisDeviationBadge,fisDeviationLabel} from './AccommodationRequirementField';
import {requirementLabel} from '../services/accommodationRequirement';
import type {FisImportPreview,FisImportPreviewPerson} from '../types';
import type {ImportSession} from '../data/importSessions';
import {familyLabel,findingFamilies,findingNextStep,findingField,findingSummary,sourceComparison,type ImportFinding} from '../services/importFindings';
import {OpsButton} from '../design-system';
import {sharedConflictEvidence} from '../services/importConfirmation';

export function FindingEvidence({finding,preview,session}:{finding:ImportFinding;preview:FisImportPreview;session?:ImportSession}){
 const comparison=sourceComparison(finding,preview,session);
 const sharedEvidence=finding.code==='IMPORT_SHARED_PERSON_CONFLICT'?sharedConflictEvidence(finding.details):[];
 if(sharedEvidence.length)return <div className="space-y-1 text-sm">{sharedEvidence.map((line,i)=><p key={i}>{line}</p>)}</div>;
 return <div className="space-y-2 text-sm">
  {comparison.length>0&&<div className="grid gap-2 sm:grid-cols-2">{comparison.map((s,i)=><div key={i} className="min-w-0 rounded border border-[var(--ops-border)] p-2 [overflow-wrap:anywhere]">
   <strong>{s.family}</strong><p>{s.requirement}</p><p>{s.arrival} – {s.departure}</p><p className="text-xs text-[var(--ops-text-muted)]">Quellzeile {s.row??'—'}</p>
  </div>)}</div>}
  {finding.code==='IMPORT_SHARED_STAY_SECTIONS'&&<p>Das bestehende personenbezogene Bedarfsmodell hat nur ein Aufenthaltsfenster. Getrennte Abschnitte müssen geklärt werden; die Lücke wird nicht automatisch als Aufenthalt übernommen.</p>}
  <p><strong>Nächster Schritt:</strong> {findingNextStep(finding)}</p>
 </div>;
}

export function ImportClarifications({familyScoped=false,visiblePeople,preview,session,findings,canWrite,onPerson,onPeople,onDecision,onQuestion,onExistingQuestion}:{
 familyScoped?:boolean;visiblePeople?:ReadonlySet<FisImportPreviewPerson>;preview:FisImportPreview;session:ImportSession;findings:ImportFinding[];canWrite:boolean;
 onPerson:(key:string)=>void;onPeople:(keys:string[])=>void;onDecision:(id:string)=>void;
 onQuestion:(keys:string[])=>void;onExistingQuestion:(id:string)=>void;
}){
 const deviations=useMemo(()=>Array.from(visiblePeople??preview.people, person=>({
   person, requirement:Boolean(fisDeviationLabel(person,'requirement')), rate:Boolean(fisDeviationLabel(person,'rate')),
 })).filter(({requirement,rate})=>requirement||rate),[preview.people,visiblePeople]);
 const byKey = useMemo(() => new Map(preview.people.map(person => [person.matchKey, person])), [preview.people]);
 const personErrors = useMemo(() => {
  const byPerson = new Map<string, ImportFinding[]>();
  for (const finding of findings) {
   if (finding.kind !== 'error') continue;
   for (const key of finding.personKeys) {
    const rows = byPerson.get(key) ?? [];
    rows.push(finding);
    byPerson.set(key, rows);
   }
  }
  return [...byPerson].map(([key, errors]) => ({key, errors, person: byKey.get(key)}));
 }, [findings, byKey]);
 const pending=session.approvals.filter(a=>a.decision==='PENDING');
 const questions=session.nationClarifications?.items.filter(i=>i.state==='OPEN')??[];
 const groups=[['Importfehler',findings.filter(i=>i.kind==='error')],['Klärungsbedarf',findings.filter(i=>i.kind==='clarification')],['Informative Hinweise',findings.filter(i=>i.kind==='info')]] as const;
 return <div role="region" aria-label="Klärungsübersicht" className="space-y-3">
  {familyScoped && <p className="text-xs text-[var(--ops-text-muted)]">Befunde der gewählten Sportfamilie · Entscheidungen und Rückfragen der gesamten Nation</p>}
  {!groups[0][1].length&&!groups[1][1].length&&!pending.length&&!questions.length&&<p className="text-sm text-[var(--ops-success)]">Keine offenen Befunde {familyScoped?'in dieser Ansicht.':'in diesem Prüfstand.'}</p>}
  {groups.filter(([,items])=>items.length).map(([title,items])=><details key={title} open={title!=='Informative Hinweise'} className="border-t border-[var(--ops-divider)] pt-2">
   <summary className="cursor-pointer font-bold">{title} ({items.length})</summary>
   <div className="mt-2 space-y-2">
    {title==='Importfehler'&&personErrors.map(({key,errors,person})=>person&&<div key={key} className="border-b border-[var(--ops-divider)] py-2 text-sm">
      <button type="button" className="ops-import-action" onClick={()=>onPerson(key)}>
        <strong>{person.firstname} {person.lastname}</strong>
        <span className="block text-sm">{[...new Set(errors.map(findingField))].join(', ')} · <span className="text-[var(--ops-error)]">Blockierend</span> · {canWrite?'Bearbeiten':'Ansehen'}</span>
      </button>
      <details className="mt-1"><summary className="cursor-pointer text-xs">Befunde und Quellen</summary>
        {errors.map(finding=><div key={finding.id} data-finding-kind={finding.kind} data-finding-code={finding.code} className="mt-2 text-sm"><p>{finding.message}</p><p className="text-xs text-[var(--ops-text-muted)]">{finding.code}</p><FindingEvidence finding={finding} preview={preview} session={session}/></div>)}
        <OpsButton disabled={!canWrite} onClick={()=>onQuestion([key])}>Rückfrage dokumentieren</OpsButton>
      </details>
    </div>)}
    {items.filter(f=>f.kind!=='error'||!f.personKeys.some(key=>byKey.has(key))).map(f=><details key={f.id} data-finding-code={f.code} data-finding-kind={f.kind} className="border-b border-[var(--ops-divider)] text-sm [overflow-wrap:anywhere]">
    <summary><span><strong>{f.personKeys.length ? f.personKeys.map(key=>{const p=byKey.get(key);return p?`${p.firstname} ${p.lastname}`:'';}).filter(Boolean).join(', ') || 'Nationsmeldung' : 'Nationsmeldung / Quelldaten'}</strong>
      <span className="block text-sm font-normal">{findingSummary(f)} · {f.kind==='error'?'Blockierend':f.kind==='clarification'?'Klären':'Informativ'} · Details</span></span></summary>
    <div className="space-y-2 px-3 pb-3">
     <p>{f.message}</p>
     {f.personKeys.map(key=>{const p=byKey.get(key);return p?<button key={key} type="button" className="ops-import-link mr-2" onClick={()=>onPerson(key)}>{p.firstname} {p.lastname} · Öffnen</button>:null;})}
     <p className="text-xs text-[var(--ops-text-muted)]">{findingFamilies(f,preview,session).join(' / ')||f.source||'Aktueller Prüfstand'}{f.row?` · Zeile ${f.row}`:''} · {f.code}</p>
     <FindingEvidence finding={f} preview={preview} session={session}/>
     <div className="flex flex-wrap gap-2">{f.personKeys.length>0&&<OpsButton onClick={()=>onPeople(f.personKeys)}>Betroffene Personen ({f.personKeys.length})</OpsButton>}{f.kind!=='info'&&<OpsButton disabled={!canWrite} onClick={()=>onQuestion(f.personKeys)}>Rückfrage dokumentieren</OpsButton>}</div>
    </div>
   </details>)}</div>
  </details>)}
  {pending.map(a=>{const keys=(a.quotaDetails?.candidates??a.quotaDetails?.singleRoomCandidates??[]).map(p=>p.personKey);return <div key={a.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ops-divider)] py-2 text-sm"><span><strong>Entscheidung offen</strong> · {a.description}{a.quotaDetails?.family?` · ${familyLabel(a.quotaDetails.family)}`:''}</span><div className="flex flex-wrap gap-2">{keys.length>0&&<OpsButton onClick={()=>onPeople(keys)}>Betroffene Personen ({keys.length})</OpsButton>}<OpsButton onClick={()=>onDecision(a.id)}>Entscheidung {canWrite?'bearbeiten':'ansehen'}</OpsButton></div></div>;})}
  {questions.map(q=><div key={q.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ops-divider)] py-2 text-sm"><span>{q.required&&q.relevant!==false?'Vor Freigabe klären':'Rückfrage offen'} · {q.subject.label}</span><OpsButton onClick={()=>onExistingQuestion(q.id)}>Rückfrage ansehen</OpsButton></div>)}
  {deviations.length > 0 && <details>
    <summary className="cursor-pointer text-sm font-bold">Dokumentierte Abweichungen ({deviations.length} Personen)</summary>
    <ul className="mt-2 space-y-1 text-sm">{deviations.map(({person,requirement,rate})=><li key={person.matchKey} className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <button type="button" className="font-bold text-[var(--ops-primary)] underline" onClick={()=>onPerson(person.matchKey)}>{person.firstname} {person.lastname}</button>
      {requirement && <span className="inline-flex items-center gap-1.5">{requirementLabel(person.accommodationRequirement)}<FisDeviationBadge person={person} field="requirement"/></span>}
      {rate && <span className="inline-flex items-center gap-1.5">Sondertarif<FisDeviationBadge person={person} field="rate"/></span>}
    </li>)}</ul>
  </details>}

 </div>;
}
