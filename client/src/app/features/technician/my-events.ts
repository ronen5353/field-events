import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { FieldEvent } from '../../core/models';
import { RealtimeService } from '../../core/realtime.service';
import { PriorityBadge, StatusBadge } from '../../shared/badges';

/** Technician home: only the events assigned to me (the server filters - the client could not see others). */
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
      <p class="muted skeleton">
        Skeleton: "request a free event" (POST /api/events/{{ '{' }}id{{ '}' }}/assignment-requests) is designed but returns 501.
      </p>
    </section>
  `,
  styles: `
    .event-row { display: flex; align-items: center; gap: 8px; padding: 10px; border-bottom: 1px solid var(--border);
                 color: inherit; text-decoration: none; }
    .event-row:hover { background: var(--hover); }
    .skeleton { font-size: 12px; margin-top: 16px; }
  `,
})
export class MyEvents {
  private readonly api = inject(ApiService);
  readonly events = signal<FieldEvent[]>([]);

  constructor() {
    void this.reload();
    const realtime = inject(RealtimeService);
    const destroy = inject(DestroyRef);
    realtime.on('event.assigned', 'event.unassigned', 'event.updated').pipe(takeUntilDestroyed(destroy))
      .subscribe(() => void this.reload());
    realtime.resync$.pipe(takeUntilDestroyed(destroy)).subscribe(() => void this.reload());
  }

  async reload(): Promise<void> {
    this.events.set(await this.api.listEvents());
  }
}
