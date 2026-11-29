import {Box, Button, Typography} from '@mui/material';
import type {FisAccommodationRequest} from '../types';

export function fisAccommodationRequirement(request: FisAccommodationRequest) {
  const type = request.roomType?.trim().toLowerCase();
  if (type === 'no room') return 'NO_ROOM';
  if (type && /^(single|double|double shared|double single|apartment|appartment|ez|dz|ez \/ du|dz \/ du)$/.test(type))
    return 'REQUIRED';
  return undefined;
}

export function FisAccommodationRequests({requests, actionLabel, selected, onSelect, disabled}: {
  requests?: FisAccommodationRequest[];
  actionLabel: string;
  selected?: number;
  onSelect?: (request: FisAccommodationRequest, index: number) => void;
  disabled?: (request: FisAccommodationRequest) => boolean;
}) {
  if (!requests?.length) return null;
  const date = (value?: string | null) => value ? value.slice(0, 10).split('-').reverse().join('.') : '—';
  return <Box sx={{mb: 2}}>
    <Typography variant="subtitle2">FIS-Unterkunftsmeldungen</Typography>
    <Box sx={{display: 'grid', gridTemplateColumns: {xs: '1fr', sm: 'repeat(2, minmax(0, 1fr))'}, gap: 1.5, mt: 1}}>
      {requests.map((request, index) => {
        const need = fisAccommodationRequirement(request);
        const active = selected === index;
        return <Box key={index} sx={{border: 1, borderColor: active ? 'primary.main' : 'divider', borderRadius: 1, p: 1.5}}>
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
          {onSelect && <Button variant={active ? 'contained' : 'outlined'} size="small" sx={{mt: 1}}
            aria-pressed={selected === undefined && actionLabel === 'Zimmerwunsch übernehmen' ? undefined : active}
            disabled={disabled?.(request)} onClick={() => onSelect(request, index)}>{active ? 'Vorschlag ausgewählt' : actionLabel}</Button>}
        </Box>;
      })}
    </Box>
  </Box>;
}
