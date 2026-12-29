import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { canContribute, isRecipientRole } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';

@Component({
  selector: 'mw-landing-page',
  standalone: true,
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="landing-page">
      <section class="landing-hero" aria-labelledby="landing-title">
        <div class="hero-copy">
          <p class="hero-eyebrow">A family keepsake for every chapter</p>
          <h1 id="landing-title" class="hero-title">MemoryWell</h1>
          <p class="hero-lead">
            Keep the small moments, brave firsts and family voices together in one warm chronicle
            your child will treasure for years to come.
          </p>
          <div class="hero-actions">
            @if (auth.loading()) {
              <span class="hero-action-placeholder" aria-hidden="true"></span>
              <span class="hero-action-placeholder" aria-hidden="true"></span>
            } @else if (auth.state() === 'ready') {
              @if (isRecipientRole(auth.currentRole())) {
                <a class="mw-button mw-button--filled" routerLink="/locked">
                  View chronicle status
                </a>
                <span class="hero-action-placeholder" aria-hidden="true"></span>
              } @else {
                <a class="mw-button mw-button--filled" routerLink="/dashboard">Open Dashboard</a>
                @if (canContribute(auth.currentRole())) {
                  <a class="mw-button mw-button--outlined" routerLink="/capture">
                    Capture a Memory
                  </a>
                } @else {
                  <span class="hero-action-placeholder" aria-hidden="true"></span>
                }
              }
            } @else if (auth.signedOut()) {
              <a
                class="mw-button mw-button--filled"
                [href]="auth.signInHref"
                (click)="auth.login('/dashboard'); $event.preventDefault()"
              >
                Sign in with Microsoft
              </a>
              <a class="mw-button mw-button--outlined" routerLink="/invite">
                Have an invitation? Claim it
              </a>
            }
          </div>
          <div class="hero-note-slot">
            <p class="hero-note hero-note-sizer" aria-hidden="true">
              Invited relatives can claim a one-time invitation code with the account their
              invitation was sent to.
            </p>
            @if (auth.signedOut()) {
              <p class="hero-note">
                Invited relatives can claim a one-time invitation code with the account their
                invitation was sent to.
              </p>
            } @else if (auth.isAuthenticated()) {
              <p class="hero-note">
                Your family circle is private to invited members and their roles.
              </p>
            }
          </div>
        </div>

        <div
          class="hero-art"
          role="img"
          aria-label="Illustration of a family scrapbook with layered paper memory cards, a photo of a sunny hill, a leaf and a keepsake star."
        >
          <svg
            viewBox="0 0 440 340"
            width="440"
            height="340"
            class="scrapbook-art"
            aria-hidden="true"
            focusable="false"
          >
            <rect class="art-shadow" x="58" y="30" width="330" height="286" rx="18" />
            <rect class="art-paper" x="50" y="24" width="330" height="286" rx="18" />
            <rect class="art-photo" x="78" y="50" width="154" height="112" rx="8" />
            <circle class="art-sun" cx="112" cy="84" r="18" />
            <path class="art-hills" d="M78 146c28-36 58-46 88-22 20-20 40-18 66 6v24H78z" />
            <rect class="art-tape" x="136" y="38" width="54" height="16" rx="3" />
            <rect class="art-card" x="254" y="54" width="102" height="92" rx="8" />
            <path class="art-wave" d="M270 82h68M270 96h52M270 110h60M270 124h38" />
            <rect class="art-card-soft" x="80" y="186" width="136" height="88" rx="8" />
            <path class="art-lines" d="M98 210h96M98 226h78M98 242h88" />
            <rect class="art-card" x="242" y="178" width="112" height="96" rx="8" />
            <path class="art-leaf" d="M302 244c-22-4-34-20-30-42 22 2 36 18 30 42z" />
            <path class="art-leaf-stem" d="M300 242c6-14 14-26 24-34" />
            <path class="art-star" d="m128 286 5 10 11 2-8 8 2 11-10-5-10 5 2-11-8-8 11-2z" />
            <path class="art-stitch" d="M92 290h126" />
          </svg>
        </div>
      </section>

      <section class="landing-how" aria-labelledby="how-heading">
        <h2 id="how-heading" class="section-title">How it works</h2>
        <ol class="how-list">
          <li class="how-step">
            <span class="step-number" aria-hidden="true">1</span>
            <div>
              <h3>Capture a moment</h3>
              <p>
                Write a memory in your own words. Photo and voice memories will join the editor as
                those tools become available.
              </p>
            </div>
          </li>
          <li class="how-step">
            <span class="step-number" aria-hidden="true">2</span>
            <div>
              <h3>Share your Circle of Care</h3>
              <p>
                Household owners invite grandparents, aunts, uncles and close friends with a clear
                role for each person.
              </p>
            </div>
          </li>
          <li class="how-step">
            <span class="step-number" aria-hidden="true">3</span>
            <div>
              <h3>Revisit the story together</h3>
              <p>
                Memories gather into each child's chronicle, grouped by month and milestone to
                revisit as a family keepsake.
              </p>
            </div>
          </li>
        </ol>
      </section>

      <section class="landing-privacy" aria-labelledby="privacy-heading">
        <h2 id="privacy-heading" class="section-title">Private by design, shared with care</h2>
        <div class="privacy-grid">
          <article class="privacy-card">
            <h3>Your family circle only</h3>
            <p>
              Memories stay inside the household you belong to. Access follows your role: Observers
              see shared moments, contributors add memories, and Owners care for the circle.
            </p>
          </article>
          <article class="privacy-card">
            <h3>Private when you choose</h3>
            <p>
              A contributor can mark a memory private. Observers and other contributors will not see
              private memories, while Owners can still review them to keep the archive safe.
            </p>
          </article>
          <article class="privacy-card">
            <h3>Made for the long run</h3>
            <p>
              Each child's chronicle stays a quiet keepsake. Recipient access remains locked until a
              future unlock milestone.
            </p>
          </article>
        </div>
      </section>
    </div>
  `,
  styles: [
    `
      .landing-page {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-10);
        min-width: 0;
      }
      .landing-hero {
        display: grid;
        grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr);
        align-items: center;
        gap: var(--mw-space-8);
        padding: var(--mw-space-8);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-lg);
        background:
          radial-gradient(
            circle at 92% 12%,
            color-mix(in srgb, var(--mw-accent) 22%, transparent) 0 5rem,
            transparent 5.1rem
          ),
          linear-gradient(140deg, var(--mw-surface), var(--mw-surface-variant));
        box-shadow: var(--mw-elevation-1);
      }
      .hero-copy {
        min-width: 0;
      }
      .hero-eyebrow {
        margin: 0 0 var(--mw-space-2);
        color: var(--mw-primary);
        font-size: var(--mw-font-size-sm);
        font-weight: var(--mw-font-weight-semibold);
        letter-spacing: var(--mw-letter-spacing-wide);
        text-transform: uppercase;
      }
      .hero-title {
        margin: 0;
        font-family: var(--mw-font-display);
        font-size: clamp(2rem, 5vw, var(--mw-font-size-3xl));
        color: var(--mw-text);
      }
      .hero-lead {
        margin: var(--mw-space-3) 0 0;
        max-width: 36rem;
        color: var(--mw-text);
        font-size: var(--mw-font-size-lg);
        line-height: var(--mw-line-height-relaxed);
      }
      .hero-actions {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-3);
        margin-top: var(--mw-space-6);
      }
      .hero-actions > * {
        min-height: var(--mw-touch-target);
      }
      .hero-action-placeholder {
        visibility: hidden;
        padding: 0;
        border: 0;
        pointer-events: none;
      }
      .hero-note-slot {
        display: grid;
        margin-top: var(--mw-space-3);
      }
      .hero-note-slot > * {
        grid-area: 1 / 1;
      }
      .hero-note {
        margin: 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
        line-height: var(--mw-line-height-normal);
      }
      .hero-note-sizer {
        visibility: hidden;
        pointer-events: none;
      }
      .hero-art {
        min-width: 0;
      }
      .scrapbook-art {
        display: block;
        width: 100%;
        aspect-ratio: 440 / 340;
        height: auto;
        filter: drop-shadow(0 10px 18px rgba(41, 47, 43, 0.12));
      }
      .art-shadow {
        fill: color-mix(in srgb, var(--mw-border-strong) 26%, transparent);
      }
      .art-paper {
        fill: var(--mw-surface);
        stroke: var(--mw-border);
        stroke-width: 2;
      }
      .art-photo {
        fill: var(--mw-surface-variant);
        stroke: var(--mw-border);
        stroke-width: 2;
      }
      .art-sun {
        fill: var(--mw-accent);
      }
      .art-hills {
        fill: var(--mw-primary);
      }
      .art-tape {
        fill: color-mix(in srgb, var(--mw-accent) 55%, transparent);
      }
      .art-card {
        fill: var(--mw-surface);
        stroke: var(--mw-border);
        stroke-width: 2;
      }
      .art-card-soft {
        fill: var(--mw-surface-variant);
        stroke: var(--mw-border);
        stroke-width: 2;
      }
      .art-wave,
      .art-lines {
        fill: none;
        stroke: var(--mw-text-muted);
        stroke-width: 5;
        stroke-linecap: round;
      }
      .art-leaf {
        fill: var(--mw-terracotta);
      }
      .art-leaf-stem {
        fill: none;
        stroke: var(--mw-primary);
        stroke-width: 4;
        stroke-linecap: round;
      }
      .art-star {
        fill: var(--mw-accent);
      }
      .art-stitch {
        fill: none;
        stroke: var(--mw-border-strong);
        stroke-width: 3;
        stroke-dasharray: 6 6;
        stroke-linecap: round;
      }
      .section-title {
        margin: 0 0 var(--mw-space-4);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-2xl);
        color: var(--mw-text);
      }
      .how-list {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr));
        gap: var(--mw-space-4);
        margin: 0;
        padding: 0;
        list-style: none;
      }
      .how-step {
        display: flex;
        align-items: flex-start;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
      }
      .step-number {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex: 0 0 auto;
        width: 2rem;
        height: 2rem;
        border-radius: var(--mw-radius-pill);
        background: var(--mw-primary);
        color: var(--mw-on-primary);
        font-weight: var(--mw-font-weight-bold);
      }
      .how-step h3,
      .privacy-card h3 {
        margin: 0 0 var(--mw-space-2);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-lg);
      }
      .how-step p,
      .privacy-card p {
        margin: 0;
        color: var(--mw-text-muted);
        line-height: var(--mw-line-height-relaxed);
        overflow-wrap: anywhere;
      }
      .privacy-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(16rem, 100%), 1fr));
        gap: var(--mw-space-4);
      }
      .privacy-card {
        padding: var(--mw-space-4);
        border-left: 3px solid var(--mw-accent);
        border-radius: var(--mw-radius-md);
        background: var(--mw-surface-variant);
      }
      @media (max-width: 800px) {
        .landing-hero {
          grid-template-columns: minmax(0, 1fr);
          padding: var(--mw-space-5);
          gap: var(--mw-space-5);
        }
        .hero-art {
          max-width: 28rem;
          margin: 0 auto;
        }
      }
      @media (max-width: 480px) {
        .landing-page {
          gap: var(--mw-space-8);
        }
        .landing-hero {
          padding: var(--mw-space-4);
        }
        .hero-actions {
          align-items: stretch;
          flex-direction: column;
        }
        .hero-actions > * {
          justify-content: center;
        }
      }
    `,
  ],
})
export class LandingPageComponent {
  readonly auth = inject(AuthService);
  readonly canContribute = canContribute;
  readonly isRecipientRole = isRecipientRole;
}
