import { Injectable, inject, signal } from '@angular/core';
import { Router } from '@angular/router';

export interface Toast {
  id: number;
  title: string;
  body: string;
  url?: string;
}

/**
 * In-app alerts for realtime messages. If the tab is open but hidden (another tab is in front),
 * the user is still "online" for the server, so no Web Push comes - we show a local OS
 * notification instead, through the service worker when available so clicks deep-link the same way.
 */
@Injectable({ providedIn: 'root' })
export class ToastService {
  private readonly router = inject(Router);
  private nextId = 1;
  readonly toasts = signal<Toast[]>([]);

  show(title: string, body: string, url?: string): void {
    const toast = { id: this.nextId++, title, body, url };
    this.toasts.update((t) => [...t, toast].slice(-5));
    setTimeout(() => this.dismiss(toast.id), 8000);
    if (document.visibilityState === 'hidden') void this.osNotification(title, body, url);
  }

  open(t: Toast): void {
    this.dismiss(t.id);
    if (t.url) void this.router.navigateByUrl(t.url);
  }

  dismiss(id: number): void {
    this.toasts.update((list) => list.filter((t) => t.id !== id));
  }

  private async osNotification(title: string, body: string, url?: string): Promise<void> {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    const reg = await navigator.serviceWorker?.getRegistration();
    const data = url ? { url, onActionClick: { default: { operation: 'navigateLastFocusedOrOpen', url } } } : {};
    if (reg) {
      await reg.showNotification(title, { body, icon: '/icons/icon-192x192.png', data });
    } else {
      const n = new Notification(title, { body });
      n.onclick = () => {
        window.focus();
        if (url) void this.router.navigateByUrl(url);
      };
    }
  }
}
