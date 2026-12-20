import { Button, Checkbox, FormControlLabel, MenuItem, TextField, Tooltip } from '@mui/material';
import { GitCompareArrows } from 'lucide-react';
import type { AccommodationRateFields, AccommodationRequirement, AccommodationRequirementFields, OperativeAccommodationField, OperativeAccommodationDeviations } from '../types';
import { requirementLabel, requirementSourceLabel, requiresAccommodation } from '../services/accommodationRequirement';
export function AccommodationRequirementField({person,onChange,onRelease,disabled=false,label='Unterkunftsbedarf',compact=false,allowNoDispo=false,sourceRoomType,onToggleNoDispo,pending,hiddenProvenance=false,error=false,unresolvedOnlyNoDispo=false}:{person:AccommodationRequirementFields;onChange:(value:AccommodationRequirement)=>void;onRelease?:()=>void;disabled?:boolean;label?:string;compact?:boolean;allowNoDispo?:boolean;sourceRoomType?:string;onToggleNoDispo?:(checked:boolean)=>void;pending?:{value:AccommodationRequirement|null};hiddenProvenance?:boolean;error?:boolean;unresolvedOnlyNoDispo?:boolean}) {
  const excluded = person.accommodationRequirement === 'NO_DISPO';
  const unresolved = person.accommodationRequirement === 'UNRESOLVED';
  return <div className="space-y-1">
    {onToggleNoDispo && <FormControlLabel sx={{ display: 'flex', width: 'fit-content', ml: 0, mr: 0, mb: 1 }} label={<span className="text-xs">Nicht disponieren</span>}
      control={<Checkbox size="small" sx={{ p: 0.5 }} checked={pending?.value ? pending.value==='NO_DISPO' : excluded} disabled={disabled || unresolved}
        inputProps={{ 'aria-label': `Nicht disponieren · ${label}` }} onChange={event=>onToggleNoDispo(event.target.checked)} />} />}
    {pending && <span role="status" className="block text-xs text-[var(--ops-text-muted)]">Bedarf wird gespeichert …</span>}
    <TextField title={!requiresAccommodation(person)?'Erzeugt keinen offenen Unterkunftsbedarf.':undefined} error={error} select fullWidth size="small" label={compact?'Unterkunftsbedarf':label} slotProps={{inputLabel:{shrink:true},select:{notched:true,inputProps:{'aria-label':label}}}} sx={{'& .MuiSelect-nativeInput':{display:'none'},...(compact?{'& .MuiInputBase-root':{minHeight:32,fontSize:12},'& .MuiSelect-select':{py:0.75},'& .MuiInputLabel-root':{fontSize:12}}:{})}} value={person.accommodationRequirement||'REQUIRED'} disabled={disabled || Boolean(onToggleNoDispo && (excluded || unresolved))} onChange={e=>onChange(e.target.value as AccommodationRequirement)}>
    {person.accommodationRequirement === 'UNRESOLVED' && <MenuItem value="UNRESOLVED" disabled>Unterkunftsbedarf offen</MenuItem>}
    <MenuItem value="REQUIRED" disabled={unresolvedOnlyNoDispo}>Unterkunft benötigt</MenuItem><MenuItem value="NO_ROOM" disabled={unresolvedOnlyNoDispo}>Kein Zimmer benötigt</MenuItem>
    {(allowNoDispo || person.accommodationRequirement==='NO_DISPO') && <MenuItem value="NO_DISPO">{onToggleNoDispo ? 'Nicht disponieren' : 'Nicht einplanen'}</MenuItem>}
  </TextField>{!hiddenProvenance && <div className={`${compact?"flex min-w-0 items-center gap-1":"flex flex-wrap items-center gap-2"} text-[10px] text-[var(--ops-text-muted)]`}><span className="min-w-0 flex-1 truncate" title={sourceRoomType?`Quelle: ${sourceRoomType} · ${requirementSourceLabel(person.accommodationRequirementSource)}`:undefined}>{compact ? requirementSourceLabel(person.accommodationRequirementSource) : `Herkunft: ${requirementSourceLabel(person.accommodationRequirementSource)}`}{sourceRoomType ? ` · ${compact?"":"Quelle: "}${sourceRoomType}` : ""}</span>
    {(!onToggleNoDispo || (!excluded && person.accommodationRequirementSource==='MANUAL')) && (person.accommodationRequirementSource==='MANUAL' ? onRelease && <Button size="small" sx={{fontSize:compact?9:10,minWidth:0,px:compact?0:0.5,py:0,minHeight:20,flexShrink:0,textTransform:"none"}} disabled={disabled} onClick={onRelease}>Quellwert übernehmen</Button> : person.accommodationRequirement !== 'UNRESOLVED' && <Button size="small" sx={{fontSize:compact?9:10,minWidth:0,px:compact?0:0.5,py:0,minHeight:20,flexShrink:0,textTransform:"none"}} disabled={disabled} onClick={()=>onChange(person.accommodationRequirement||'REQUIRED')}>Manuell festlegen</Button>)}
  </div>}
    {onToggleNoDispo && !compact && !excluded && !unresolved && person.accommodationRequirementSource !== 'MANUAL' &&
      <Button size="small" variant="outlined" disabled={disabled}
        onClick={()=>onChange(person.accommodationRequirement || 'REQUIRED')} title="Speichert den Bedarf als manuelle Entscheidung für spätere Reimporte.">Bedarf manuell festlegen</Button>}
{!hiddenProvenance && !compact && !requiresAccommodation(person) && <p className="text-[10px] leading-tight text-[var(--ops-text-muted)]">Erzeugt keinen offenen Unterkunftsbedarf.</p>}</div>;
}

