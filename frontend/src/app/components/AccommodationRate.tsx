import { MenuItem, TextField } from '@mui/material';
import type { AccommodationRateCategory, AccommodationRateFields } from '../types';
import { StatusChip } from '../design-system';
import { FisDeviationBadge } from './AccommodationRequirementField';
export const accommodationRateHelp = 'Sondertarif = abweichende Unterkunftspreisregel, unabhängig von EZ/DZ und EZ-Genehmigung.';
export function AccommodationRateChip({category, decision}:{category?:AccommodationRateCategory;decision?:AccommodationRateFields;error?:string}) {
  if (category !== 'SPECIAL') return null;
  return <span className="inline-flex items-center gap-1.5"><StatusChip tone="info">Sondertarif</StatusChip>
    {decision && <FisDeviationBadge person={decision} field="rate"/>}
  </span>;
}
export function AccommodationRateField({value,onChange,disabled=false,compact=false,dense=false,label='Unterkunftstarif',decision,error}:{value?:AccommodationRateCategory;onChange:(value:AccommodationRateCategory)=>void;disabled?:boolean;compact?:boolean;dense?:boolean;label?:string;decision?:AccommodationRateFields;error?:string}) {
  return <div className="flex items-center gap-1.5"><TextField select size="small" fullWidth error={Boolean(error)} label={compact?'Unterkunftstarif':label} slotProps={{inputLabel:{shrink:true},select:{notched:true,inputProps:{"aria-label":label}}}} value={value || 'STANDARD'} disabled={disabled} onChange={e=>onChange(e.target.value as AccommodationRateCategory)} helperText={error || (compact ? undefined : accommodationRateHelp)} title={accommodationRateHelp} sx={{minWidth:dense?130:150,'& .MuiSelect-nativeInput':{display:'none'},...(dense?{'& .MuiInputBase-root':{minHeight:32,fontSize:12},'& .MuiSelect-select':{py:0.75},'& .MuiInputLabel-root':{fontSize:12}}:{})}}>
    <MenuItem value="STANDARD">Standard</MenuItem><MenuItem value="SPECIAL">Sondertarif</MenuItem>
  </TextField>{decision && value === decision.accommodationRateCategory && <FisDeviationBadge person={decision} field="rate"/>}</div>;
}
