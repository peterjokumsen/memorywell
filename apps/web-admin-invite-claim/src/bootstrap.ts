import { ApplicationConfig, Component, provideBrowserGlobalErrorListeners } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { provideRouter, RouterOutlet } from '@angular/router';
import { initBrowserTelemetry } from '@memorywell/web-lib-auth';
import { routes } from './app/remote.routes';

@Component({
  selector: 'mw-remote-root',
  standalone: true,
  imports: [RouterOutlet],
  template: '<router-outlet />',
})
class RemoteRoot {}

const config: ApplicationConfig = {
  providers: [provideBrowserGlobalErrorListeners(), provideRouter(routes)],
};

initBrowserTelemetry('web-admin-invite-claim');
bootstrapApplication(RemoteRoot, config).catch((err) => console.error(err));
