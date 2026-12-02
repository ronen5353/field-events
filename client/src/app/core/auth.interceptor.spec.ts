import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { authInterceptor } from './auth.interceptor';
import { AuthService } from './auth.service';
import { API_URL } from './config';

describe('authInterceptor', () => {
  const token = signal<string | null>('jwt-123');
  const logout = vi.fn();
  let http: HttpClient;
  let backend: HttpTestingController;

  beforeEach(() => {
    logout.mockReset();
    token.set('jwt-123');
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: { token, logout } },
      ],
    });
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
  });

  afterEach(() => backend.verify());

  it('adds the bearer token to API calls', () => {
    http.get(`${API_URL}/api/events`).subscribe();
    expect(backend.expectOne(`${API_URL}/api/events`).request.headers.get('Authorization')).toBe('Bearer jwt-123');
  });

  it('never sends the token to other hosts', () => {
    http.get('https://example.com/x').subscribe();
    expect(backend.expectOne('https://example.com/x').request.headers.has('Authorization')).toBe(false);
  });

  it('does not attach a token to the login call', () => {
    http.post(`${API_URL}/api/auth/login`, {}).subscribe();
    expect(backend.expectOne(`${API_URL}/api/auth/login`).request.headers.has('Authorization')).toBe(false);
  });

  it('ends the session on 401 from the API', () => {
    http.get(`${API_URL}/api/events`).subscribe({ error: () => undefined });
    backend.expectOne(`${API_URL}/api/events`).flush({}, { status: 401, statusText: 'Unauthorized' });
    expect(logout).toHaveBeenCalledOnce();
  });

  it('keeps the session on 403 (allowed user, forbidden action)', () => {
    http.get(`${API_URL}/api/technicians`).subscribe({ error: () => undefined });
    backend.expectOne(`${API_URL}/api/technicians`).flush({}, { status: 403, statusText: 'Forbidden' });
    expect(logout).not.toHaveBeenCalled();
  });
});
