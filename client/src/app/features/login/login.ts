import { HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { AuthService } from '../../core/auth.service';

@Component({
  selector: 'app-login',
  imports: [FormsModule],
  template: `
    <form class="card login" (ngSubmit)="submit()">
      <h1>Field Events</h1>
      <label>Username <input name="username" [(ngModel)]="username" autocomplete="username" required /></label>
      <label>Password
        <input name="password" type="password" [(ngModel)]="password" autocomplete="current-password" required />
      </label>
      @if (error()) { <p class="error">{{ error() }}</p> }
      <button type="submit" class="primary" [disabled]="busy()">Sign in</button>
      <p class="hint">Demo: <code>dispatcher / Dispatch123!</code> · <code>tech1 / Tech123!</code> · <code>tech2 / Tech123!</code></p>
    </form>
  `,
  styles: `
    .login { max-width: 360px; margin: 10vh auto; display: grid; gap: 12px; }
    h1 { margin: 0 0 8px; }
    label { display: grid; gap: 4px; font-size: 14px; }
    .hint { font-size: 12px; color: var(--muted); }
  `,
})
export class LoginPage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  username = '';
  password = '';
  readonly error = signal('');
  readonly busy = signal(false);

  async submit(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      const user = await this.auth.login(this.username, this.password);
      await this.router.navigateByUrl(this.auth.homeFor(user.role));
    } catch (e) {
      this.error.set(e instanceof HttpErrorResponse && e.status === 401 ? 'Wrong username or password' : 'Server not reachable');
    } finally {
      this.busy.set(false);
    }
  }
}
