import {Box, Button, Typography} from '@mui/material';
import type {FisAccommodationRequest, OperativeStaySegment} from '../types';

export function fisAccommodationRequirement(request: FisAccommodationRequest) {
  const type = request.roomType?.trim().toLowerCase();
  if (type === 'no room') return 'NO_ROOM';
  if (type && /^(single|double|double shared|double alone|double single|apartment|appartment|ez|dz|ez \/ du|dz \/ du)$/.test(type))
    return 'REQUIRED';
  return undefined;
}

type OperativeWish = {
  accommodationRequirement?: string | null;
  roomType?: string | null;
  sharedWithName?: string | null;
  arrivalDate?: string | null;
  departureDate?: string | null;
  operativeStaySegments?: OperativeStaySegment[];
};

export function matchesOperativeWish(request: FisAccommodationRequest, operative?: OperativeWish | null) {
  const normalize = (value?: string | null) => (value ?? '').trim().toLocaleLowerCase('de');
  const need = fisAccommodationRequirement(request);
  if (operative?.operativeStaySegments?.length) return request.matchesDecision === true;
  return Boolean(operative && need && need === (operative.accommodationRequirement ?? 'REQUIRED')
    && request.matchesDecision !== false
    && (need === 'NO_ROOM' || (normalize(request.roomType) === normalize(operative.roomType)
      && normalize(request.partner) === normalize(operative.sharedWithName)))
    && (request.arrivalDate ?? '').slice(0, 10) === (operative.arrivalDate ?? '').slice(0, 10)
    && (request.departureDate ?? '').slice(0, 10) === (operative.departureDate ?? '').slice(0, 10));
}

export function FisAccommodationRequests({requests, operative, confirmationRequired, actionLabel, selected, onSelect, disabled}: {
  requests?: FisAccommodationRequest[];
  operative?: OperativeWish | null;
  confirmationRequired?: boolean;
  actionLabel: string;
  selected?: number;
  onSelect?: (request: FisAccommodationRequest, index: number) => void;
  disabled?: (request: FisAccommodationRequest) => boolean;
}) {
  if (!requests?.length) return null;
  const date = (value?: string | null) => value ? value.slice(0, 10).split('-').reverse().join('.') : '—';
  const compact = !confirmationRequired && selected === undefined && requests.every(request => matchesOperativeWish(request, operative));
  const sources =
    <Box sx={{display: 'grid', gridTemplateColumns: {xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))'}, gap: 1.5, mt: 1}}>
      {requests.map((request, index) => {
        const need = fisAccommodationRequirement(request);
        const active = selected === index;
        return <Box key={index} sx={{border: compact ? 0 : 1, borderColor: active ? 'primary.main' : 'divider', borderRadius: 1, p: compact ? 0 : 1.5}}>
          <Typography variant="subtitle2">{request.family === 'Freestyle' ? 'Freestyle / Freeski' : request.family || 'Meldung'}</Typography>
          <Typography variant="body2">{need === 'NO_ROOM' ? 'Kein Zimmer' : need === 'REQUIRED' ? 'Unterkunft benötigt' : 'Unterkunftsbedarf nicht angegeben'}</Typography>
          {need !== 'NO_ROOM' && request.roomType && <Typography variant="body2">{request.roomType}</Typography>}
          {request.partner && <Typography variant="body2">Zimmerpartnerwunsch · {request.partner}</Typography>}
          <Typography variant="body2" color="text.secondary">{date(request.arrivalDate)} – {date(request.departureDate)}</Typography>
          {request.matchesDecision !== undefined && <Typography variant="caption" color={request.matchesDecision ? 'text.secondary' : 'warning.main'} display="block">
            {request.matchesDecision ? 'Entspricht der gespeicherten Entscheidung' : 'Weicht von der gespeicherten Entscheidung ab'}
          </Typography>}
          <details>
            <Typography component="summary" variant="caption">Quelle</Typography>
            <Typography variant="caption" display="block">
              Version {request.version}, Entry List Zeile {request.entryRow ?? '—'}
              {request.roomRows.length > 0 && ` · Room List Zeile ${request.roomRows.join(', ')}`}
            </Typography>
          </details>
          {!compact && onSelect && <Button variant={active ? 'contained' : 'outlined'} size="small" sx={{mt: 1}}
            aria-pressed={selected === undefined && actionLabel === 'Zimmerwunsch übernehmen' ? undefined : active}
            disabled={disabled?.(request)} onClick={() => onSelect(request, index)}>{active ? 'Vorschlag ausgewählt' : actionLabel}</Button>}
        </Box>;
      })}
    </Box>;
  return <Box sx={{mb: 2}}>
    {compact ? <details>
      <Typography component="summary" variant="body2">FIS-Unterkunftsmeldungen</Typography>
      {sources}
    </details> : <>
      <Typography variant="subtitle2">FIS-Unterkunftsmeldungen</Typography>
      {sources}
    </>}
  </Box>;
}
