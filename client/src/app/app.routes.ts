import { Routes } from '@angular/router';

import { homeRedirect, roleGuard } from './core/guards';
import { DispatcherDashboard } from './features/dispatcher/dashboard';
import { EventDetail } from './features/events/event-detail';
import { LoginPage } from './features/login/login';
import { MyEvents } from './features/technician/my-events';

// Push notifications deep-link to /dispatcher/events/:id and /technician/events/:id.
export const routes: Routes = [
  { path: 'login', component: LoginPage },
  {
    path: 'dispatcher',
    canActivate: [roleGuard('dispatcher')],
    children: [
      { path: '', component: DispatcherDashboard },
      { path: 'events/:id', component: EventDetail },
    ],
  },
  {
    path: 'technician',
    canActivate: [roleGuard('technician')],
    children: [
      { path: '', component: MyEvents },
      { path: 'events/:id', component: EventDetail },
    ],
  },
  { path: '**', canActivate: [homeRedirect], children: [] },
];