type DeviationPerson = AccommodationRequirementFields & AccommodationRateFields & {operativeAccommodationDeviations?: OperativeAccommodationDeviations};
type DeviationField = 'requirement' | 'rate' | OperativeAccommodationField;

export function fisDeviationLabel(person: DeviationPerson, field: DeviationField): string | undefined {
  if (field === 'rate') {
    if (person.accommodationRateCategory !== 'SPECIAL') return;
    const decision = person.accommodationRateSource === 'MANUAL' ? 'Manuell festgelegt'
      : person.accommodationRateSource === 'APPROVAL' ? 'Genehmigter Tarif' : undefined;
    return decision && `Systemstandard: Regulärer Tarif · Operativ: Sondertarif · ${decision}`;
  }
  if (field !== 'requirement') {
    const deviation = person.operativeAccommodationDeviations?.[field];
    return deviation && `FIS: ${deviation.source || 'Keine Angabe'} · ${deviation.reviewRequired ? 'Geänderte Quelle prüfen' : 'Operative Abweichung'}`;
  }
  const reason = person.fisAccommodationDeviationReasons?.find(value => value === 'Unterkunftsbedarf' || value === 'No Dispo');
  if (!person.hasFisAccommodationDeviation || !reason || person.accommodationRequirement === 'UNRESOLVED') return;
  const sources = person.fisAccommodationRequirementSources?.map(requirementLabel).join(' / ');
  return sources ? `FIS: ${sources} · Operativ: ${requirementLabel(person.accommodationRequirement)}`
    : `Abweichung zur FIS-Meldung · ${reason}`;
}

export function FisDeviationBadge({person, field}: {person: DeviationPerson; field: DeviationField}) {
  const label = fisDeviationLabel(person, field);
  if (!label) return null;
  return <Tooltip title={label} enterTouchDelay={0} leaveTouchDelay={2500}>
    <span role="img" tabIndex={0} aria-label={label} onClick={event => event.stopPropagation()}
      onKeyDown={event => event.stopPropagation()}
      className="inline-flex shrink-0 align-middle text-[var(--ops-warning)] focus-visible:outline focus-visible:outline-2">
      <GitCompareArrows size={14} aria-hidden="true"/>
    </span>
  </Tooltip>;
}
