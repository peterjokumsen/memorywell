import { ApplicationConfig, Component, provideBrowserGlobalErrorListeners } from "@angular/core";
import { provideRouter, RouterOutlet } from "@angular/router";
import { bootstrapApplication } from "@angular/platform-browser";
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
