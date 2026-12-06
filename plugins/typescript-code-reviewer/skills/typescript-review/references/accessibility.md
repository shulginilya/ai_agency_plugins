# Accessibility

Load this in the **react** pass, after [react.md](react.md). It covers what a
diff can show: whether someone using a keyboard or a screen reader can still
use what the change adds. It is not a full accessibility audit.

The checks follow [WCAG 2.2](https://www.w3.org/TR/WCAG22/) and the
[WAI-ARIA Authoring Practices](https://www.w3.org/WAI/ARIA/apg/) from W3C,
written here in our own words, so the failure each one names is this plugin's
reading. Follow a check's link for the source's reasoning.

## How a practice becomes a finding

Name who is stopped and doing what: "a keyboard user cannot open the filter
menu, so cannot filter orders". Severity on the review's scale (`SKILL.md`,
section 5):

- **major**: a keyboard or screen reader user cannot complete a task the
  change adds or touches, or never learns that it failed.
- **minor**: they can complete it, with a real obstacle.

A component library that already does the job (Radix, React Aria, Headless UI,
MUI, a native `<dialog>` opened with `showModal()`) is not a finding unless the
change switches that behaviour off. Report what the diff adds or makes worse.

## Keyboard and focus

- **A control only a mouse can use.** `onClick` on a `div`, `span`, `li`, `tr` or `img` that lacks any of a role, `tabIndex` and a key handler, or an action that appears only on hover. Failure: a keyboard user cannot reach or press it. Use a `button` or a link. A click target whose action the keyboard already reaches another way (a wrapper around a real button or link, a dialog backdrop beside Escape and a Close button) is not a finding. [Keyboard](https://www.w3.org/WAI/WCAG22/Understanding/keyboard.html)
- **A keyboard trap.** A key handler that calls `preventDefault()` on Tab, or a `blur` handler that puts focus back, with no key that leaves. Failure: once inside, a keyboard user cannot get to the rest of the page. A modal dialog that closes on Escape is not a trap. [No keyboard trap](https://www.w3.org/WAI/WCAG22/Understanding/no-keyboard-trap.html)
- **The focus indicator removed.** In a TypeScript or JavaScript file, an inline style or CSS-in-JS `outline: none` or `outline: 0`, or a class such as `outline-none` or `outline-hidden`, with no visible replacement on `:focus-visible` or `:focus`. Failure: a keyboard user cannot see which control Enter will press. A rule limited to `:focus:not(:focus-visible)` (mouse focus) or to elements with `tabindex="-1"` is not a finding. [Focus visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html)
- **A modal dialog that does not hold focus.** A hand-made overlay where focus does not move inside on open, Tab reaches the page behind, Escape does not close it, or focus does not return on close. Failure: a keyboard user operates controls they cannot see, or is sent to the top of the page afterwards. [Dialog (modal) pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)
- **A menu without its keyboard.** An element with `role="menu"`, or a custom action menu, where focus does not move into it on open, arrow keys do not move between items, or Escape does not close it and return focus; or its button has no `aria-expanded`. Failure: a screen reader announces a menu that does not answer the keys a menu answers. A show-and-hide list of ordinary links or buttons without menu roles is not a finding for arrow keys. [Menu pattern](https://www.w3.org/WAI/ARIA/apg/patterns/menubar/) [Menu button](https://www.w3.org/WAI/ARIA/apg/patterns/menu-button/)
- **Tabs without their keyboard.** `role="tablist"` and `role="tab"` with no arrow-key movement or no `aria-selected`. Failure: a screen reader user is told these are tabs and cannot move between them, or cannot tell which is open. Plain buttons that swap panels, with no tab roles, are not a finding. [Tabs pattern](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/)

- **An action only a drag can do.** Reordering, resizing, a slider or a drop zone that works only by dragging. Failure: someone who cannot hold and move a pointer, or uses a keyboard, cannot do it; name the action. Add buttons or a menu that do the same. A drag library with its keyboard sensor on covers the keyboard, not the single click. [Dragging movements](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements.html)
- **Paste blocked where a secret is typed.** `preventDefault()` on `paste` or `drop` on a password or one-time code field. Failure: the user must retype from memory or another screen, and may not be able to sign in. [Accessible authentication](https://www.w3.org/WAI/WCAG22/Understanding/accessible-authentication-minimum.html)
- **Zoom switched off.** A viewport meta tag or Next.js `viewport` export with `user-scalable=no`, `userScalable: false` or a maximum scale below 2. Failure: a low-vision user on a phone cannot enlarge the page where the browser obeys it. [Resize text](https://www.w3.org/WAI/WCAG22/Understanding/resize-text.html)
- **Focus lost on a client-side navigation.** A hand-made router or a view swap that removes the focused element and neither moves focus nor announces the new view. Failure: a screen reader user hears nothing, and a keyboard user starts again from the top. Next.js announces its own route changes, and a router that manages focus is not a finding. [Focus order](https://www.w3.org/WAI/WCAG22/Understanding/focus-order.html)
- **Content that moves on its own.** A carousel, ticker or auto-playing animation or video driven by the code, that starts by itself, lasts over five seconds beside other content and has no pause or stop. Failure: a user who is distracted by motion, or reads slowly, cannot read the page. A loading indicator is not a finding. [Pause, stop, hide](https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html)

## Names and alternatives

- **A control with no name.** An icon-only button or link with no text, `aria-label`, `aria-labelledby` or `title`, or an input with no label (`for` or a wrapping `<label>`), `aria-label`, `aria-labelledby`, `title` or placeholder. Failure: a screen reader says only "button" or "edit text", so the user cannot tell what it does. An input named only by its placeholder is a **minor**: the hint disappears once the user types. [Name, role, value](https://www.w3.org/WAI/WCAG22/Understanding/name-role-value.html)
- **An image with no text alternative.** An `img` or icon that carries information with no `alt` or accessible name. Failure: say what the user never learns, such as the status an icon alone shows. A decorative image with `alt=""` is correct. [Non-text content](https://www.w3.org/WAI/WCAG22/Understanding/non-text-content.html)
- **Focusable content hidden from screen readers.** `aria-hidden="true"` on an element that is, or contains, something focusable and visible. Failure: Tab lands on a control the screen reader does not announce. [aria-hidden](https://www.w3.org/TR/wai-aria-1.2/#aria-hidden)

- **A field about the user with no `autocomplete`.** A name, email, phone, address or sign-in field without the matching token (`email`, `username`, `current-password`). Failure: someone who relies on autofill must type it all; a **minor**. A field about another person is not a finding. [Identify input purpose](https://www.w3.org/WAI/WCAG22/Understanding/identify-input-purpose.html)
- **Structure shown only by layout.** Radio buttons or checkboxes that answer one question with no `fieldset` and `legend`, labelled `role="group"` or labelled `role="radiogroup"`; a data table built from `div`s with no table, row and column-header roles, or a `<table>` with no `th`. Failure: a screen reader reads "Yes", "No" or a cell value without the question or column it belongs to. [Info and relationships](https://www.w3.org/WAI/WCAG22/Understanding/info-and-relationships.html)
- **Video with speech and no captions.** A `video` or player with recorded speech and no captions track or caption option. Failure: a deaf user gets none of what is said. A muted decorative loop is not a finding, and when the file's content is unknown, say so instead of assuming. [Captions](https://www.w3.org/WAI/WCAG22/Understanding/captions-prerecorded.html)

## What gets announced

- **A status nobody hears.** A result, "saved", a count of matches, a loading or error message that appears without moving focus and has no `role="status"`, `role="alert"` or `aria-live`. A `status` or `aria-live="polite"` region that is mounted together with its text may stay silent, so it must be there before the text arrives. Failure: a screen reader user submits and hears nothing. [Status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html)
- **A form error that is only visual.** An invalid field marked by colour or by text not tied to it (`aria-describedby`, `aria-invalid`), with focus left on the submit button. Failure: a screen reader user cannot tell which field is wrong or why, so cannot submit. Error text that names the field and is in a live region or receives focus is not a finding. [Error identification](https://www.w3.org/WAI/WCAG22/Understanding/error-identification.html)

## Not findings

These need a rendered page or the whole application, so a diff cannot prove
them: colour contrast, how text and layout reflow at zoom, heading order,
landmarks and page language, target size, reading order, and motion
preferences. Never report them here; a design or accessibility review of the
running page covers them.

Stylesheets are not reviewed: never open one or report what it contains.
