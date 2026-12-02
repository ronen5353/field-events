import { EventSummary, RealtimeMessage, eventIdOf, label } from './models';

const summary: EventSummary = {
  id: 'e-1', title: 'Leak', source_id: 's', location: null, priority: 'high', status: 'new', assigned_technician_id: null,
};

describe('eventIdOf', () => {
  it.each([
    ['event.created'], ['event.updated'], ['event.assigned'], ['event.unassigned'], ['event.pool_changed'],
  ] as const)('reads the id of %s from the summary', (type) => {
    expect(eventIdOf({ type, data: summary } as RealtimeMessage)).toBe('e-1');
  });

  it('reads the nested event id of notes and assignment requests', () => {
    const note: RealtimeMessage = { type: 'event.note_added', data: { event: summary, note: { id: 1, author_id: 2, body: 'x' } } };
    const req: RealtimeMessage = { type: 'event.assignment_requested', data: { event: summary, technician_id: 2, technician_name: 'T' } };
    expect(eventIdOf(note)).toBe('e-1');
    expect(eventIdOf(req)).toBe('e-1');
  });

  it('returns null for messages not about an event', () => {
    expect(eventIdOf({ type: 'technician.presence', data: { technician_id: 1, online: true } })).toBeNull();
    expect(eventIdOf({ type: 'connected', data: { user_id: 1 } })).toBeNull();
  });
});

describe('label', () => {
  it('turns snake_case values into words', () => {
    expect(label('waiting_for_info')).toBe('waiting for info');
    expect(label('new')).toBe('new');
  });
});
