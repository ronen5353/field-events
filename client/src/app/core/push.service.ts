import { Injectable, inject, signal } from '@angular/core';
import { SwPush } from '@angular/service-worker';
import { firstValueFrom, take } from 'rxjs';

import { ApiService } from './api.service';
import { AuthService } from './auth.service';

export type PushState = 'unsupported' | 'dev-mode' | 'default' | 'denied' | 'subscribed' | 'error';

/**
 * Notifications while the app is closed ("mode B") via the standard Web Push API.
 *
 * Flow: ask permission -> browser creates a subscription bound to our VAPID public key ->
 * we send it to the server, which stores it per user. When that user has no open WebSocket,
 * the server pushes through the browser vendor's push service; Angular's service worker shows
 * the notification and, on click, opens/focuses the app at the URL in the payload.
 *
 * Requires the service worker, which Angular only enables in production builds
 * (npm run start:pwa) - `ng serve` shows state "dev-mode".
 */
@Injectable({ providedIn: 'root' })
export class PushService {
  private readonly swPush = inject(SwPush);
  private readonly api = inject(ApiService);
  readonly state = signal<PushState>(this.initialState());

  constructor() {
    inject(AuthService).onLogout(() => this.unsubscribe());
    // Re-send an existing subscription after login: it may belong to another user on a shared PC.
    if (this.swPush.isEnabled) {
      this.swPush.subscription.pipe(take(1)).subscribe((sub) => {
        if (sub && Notification.permission === 'granted') void this.save(sub);
      });
    }
  }

  async enable(): Promise<void> {
    if (!this.swPush.isEnabled) return;
    try {
      const serverPublicKey = await this.api.vapidPublicKey();
      const sub = await this.swPush.requestSubscription({ serverPublicKey });
      await this.save(sub);
    } catch (e) {
      console.error('push subscription failed', e);
      this.state.set(Notification.permission === 'denied' ? 'denied' : 'error');
    }
  }

  private async save(sub: PushSubscription): Promise<void> {
    await this.api.savePushSubscription(sub.toJSON());
    this.state.set('subscribed');
  }

  private async unsubscribe(): Promise<void> {
    if (!this.swPush.isEnabled) return;
    const sub = await firstValueFrom(this.swPush.subscription.pipe(take(1)));
    if (!sub) return;
    await this.api.deletePushSubscription(sub.endpoint); // while the token is still valid
    await sub.unsubscribe();
    this.state.set('default');
  }

  private initialState(): PushState {
    if (!('Notification' in window) || !('serviceWorker' in navigator)) return 'unsupported';
    if (!this.swPush.isEnabled) return 'dev-mode';
    if (Notification.permission === 'denied') return 'denied';
    return 'default';
  }
}
