import { describe, expect, it } from 'vitest';
import { PageHeaderComponent } from './components/page-header.component';
import { StatusBannerComponent } from './components/status-banner.component';

describe('web-lib-ui exports', () => {
  it('defines standalone PageHeaderComponent and StatusBannerComponent', () => {
    expect(PageHeaderComponent).toBeDefined();
    expect(StatusBannerComponent).toBeDefined();
  });
});
