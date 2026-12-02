import { Component, inject } from '@angular/core';
import { RouterLink, RouterOutlet } from '@angular/router';

import { AlertsService } from './core/alerts.service';
import { AuthService } from './core/auth.service';
import { PushService } from './core/push.service';
import { RealtimeService } from './core/realtime.service';
import { ToastService } from './core/toast.service';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink],
  template: `
    @if (auth.user(); as user) {
      <header>
        <a class="brand" [routerLink]="auth.homeFor(user.role)">Field Events</a>
        <span class="role">{{ user.role }}</span>
        <span class="spacer"></span>
        <span class="conn" [attr.data-state]="realtime.state()" title="Realtime connection">● {{ realtime.state() }}</span>
        @switch (push.state()) {
          @case ('default') { <button (click)="push.enable()">Enable notifications</button> }
          @case ('error') { <button (click)="push.enable()">Retry notifications</button> }
          @case ('subscribed') { <span class="muted">🔔 notifications on</span> }
          @case ('denied') { <span class="muted">notifications blocked in browser</span> }
          @case ('dev-mode') { <span class="muted" title="Run npm run start:pwa">push: prod build only</span> }
        }
        <span>{{ user.display_name }}</span>
        <button (click)="auth.logout()">Log out</button>
      </header>
    }
    <main><router-outlet /></main>
    <div class="toasts">
      @for (t of toast.toasts(); track t.id) {
        <div class="toast" (click)="toast.open(t)">
          <strong>{{ t.title }}</strong><span>{{ t.body }}</span>
        </div>
      }
    </div>
  `,
})
export class App {
  protected readonly auth = inject(AuthService);
  protected readonly realtime = inject(RealtimeService); // instantiating it starts the connection effect
  protected readonly push = inject(PushService);
  protected readonly toast = inject(ToastService);
  private readonly alerts = inject(AlertsService); // eager: subscribes to realtime messages
}
