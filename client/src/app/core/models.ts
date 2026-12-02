// Mirrors the server's API schemas (server/app/api/schemas.py).

export type Role = 'dispatcher' | 'technician';
export type EventStatus = 'new' | 'assigned' | 'in_progress' | 'waiting_for_info' | 'resolved' | 'closed' | 'cancelled';
export type EventAction =
  | 'assign' | 'transfer' | 'start' | 'request_info' | 'resume' | 'resolve' | 'reopen' | 'close' | 'cancel';
export type Priority = 'low' | 'normal' | 'high' | 'critical';

export const PRIORITIES: Priority[] = ['low', 'normal', 'high', 'critical'];
export const ACTIONS_NEEDING_TECHNICIAN: EventAction[] = ['assign', 'transfer'];

export interface User {
  id: number;
  username: string;
  display_name: string;
  role: Role;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface FieldEvent {
  id: string;
  title: string;
  description: string;
  location: string | null;
  source_id: string;
  external_id: string | null;
  priority: Priority;
  status: EventStatus;
  assigned_technician_id: number | null;
  occurred_at: string;
  received_at: string;
  updated_at: string;
  version: number;
  allowed_actions: EventAction[];
}

export interface HistoryEntry {
  action: EventAction | 'create';
  from_status: EventStatus | null;
  to_status: EventStatus;
  changed_by: number | null;
  changed_by_name: string | null;
  changed_at: string;
  technician_id: number | null;
  technician_name: string | null;
  reason: string | null;
}

export interface Note {
  id: number;
  author_id: number;
  author_name: string | null;
  body: string;
  created_at: string;
}

export interface AssignmentRequest {
  id: number;
  event_id: string;
  technician_id: number;
  technician_name: string | null;
  status: 'pending' | 'approved' | 'rejected';
  created_at: string;
}

export interface Technician {
  id: number;
  username: string;
  display_name: string;
  online: boolean;
  active_event_count: number;
}

type EventMessageType = 'event.created' | 'event.updated' | 'event.assigned' | 'event.unassigned' | 'event.pool_changed';
// One union member per type (not one member with a union of types) so `m.type === ...` narrows correctly.
type EventMessage = { [K in EventMessageType]: { type: K; data: EventSummary } }[EventMessageType];

/** Messages pushed by the server over the WebSocket. */
export type RealtimeMessage =
  | { type: 'connected'; data: { user_id: number } }
  | EventMessage
  | { type: 'event.note_added'; data: { event: EventSummary; note: { id: number; author_id: number; body: string } } }
  | { type: 'event.assignment_requested'; data: { event: EventSummary; technician_id: number; technician_name: string } }
  | { type: 'technician.presence'; data: { technician_id: number; online: boolean } }
  | { type: 'pong'; data?: unknown };

/** The event a message is about, if any. */
export function eventIdOf(m: RealtimeMessage): string | null {
  switch (m.type) {
    case 'event.created':
    case 'event.updated':
    case 'event.assigned':
    case 'event.unassigned':
    case 'event.pool_changed':
      return m.data.id;
    case 'event.note_added':
    case 'event.assignment_requested':
      return m.data.event.id;
    default:
      return null;
  }
}

export interface EventSummary {
  id: string;
  title: string;
  source_id: string;
  location: string | null;
  priority: Priority;
  status: EventStatus;
  assigned_technician_id: number | null;
}

export function label(value: string): string {
  return value.replace(/_/g, ' ');
}
