import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { FieldEvent } from '../../core/models';
import { RealtimeService } from '../../core/realtime.service';
import { PriorityBadge, StatusBadge } from '../../shared/badges';

/** Technician home: my events (server-filtered) + free events I can ask to take. */
@Component({
  selector: 'app-my-events',
  imports: [RouterLink, DatePipe, StatusBadge, PriorityBadge],
  template: `
    <section class="card">
      <h2>My events</h2>
      @for (e of events(); track e.id) {
        <a class="event-row" [routerLink]="['/technician/events', e.id]">
          <div>
            <strong>{{ e.title }}</strong>
            <div class="muted">{{ e.location ?? e.source_id }} · {{ e.received_at | date: 'short' }}</div>
          </div>
          <span class="spacer"></span>
          <app-priority [priority]="e.priority" />
          <app-status [status]="e.status" />
        </a>
      } @empty {
        <p class="muted">Nothing assigned to you right now.</p>
      }
    </section>

    <section class="card">
      <h2>Available events <small class="muted">— unassigned, ask the dispatcher to take one</small></h2>
      @for (e of available(); track e.id) {
        <div class="event-row">
          <a [routerLink]="['/technician/events', e.id]">
            <strong>{{ e.title }}</strong>
            <div class="muted">{{ e.location ?? e.source_id }} · {{ e.received_at | date: 'short' }}</div>
          </a>
          <span class="spacer"></span>
          <app-priority [priority]="e.priority" />
          @if (requested().has(e.id)) {
            <span class="muted">requested ✓</span>
          } @else {
            <button class="primary" (click)="request(e.id)">Request</button>
          }
        </div>
      } @empty {
        <p class="muted">No free events.</p>
      }
      @if (error()) { <p class="error">{{ error() }}</p> }
    </section>
  `,
  styles: `
    .event-row { display: flex; align-items: center; gap: 8px; padding: 10px; border-bottom: 1px solid var(--border);
                 color: inherit; text-decoration: none; }
    .event-row a { color: inherit; text-decoration: none; }
    a.event-row:hover, .event-row:hover { background: var(--hover); }
  `,
})
export class MyEvents {
  private readonly api = inject(ApiService);
  readonly events = signal<FieldEvent[]>([]);
  readonly available = signal<FieldEvent[]>([]);
  readonly requested = signal(new Set<string>());
  readonly error = signal('');

  constructor() {
    void this.reload();
    const realtime = inject(RealtimeService);
    const destroy = inject(DestroyRef);
    realtime.on('event.assigned', 'event.unassigned', 'event.updated', 'event.pool_changed')
      .pipe(takeUntilDestroyed(destroy))
      .subscribe(() => void this.reload());
    realtime.resync$.pipe(takeUntilDestroyed(destroy)).subscribe(() => void this.reload());
  }

  async reload(): Promise<void> {
    const [mine, free] = await Promise.all([this.api.listEvents(), this.api.listAvailable()]);
    this.events.set(mine);
    this.available.set(free);
  }

  async request(id: string): Promise<void> {
    this.error.set('');
    try {
      await this.api.requestAssignment(id);
      this.requested.update((s) => new Set(s).add(id));
    } catch (e) {
      if (e instanceof HttpErrorResponse && e.status === 409) {
        this.requested.update((s) => new Set(s).add(id)); // already requested earlier
      } else {
        this.error.set(e instanceof HttpErrorResponse ? `${e.status}: ${e.error?.detail ?? e.message}` : String(e));
      }
    }
  }
}
