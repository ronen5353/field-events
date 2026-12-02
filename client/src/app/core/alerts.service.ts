import { Injectable, inject } from '@angular/core';

import { AuthService } from './auth.service';
import { label } from './models';
import { RealtimeService } from './realtime.service';
import { ToastService } from './toast.service';

/** Turns realtime messages into user-facing alerts, per role. Screens update themselves separately. */
@Injectable({ providedIn: 'root' })
export class AlertsService {
  private readonly auth = inject(AuthService);
  private readonly toast = inject(ToastService);

  constructor() {
    inject(RealtimeService).messages$.subscribe((m) => {
      const role = this.auth.user()?.role;
      if (role === 'dispatcher') {
        if (m.type === 'event.created') {
          this.toast.show(`New event: ${m.data.title}`, `${m.data.priority} · ${m.data.location ?? m.data.source_id}`,
            `/dispatcher/events/${m.data.id}`);
        } else if (m.type === 'event.assignment_requested') {
          this.toast.show(`${m.data.technician_name} asks to take`, m.data.event.title,
            `/dispatcher/events/${m.data.event.id}`);
        } else if (m.type === 'event.note_added') {
          this.toast.show(`Update: ${m.data.event.title}`, m.data.note.body, `/dispatcher/events/${m.data.event.id}`);
        }
      } else if (role === 'technician') {
        if (m.type === 'event.assigned') {
          this.toast.show(`Assigned to you: ${m.data.title}`, m.data.priority, `/technician/events/${m.data.id}`);
        } else if (m.type === 'event.unassigned') {
          this.toast.show(`Reassigned: ${m.data.title}`, 'Transferred to another technician', '/technician');
        } else if (m.type === 'event.updated') {
          this.toast.show(`${m.data.title}`, `Now ${label(m.data.status)}`, `/technician/events/${m.data.id}`);
        } else if (m.type === 'event.note_added') {
          this.toast.show(`Dispatcher note: ${m.data.event.title}`, m.data.note.body, `/technician/events/${m.data.event.id}`);
        }
      }
    });
  }
}
