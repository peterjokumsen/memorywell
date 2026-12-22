import { bootstrapApplication } from '@angular/platform-browser';
import { initBrowserTelemetry } from '@memorywell/web-lib-auth';
import { App } from './app/app';
import { appConfig } from './app/app.config';

initBrowserTelemetry('web-shell');
bootstrapApplication(App, appConfig).catch((err) => console.error(err));
