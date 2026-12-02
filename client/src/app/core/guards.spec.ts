import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActivatedRouteSnapshot, Router, RouterStateSnapshot, UrlTree, provideRouter } from '@angular/router';

import { AuthService } from './auth.service';
import { homeRedirect, roleGuard } from './guards';
import { Role, User } from './models';

describe('route guards (UX only - the server enforces authorization)', () => {
  const user = signal<User | null>(null);

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: AuthService,
          useValue: {
            user,
            homeFor: (role?: Role) => (role === 'dispatcher' ? '/dispatcher' : role === 'technician' ? '/technician' : '/login'),
          },
        },
      ],
    });
  });

  const run = (guard: ReturnType<typeof roleGuard>) =>
    TestBed.runInInjectionContext(() => guard({} as ActivatedRouteSnapshot, {} as RouterStateSnapshot));
  const url = (result: unknown) => TestBed.inject(Router).serializeUrl(result as UrlTree);

  it('sends anonymous users to /login', () => {
    user.set(null);
    expect(url(run(roleGuard('dispatcher')))).toBe('/login');
  });

  it('lets the matching role in', () => {
    user.set({ id: 1, username: 'd', display_name: 'D', role: 'dispatcher' });
    expect(run(roleGuard('dispatcher'))).toBe(true);
  });

  it('redirects the other role to its own home', () => {
    user.set({ id: 2, username: 't', display_name: 'T', role: 'technician' });
    expect(url(run(roleGuard('dispatcher')))).toBe('/technician');
  });

  it('homeRedirect goes to the home of the current role', () => {
    user.set({ id: 1, username: 'd', display_name: 'D', role: 'dispatcher' });
    expect(url(run(homeRedirect))).toBe('/dispatcher');
  });
});
