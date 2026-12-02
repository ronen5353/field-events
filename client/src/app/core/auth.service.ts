import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { API_URL } from './config';
import { LoginResponse, Role, User } from './models';

const STORAGE_KEY = 'fe.session';

interface Session {
  token: string;
  user: User;
  expiresAt: number; // ms epoch, read from the JWT "exp" claim
}

/**
 * Holds the logged-in session.
 *
 * Trade-off: the JWT is kept in localStorage so it survives reloads and can be sent on the WebSocket
 * handshake. An httpOnly cookie would hide it from XSS, but then the API needs CSRF protection and the
 * WebSocket needs cookie auth - noted in ARCHITECTURE.md as the production hardening step.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly session = signal<Session | null>(this.restore());
  private logoutHooks: Array<() => Promise<void> | void> = [];

  readonly user = computed(() => this.session()?.user ?? null);
  readonly token = computed(() => this.session()?.token ?? null);
  readonly isLoggedIn = computed(() => this.session() !== null);

  async login(username: string, password: string): Promise<User> {
    const form = new URLSearchParams({ username, password });
    const res = await firstValueFrom(
      this.http.post<LoginResponse>(`${API_URL}/api/auth/login`, form.toString(), {
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      }),
    );
    const session: Session = { token: res.access_token, user: res.user, expiresAt: jwtExpiry(res.access_token) };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    this.session.set(session);
    return res.user;
  }

  /** Other services register cleanup (close socket, drop push subscription) without a circular dependency. */
  onLogout(hook: () => Promise<void> | void): void {
    this.logoutHooks.push(hook);
  }

  async logout(): Promise<void> {
    for (const hook of this.logoutHooks) {
      try {
        await hook();
      } catch {
        /* best effort */
      }
    }
    localStorage.removeItem(STORAGE_KEY);
    this.session.set(null);
    await this.router.navigate(['/login']);
  }

  homeFor(role: Role | undefined): string {
    return role === 'dispatcher' ? '/dispatcher' : role === 'technician' ? '/technician' : '/login';
  }

  private restore(): Session | null {
    try {
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null') as Session | null;
      return s && s.expiresAt > Date.now() ? s : null;
    } catch {
      return null;
    }
  }
}

function jwtExpiry(token: string): number {
  const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
  return payload.exp * 1000;
}
