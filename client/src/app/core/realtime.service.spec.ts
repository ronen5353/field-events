import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { AuthService } from './auth.service';
import { RealtimeMessage } from './models';
import { RealtimeService } from './realtime.service';

/** Minimal stand-in for the browser WebSocket so connection behaviour can be driven by the test. */
class FakeSocket {
  static instances: FakeSocket[] = [];
  static readonly OPEN = 1;
  readyState = 0;
  onopen?: () => void;
  onmessage?: (e: { data: string }) => void;
  onclose?: (e: { code: number }) => void;
  sent: string[] = [];
  closedWith?: number;

  constructor(readonly url: string, readonly protocols: string[]) {
    FakeSocket.instances.push(this);
  }
  send(data: string) { this.sent.push(data); }
  close(code: number) { this.closedWith = code; }

  open() { this.readyState = 1; this.onopen?.(); }
  receive(msg: RealtimeMessage) { this.onmessage?.({ data: JSON.stringify(msg) }); }
  drop(code = 1006) { this.readyState = 3; this.onclose?.({ code }); }
}

describe('RealtimeService', () => {
  const token = signal<string | null>(null);
  const logout = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    token.set(null);
    logout.mockReset();
    TestBed.configureTestingModule({ providers: [{ provide: AuthService, useValue: { token, logout } }] });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  function login(t = 'jwt-1'): RealtimeService {
    const svc = TestBed.inject(RealtimeService);
    token.set(t);
    TestBed.tick(); // run the effect that reacts to the token
    return svc;
  }

  it('connects on login with the token in the subprotocol, not the URL', () => {
    const svc = login('jwt-1');
    const [ws] = FakeSocket.instances;
    expect(ws.protocols).toEqual(['bearer', 'jwt-1']);
    expect(ws.url).not.toContain('jwt-1');
    ws.open();
    expect(svc.state()).toBe('connected');
  });

  it('emits parsed messages', () => {
    const svc = login();
    const got: RealtimeMessage[] = [];
    svc.messages$.subscribe((m) => got.push(m));
    FakeSocket.instances[0].open();
    FakeSocket.instances[0].receive({ type: 'technician.presence', data: { technician_id: 2, online: true } });
    expect(got).toEqual([{ type: 'technician.presence', data: { technician_id: 2, online: true } }]);
  });

  it('reconnects with backoff after a drop and asks screens to resync', () => {
    const svc = login();
    let resyncs = 0;
    svc.resync$.subscribe(() => resyncs++);
    FakeSocket.instances[0].open();
    expect(resyncs).toBe(0); // first connect: nothing was missed

    FakeSocket.instances[0].drop();
    expect(svc.state()).toBe('disconnected');
    vi.advanceTimersByTime(1000); // first retry is within 0.5-1s
    expect(FakeSocket.instances).toHaveLength(2);

    FakeSocket.instances[1].open();
    expect(resyncs).toBe(1); // messages may have been missed while down -> reload over REST
  });

  it('logs out instead of retrying when the server rejects the token (1008)', () => {
    login();
    FakeSocket.instances[0].drop(1008);
    vi.advanceTimersByTime(60_000);
    expect(logout).toHaveBeenCalledOnce();
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it('closes the socket on logout and does not reconnect', () => {
    const svc = login();
    const ws = FakeSocket.instances[0];
    ws.open();
    token.set(null);
    TestBed.tick();
    expect(ws.closedWith).toBe(1000);
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.instances).toHaveLength(1);
    expect(svc.state()).toBe('disconnected');
  });
});
