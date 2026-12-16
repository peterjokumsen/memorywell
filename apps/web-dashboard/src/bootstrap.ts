import { ApplicationConfig, provideBrowserGlobalErrorListeners } from "@angular/core";
import { provideRouter } from "@angular/router";
import { bootstrapApplication } from "@angular/platform-browser";
import { Component } from "@angular/core";
import { RouterOutlet } from "@angular/router";
import { routes } from "./app/remote.routes";

@Component({
  selector: "mw-remote-root",
  standalone: true,
  imports: [RouterOutlet],
  template: "<router-outlet />",
})
class RemoteRoot {}

const config: ApplicationConfig = {
  providers: [provideBrowserGlobalErrorListeners(), provideRouter(routes)],
};

bootstrapApplication(RemoteRoot, config).catch((err) => console.error(err));
