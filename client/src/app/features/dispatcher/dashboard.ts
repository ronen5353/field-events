import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router, RouterLink } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { FieldEvent, Technician } from '../../core/models';
import { RealtimeService } from '../../core/realtime.service';
import { PriorityBadge, StatusBadge } from '../../shared/badges';

@Component({
  selector: 'app-dispatcher-dashboard',
  imports: [RouterLink, DatePipe, StatusBadge, PriorityBadge],
  template: `
    <section class="layout">
      <div class="card">
        <div class="row">
          <h2>Events <small class="muted">({{ events().length }})</small></h2>
          <span class="spacer"></span>
          <label class="muted"><input type="checkbox" [checked]="includeClosed()" (change)="toggleClosed()" /> show closed</label>
        </div>
        <table>
          <thead><tr><th>Received</th><th>Title</th><th>Priority</th><th>Status</th><th>Source</th><th>Location</th><th>Technician</th></tr></thead>
          <tbody>
            @for (e of events(); track e.id) {
              <tr [class.fresh]="fresh().has(e.id)" (click)="open(e.id)">
                <td>{{ e.received_at | date: 'HH:mm:ss dd/MM' }}</td>
                <td><a [routerLink]="['/dispatcher/events', e.id]" (click)="$event.stopPropagation()">{{ e.title }}</a></td>
                <td><app-priority [priority]="e.priority" /></td>
                <td><app-status [status]="e.status" /></td>
                <td class="muted">{{ e.source_id }}</td>
                <td>{{ e.location ?? '—' }}</td>
                <td>{{ techName(e.assigned_technician_id) }}</td>
              </tr>
            } @empty {
              <tr><td colspan="7" class="muted">No events. Send one: <code>python tools/simulator.py</code></td></tr>
            }
          </tbody>
        </table>
      </div>

      <aside class="card">
        <h2>Technicians</h2>
        @for (t of technicians(); track t.id) {
          <div class="tech">
            <span class="dot" [class.online]="t.online"></span>
            <span>{{ t.display_name }}</span>
            <span class="spacer"></span>
            <span class="muted">{{ t.online ? 'online' : 'offline' }} · {{ activeCount(t.id) }} active</span>
          </div>
          <ul class="tech-events">
            @for (e of eventsOf(t.id); track e.id) {
              <li><a [routerLink]="['/dispatcher/events', e.id]">{{ e.title }}</a> <app-status [status]="e.status" /></li>
            }
          </ul>
        }
      </aside>
    </section>
  `,
  styles: `
    .layout { display: grid; grid-template-columns: 1fr 320px; gap: 16px; align-items: start; }
    @media (max-width: 900px) { .layout { grid-template-columns: 1fr; } }
    tbody tr { cursor: pointer; }
    tr.fresh { animation: flash 3s ease-out; }
    @keyframes flash { from { background: var(--flash); } to { background: transparent; } }
    .tech { display: flex; align-items: center; gap: 8px; margin-top: 10px; }
    .tech-events { margin: 4px 0 0 18px; padding: 0; font-size: 13px; }
    .tech-events li { margin: 2px 0; }
  `,
})
export class DispatcherDashboard {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  readonly events = signal<FieldEvent[]>([]);
  readonly technicians = signal<Technician[]>([]);
  readonly includeClosed = signal(false);
  readonly fresh = signal(new Set<string>());
  private readonly names = computed(() => new Map(this.technicians().map((t) => [t.id, t.display_name])));

  constructor() {
    const realtime = inject(RealtimeService);
    const destroy = inject(DestroyRef);
    void this.reload();

    realtime.on('event.created', 'event.updated', 'event.note_added')
      .pipe(takeUntilDestroyed(destroy))
      .subscribe((m) => {
        if (m.type === 'event.created') this.markFresh(m.data.id);
        void this.reload();
      });
    realtime.on('technician.presence').pipe(takeUntilDestroyed(destroy)).subscribe((m) =>
      this.technicians.update((list) =>
        list.map((t) => (t.id === m.data.technician_id ? { ...t, online: m.data.online } : t)),
      ),
    );
    realtime.resync$.pipe(takeUntilDestroyed(destroy)).subscribe(() => void this.reload());
  }

  async reload(): Promise<void> {
    const [events, technicians] = await Promise.all([
      this.api.listEvents(this.includeClosed()),
      this.api.listTechnicians(),
    ]);
    this.events.set(events);
    this.technicians.set(technicians);
  }

  open(id: string): void {
    void this.router.navigate(['/dispatcher/events', id]);
  }

  toggleClosed(): void {
    this.includeClosed.update((v) => !v);
    void this.reload();
  }

  techName(id: number | null): string {
    return id === null ? '—' : (this.names().get(id) ?? `#${id}`);
  }

  eventsOf(techId: number): FieldEvent[] {
    return this.events().filter((e) => e.assigned_technician_id === techId && !['closed', 'cancelled'].includes(e.status));
  }

  activeCount(techId: number): number {
    return this.eventsOf(techId).length;
  }

  private markFresh(id: string): void {
    this.fresh.update((s) => new Set(s).add(id));
    setTimeout(() => this.fresh.update((s) => { const n = new Set(s); n.delete(id); return n; }), 3000);
  }
}
