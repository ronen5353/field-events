import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import {
  ACTIONS_NEEDING_TECHNICIAN, AssignmentRequest, EventAction, FieldEvent, HistoryEntry, Note, PRIORITIES, Priority, Technician, eventIdOf,
  label,
} from '../../core/models';
import { RealtimeService } from '../../core/realtime.service';
import { PriorityBadge, StatusBadge } from '../../shared/badges';

/**
 * One screen for both roles. Which buttons appear comes from `allowed_actions`, computed by the
 * server's state machine for THIS user - the client holds no lifecycle rules of its own.
 */
@Component({
  selector: 'app-event-detail',
  imports: [FormsModule, DatePipe, RouterLink, StatusBadge, PriorityBadge],
  template: `
    <a [routerLink]="home()">← back</a>
    @if (event(); as e) {
      <section class="card">
        <div class="row">
          <h2>{{ e.title }}</h2>
          <span class="spacer"></span>
          <app-priority [priority]="e.priority" />
          <app-status [status]="e.status" />
        </div>
        <dl>
          <dt>Description</dt><dd>{{ e.description || '—' }}</dd>
          <dt>Location</dt><dd>{{ e.location ?? '—' }}</dd>
          <dt>Source</dt><dd>{{ e.source_id }} @if (e.external_id) { <span class="muted">(#{{ e.external_id }})</span> }</dd>
          <dt>Occurred</dt><dd>{{ e.occurred_at | date: 'medium' }}</dd>
          <dt>Technician</dt><dd>{{ name(e.assigned_technician_id) }}</dd>
        </dl>

        @if (e.allowed_actions.length || isDispatcher()) {
          <div class="actions">
            @if (needsTechnician()) {
              <select [(ngModel)]="technicianId" name="tech">
                <option [ngValue]="null" disabled>Choose technician…</option>
                @for (t of technicians(); track t.id) {
                  @if (t.id !== e.assigned_technician_id) {
                    <option [ngValue]="t.id">{{ t.display_name }} ({{ t.online ? 'online' : 'offline' }})</option>
                  }
                }
              </select>
            }
            <input [(ngModel)]="reason" name="reason" placeholder="Reason / comment (optional)" maxlength="500" />
            @for (a of e.allowed_actions; track a) {
              <button [class.primary]="a !== 'cancel'" [class.danger]="a === 'cancel'" [disabled]="busy()" (click)="act(a)">
                {{ text(a) }}
              </button>
            }
            @if (isDispatcher() && !['closed', 'cancelled'].includes(e.status)) {
              <select [ngModel]="e.priority" (ngModelChange)="setPriority($event)" name="priority" title="Priority">
                @for (p of priorities; track p) { <option [ngValue]="p">priority: {{ p }}</option> }
              </select>
            }
          </div>
        }
        @if (isDispatcher() && e.status === 'new' && requests().length) {
          <div class="requests">
            <strong>Requested by:</strong>
            @for (r of requests(); track r.id) {
              <span class="request">{{ r.technician_name }}
                <button class="primary" [disabled]="busy()" (click)="approve(r.technician_id)">Approve</button>
              </span>
            }
          </div>
        }
        @if (!isDispatcher() && e.status === 'new') {
          <div class="actions">
            <button class="primary" [disabled]="busy() || requestSent()" (click)="requestEvent()">
              {{ requestSent() ? 'Requested ✓ — waiting for the dispatcher' : 'Request this event' }}
            </button>
          </div>
        }
        @if (error()) { <p class="error">{{ error() }}</p> }
      </section>

      <div class="cols">
        <section class="card">
          <h3>Notes</h3>
          @for (n of notes(); track n.id) {
            <div class="note"><strong>{{ n.author_name ?? name(n.author_id) }}</strong> <span class="muted">{{ n.created_at | date: 'short' }}</span><p>{{ n.body }}</p></div>
          } @empty { <p class="muted">No notes yet.</p> }
          @if (canAddNote()) {
            <form (ngSubmit)="addNote()" class="row">
              <input [(ngModel)]="noteBody" name="note" placeholder="Write an update…" maxlength="2000" required class="grow" />
              <button type="submit" [disabled]="!noteBody.trim() || busy()">Send</button>
            </form>
          }
        </section>

        <section class="card">
          <h3>Status history</h3>
          <table>
            <thead><tr><th>When</th><th>Action</th><th>Change</th><th>By</th><th>Reason</th></tr></thead>
            <tbody>
              @for (h of history(); track $index) {
                <tr>
                  <td>{{ h.changed_at | date: 'HH:mm:ss dd/MM' }}</td>
                  <td>{{ text(h.action) }}@if (h.technician_id && (h.action === 'assign' || h.action === 'transfer')) { → {{ h.technician_name ?? name(h.technician_id) }} }</td>
                  <td>{{ h.from_status ? text(h.from_status) + ' → ' : '' }}{{ text(h.to_status) }}</td>
                  <td>{{ h.changed_by ? (h.changed_by_name ?? name(h.changed_by)) : 'system (agent)' }}</td>
                  <td class="muted">{{ h.reason ?? '' }}</td>
                </tr>
              }
            </tbody>
          </table>
        </section>
      </div>
    } @else if (notFound()) {
      <p class="card">Event not found, or no longer available to you.</p>
    }
  `,
  styles: `
    dl { display: grid; grid-template-columns: 120px 1fr; gap: 6px 12px; }
    dt { color: var(--muted); }
    dd { margin: 0; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 12px; }
    .actions input { min-width: 240px; }
    .cols { display: grid; grid-template-columns: 1fr 1.4fr; gap: 16px; margin-top: 16px; align-items: start; }
    @media (max-width: 900px) { .cols { grid-template-columns: 1fr; } }
    .note p { margin: 4px 0 12px; }
    .requests { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-top: 12px; }
    .request { display: inline-flex; gap: 6px; align-items: center; }
    .grow { flex: 1; }
  `,
})
export class EventDetail {
  readonly id = input.required<string>(); // bound from the :id route param

  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  readonly event = signal<FieldEvent | null>(null);
  readonly history = signal<HistoryEntry[]>([]);
  readonly notes = signal<Note[]>([]);
  readonly technicians = signal<Technician[]>([]);
  readonly error = signal('');
  readonly busy = signal(false);
  readonly notFound = signal(false);
  readonly requests = signal<AssignmentRequest[]>([]);
  readonly requestSent = signal(false);
  readonly priorities = PRIORITIES;

