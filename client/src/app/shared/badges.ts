import { Component, computed, input } from '@angular/core';

import { EventStatus, Priority, label } from '../core/models';

@Component({
  selector: 'app-status',
  template: `<span class="badge" [attr.data-status]="status()">{{ text() }}</span>`,
})
export class StatusBadge {
  readonly status = input.required<EventStatus>();
  readonly text = computed(() => label(this.status()));
}

@Component({
  selector: 'app-priority',
  template: `<span class="badge" [attr.data-priority]="priority()">{{ priority() }}</span>`,
})
export class PriorityBadge {
  readonly priority = input.required<Priority>();
}
