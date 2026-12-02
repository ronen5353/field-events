import { Injectable, effect, inject, signal } from '@angular/core';
import { Observable, Subject, filter } from 'rxjs';

import { AuthService } from './auth.service';
import { WS_URL } from './config';
import { RealtimeMessage } from './models';

export type ConnectionState = 'disconnected' | 'connecting' | 'connected';

/**
 * Live channel while the app is open ("mode A").
 *
 * - Connects automatically when a user logs in and disconnects on logout.
 * - Reconnects with exponential backoff (1s -> 30s) after network loss or server restart.
 * - The server does NOT replay messages missed while disconnected, so after every RE-connect
 *   `resync$` fires and screens reload their state over REST. This makes the UI correct even
 *   though the socket is best-effort.
 * - While connected, the server considers this user "online" and sends realtime instead of Web Push.
 */
@Injectable({ providedIn: 'root' })
export class RealtimeService {
  private readonly auth = inject(AuthService);
  private socket: WebSocket | null = null;
  private retries = 0;
  private reconnectTimer?: ReturnType<typeof setTimeout>;
  private pingTimer?: ReturnType<typeof setInterval>;
  private hasConnectedBefore = false;

  private readonly messages = new Subject<RealtimeMessage>();
  private readonly resyncs = new Subject<void>();

  readonly state = signal<ConnectionState>('disconnected');
  readonly messages$ = this.messages.asObservable();
  readonly resync$ = this.resyncs.asObservable();

  constructor() {
    effect(() => {
      const token = this.auth.token();
      if (token) this.connect(token);
      else this.disconnect();
    });
  }

  on<T extends RealtimeMessage['type']>(...types: T[]): Observable<Extract<RealtimeMessage, { type: T }>> {
    return this.messages$.pipe(
      filter((m): m is Extract<RealtimeMessage, { type: T }> => (types as string[]).includes(m.type)),
    );
  }

  private connect(token: string): void {
    this.disconnect();
    this.state.set('connecting');
    // Token travels in the subprotocol header, not the URL, so it never lands in access logs.
    const ws = new WebSocket(WS_URL, ['bearer', token]);
    this.socket = ws;

    ws.onopen = () => {
      this.state.set('connected');
      this.retries = 0;
      if (this.hasConnectedBefore) this.resyncs.next();
      this.hasConnectedBefore = true;
      this.pingTimer = setInterval(() => ws.readyState === WebSocket.OPEN && ws.send('ping'), 25_000);
    };
    ws.onmessage = (e) => {
      try {
        this.messages.next(JSON.parse(e.data) as RealtimeMessage);
      } catch {
        console.warn('ignored malformed realtime message', e.data);
      }
    };
    ws.onclose = (e) => {
      clearInterval(this.pingTimer);
      if (this.socket !== ws) return; // replaced or closed on purpose
      this.socket = null;
      this.state.set('disconnected');
      if (e.code === 1008) {
        void this.auth.logout(); // server rejected the token
        return;
      }
      this.scheduleReconnect(token);
    };
  }

  private scheduleReconnect(token: string): void {
    const delay = Math.min(30_000, 1000 * 2 ** this.retries) * (0.5 + Math.random() / 2);
    this.retries++;
    this.reconnectTimer = setTimeout(() => {
      if (this.auth.token() === token) this.connect(token);
    }, delay);
  }

  private disconnect(): void {
    clearTimeout(this.reconnectTimer);
    clearInterval(this.pingTimer);
    const ws = this.socket;
    this.socket = null;
    ws?.close(1000);
    this.state.set('disconnected');
  }
}
