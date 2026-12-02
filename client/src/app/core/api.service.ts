import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { API_URL } from './config';
import { AssignmentRequest, EventAction, FieldEvent, HistoryEntry, Note, Priority, Technician } from './models';

/** Thin typed wrapper over the REST API. All authorization happens server side. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly base = `${API_URL}/api`;

  listEvents(includeClosed = false): Promise<FieldEvent[]> {
    return firstValueFrom(this.http.get<FieldEvent[]>(`${this.base}/events`, { params: { include_closed: includeClosed } }));
  }

  getEvent(id: string): Promise<FieldEvent> {
    return firstValueFrom(this.http.get<FieldEvent>(`${this.base}/events/${id}`));
  }

  getHistory(id: string): Promise<HistoryEntry[]> {
    return firstValueFrom(this.http.get<HistoryEntry[]>(`${this.base}/events/${id}/history`));
  }

  performAction(id: string, action: EventAction, technicianId?: number | null, reason?: string): Promise<FieldEvent> {
    return firstValueFrom(
      this.http.post<FieldEvent>(`${this.base}/events/${id}/actions`, {
        action,
        technician_id: technicianId ?? null,
        reason: reason || null,
      }),
    );
  }

  setPriority(id: string, priority: Priority): Promise<FieldEvent> {
    return firstValueFrom(this.http.put<FieldEvent>(`${this.base}/events/${id}/priority`, { priority }));
  }

  listNotes(id: string): Promise<Note[]> {
    return firstValueFrom(this.http.get<Note[]>(`${this.base}/events/${id}/notes`));
  }

  addNote(id: string, body: string): Promise<Note> {
    return firstValueFrom(this.http.post<Note>(`${this.base}/events/${id}/notes`, { body }));
  }

  listAvailable(): Promise<FieldEvent[]> {
    return firstValueFrom(this.http.get<FieldEvent[]>(`${this.base}/events/available`));
  }

  requestAssignment(id: string): Promise<AssignmentRequest> {
    return firstValueFrom(this.http.post<AssignmentRequest>(`${this.base}/events/${id}/assignment-requests`, {}));
  }

  listAssignmentRequests(id: string): Promise<AssignmentRequest[]> {
    return firstValueFrom(this.http.get<AssignmentRequest[]>(`${this.base}/events/${id}/assignment-requests`));
  }

  listTechnicians(): Promise<Technician[]> {
    return firstValueFrom(this.http.get<Technician[]>(`${this.base}/technicians`));
  }

  vapidPublicKey(): Promise<string> {
    return firstValueFrom(this.http.get<{ public_key: string }>(`${this.base}/push/vapid-public-key`)).then(
      (r) => r.public_key,
    );
  }

  savePushSubscription(sub: PushSubscriptionJSON): Promise<void> {
    return firstValueFrom(this.http.post<void>(`${this.base}/push/subscriptions`, sub));
  }

  deletePushSubscription(endpoint: string): Promise<void> {
    return firstValueFrom(this.http.post<void>(`${this.base}/push/subscriptions/delete`, { endpoint }));
  }
}