  readonly isDispatcher = computed(() => this.auth.user()?.role === 'dispatcher');
  readonly home = computed(() => this.auth.homeFor(this.auth.user()?.role));
  readonly canAddNote = computed(() => {
    const e = this.event();
    if (!e || ['closed', 'cancelled'].includes(e.status)) return false;
    return this.isDispatcher() || e.assigned_technician_id === this.auth.user()?.id;
  });
  readonly needsTechnician = computed(() =>
    (this.event()?.allowed_actions ?? []).some((a) => ACTIONS_NEEDING_TECHNICIAN.includes(a)),
  );
  private readonly names = computed(() => {
    const m = new Map(this.technicians().map((t) => [t.id, t.display_name]));
    const me = this.auth.user();
    if (me) m.set(me.id, `${me.display_name} (you)`);
    return m;
  });

  technicianId: number | null = null;
  reason = '';
  noteBody = '';

  constructor() {
    effect(() => void this.load(this.id()));

    const realtime = inject(RealtimeService);
    const destroy = inject(DestroyRef);
    realtime.messages$.pipe(takeUntilDestroyed(destroy)).subscribe((m) => {
      if (eventIdOf(m) !== this.id()) return;
      if (m.type === 'event.unassigned') void this.router.navigateByUrl('/technician');
      else void this.load(this.id());
    });
    realtime.resync$.pipe(takeUntilDestroyed(destroy)).subscribe(() => void this.load(this.id()));
  }

  async load(id: string): Promise<void> {
    try {
      const [event, history, notes, technicians] = await Promise.all([
        this.api.getEvent(id),
        this.api.getHistory(id),
        this.api.listNotes(id),
        this.isDispatcher() ? this.api.listTechnicians() : Promise.resolve([]),
      ]);
      this.event.set(event);
      this.history.set(history);
      this.notes.set(notes);
      this.technicians.set(technicians);
      this.requests.set(this.isDispatcher() && event.status === 'new' ? await this.api.listAssignmentRequests(id) : []);
      this.notFound.set(false);
    } catch (e) {
      if (e instanceof HttpErrorResponse && e.status === 404) {
        this.event.set(null);
        this.notFound.set(true);
      } else this.error.set(errorText(e));
    }
  }

  async act(action: EventAction): Promise<void> {
    const e = this.event();
    if (!e) return;
    if (ACTIONS_NEEDING_TECHNICIAN.includes(action) && this.technicianId === null) {
      this.error.set('Choose a technician first');
      return;
    }
    await this.run(async () => {
      const tech = ACTIONS_NEEDING_TECHNICIAN.includes(action) ? this.technicianId : null;
      this.event.set(await this.api.performAction(e.id, action, tech, this.reason));
      this.reason = '';
      this.technicianId = null;
      this.history.set(await this.api.getHistory(e.id));
    });
  }

  /** Approving a request is just the normal ASSIGN transition to that technician. */
  async approve(technicianId: number): Promise<void> {
    this.technicianId = technicianId;
    await this.act('assign');
  }

  async requestEvent(): Promise<void> {
    const e = this.event();
    if (!e) return;
    await this.run(async () => {
      try {
        await this.api.requestAssignment(e.id);
      } catch (err) {
        if (!(err instanceof HttpErrorResponse && err.status === 409)) throw err; // 409 = already requested
      }
      this.requestSent.set(true);
    });
  }

  async setPriority(priority: Priority): Promise<void> {
    const e = this.event();
    if (e) await this.run(async () => this.event.set(await this.api.setPriority(e.id, priority)));
  }

  async addNote(): Promise<void> {
    const e = this.event();
    if (!e || !this.noteBody.trim()) return;
    await this.run(async () => {
      await this.api.addNote(e.id, this.noteBody.trim());
      this.noteBody = '';
      this.notes.set(await this.api.listNotes(e.id));
    });
  }

  name(id: number | null): string {
    if (id === null) return '—';
    return this.names().get(id) ?? `user #${id}`;
  }

  text(v: string): string {
    return label(v);
  }

  private async run(fn: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await fn();
    } catch (e) {
      this.error.set(errorText(e));
    } finally {
      this.busy.set(false);
    }
  }
}

function errorText(e: unknown): string {
  if (e instanceof HttpErrorResponse) {
    const detail = typeof e.error?.detail === 'string' ? e.error.detail : e.message;
    return `${e.status}: ${detail}`;
  }
  return String(e);
}
