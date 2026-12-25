import { bootstrapApplication } from '@angular/platform-browser';
import { AppComponent } from './app/app.component';
import { applyStoredReportTheme } from './app/report-theme';

applyStoredReportTheme();

bootstrapApplication(AppComponent).catch((err) => console.error(err));
